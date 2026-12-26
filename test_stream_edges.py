"""Regression cases for incomplete and out-of-order local CLI events."""
import io
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

import events
import live_run
import providers


class StreamEdges(unittest.TestCase):
    def setUp(self):
        self.rid = uuid.uuid4().hex
        self.addCleanup(events.forget_chat, self.rid, [self.rid])
        self.out = []
        self.receipt = {"events": 1, "checks": {}}
        self.client = live_run.Codex(self.out.append, None,
                dict(request_id=self.rid, chat_id=self.rid, live_input=self, run_receipt=self.receipt))
        self.client.thread = "thread"
        self.client.turn = "turn"
        self.client.started = True

    def send(self, method, **kw):
        return self.client.event(dict(method=method, params=dict(threadId="thread", turnId="turn", **kw)))

    def finish(self, *items):
        return self.send("turn/completed", turn=dict(id="turn", status="completed", items=items))

    def test_late_commentary_is_not_the_final_reply(self):
        self.send("item/agentMessage/delta", itemId="note", delta="Still working.")
        self.send("item/completed", item=dict(type="agentMessage", id="note", phase="commentary", text="Still working."))
        self.assertFalse(self.client.writing)
        self.assertEqual(events.read(self.rid)["text"], "")
        self.assertEqual(events.public_trace(self.rid)["notes"], ["Still working."])
        self.assertEqual(self.finish(dict(type="agentMessage", id="answer", phase="final_answer", text="Result.")), "Result.")

    def test_corrected_final_replaces_inaccurate_delta(self):
        self.send("item/agentMessage/delta", itemId="answer", delta="12 passed")
        self.assertEqual(self.finish(dict(type="agentMessage", id="answer", phase="final_answer",
                                          text="11 passed, 1 failed")), "11 passed, 1 failed")

    def test_end_without_text_field_preserves_streamed_answer(self):
        self.send("item/agentMessage/delta", itemId="answer", delta="Complete answer")
        self.send("item/completed", item=dict(type="agentMessage", id="answer", phase="final_answer"))
        self.assertEqual(self.finish(), "Complete answer")

    def test_snapshot_only_running_command_needs_confirmation(self):
        self.send("item/agentMessage/delta", itemId="answer", delta="Output")
        self.finish(dict(type="commandExecution", id="pending", status="inProgress"))
        self.assertIn("pending", self.client.open_tools)
        self.send("item/completed", item=dict(type="commandExecution", id="pending", status="completed", exitCode=0))
        self.client.settle()
        self.assertFalse(self.client.open_tools)
        self.assertEqual(self.receipt["checks"]["late_tools"], 1)

    def test_finished_tool_beats_old_snapshot(self):
        self.send("item/completed", item=dict(type="commandExecution", id="old", status="completed", exitCode=0))
        self.finish(dict(type="commandExecution", id="old", status="inProgress"))
        self.assertFalse(self.client.open_tools)

    def test_completion_without_text_still_allows_snapshot_correction(self):
        self.send("item/agentMessage/delta", itemId="answer", delta="Not accurate")
        self.send("item/completed", item=dict(type="agentMessage", id="answer", phase="final_answer"))
        self.assertEqual(self.finish(dict(type="agentMessage", id="answer", phase="final_answer",
                                          text="Corrected.")), "Corrected.")

    def test_duplicate_delta_cannot_change_completed_reply(self):
        self.send("item/completed", item=dict(type="agentMessage", id="answer", phase="final_answer", text="Done."))
        self.send("item/agentMessage/delta", itemId="answer", delta="Done.")
        self.assertEqual(self.finish(), "Done.")

    def test_duplicate_start_cannot_reopen_completed_command(self):
        self.send("item/completed", item=dict(type="commandExecution", id="old", status="completed", exitCode=0))
        self.send("item/started", item=dict(type="commandExecution", id="old", status="inProgress"))
        self.assertFalse(self.client.open_tools)

    def test_snapshot_reclassifies_unlabelled_text_before_final_message(self):
        self.send("item/agentMessage/delta", itemId="note", delta="Checking.")
        note = dict(type="agentMessage", id="note", phase="commentary", text="Checking.")
        final = dict(type="agentMessage", id="answer", phase="final_answer", text="Ready.")
        self.assertEqual(self.finish(note, final), "Ready.")
        self.assertEqual(events.read(self.rid)["text"], "Ready.")
        self.assertEqual(events.public_trace(self.rid)["notes"], ["Checking."])

    def test_partial_snapshot_alone_does_not_confirm_a_reply(self):
        self.send("item/agentMessage/delta", itemId="draft", delta="Working.")
        self.assertEqual(self.finish(dict(type="agentMessage", id="draft", phase="partial_answer")), "")
        self.assertEqual(events.read(self.rid)["text"], "")
        self.assertEqual(events.public_trace(self.rid)["notes"], ["Working."])

    def test_blank_completion_preserves_deltas_and_allows_correction(self):
        self.send("item/agentMessage/delta", itemId="answer", delta="Almost")
        self.send("item/completed", item=dict(type="agentMessage", id="answer", phase="final_answer", text=""))
        self.assertEqual(self.client.answer, "Almost")
        self.assertEqual(self.finish(dict(type="agentMessage", id="answer", phase="final_answer",
                                          text="Complete")), "Complete")

    def test_unrelated_snapshot_does_not_replace_confirmed_final(self):
        self.send("item/completed", item=dict(type="agentMessage", id="answer", phase="final_answer", text="Done."))
        self.assertEqual(self.finish(dict(type="agentMessage", id="old", phase="final_answer", text="Old.")), "Done.")

    def test_single_explicit_final_beats_unlabelled_delta(self):
        self.send("item/agentMessage/delta", itemId="orphan", delta="Checking.")
        self.assertEqual(self.finish(dict(type="agentMessage", id="answer", phase="final_answer", text="Done.")), "Done.")


class DeliveryEdges(unittest.TestCase):
    def setUp(self):
        rid = uuid.uuid4().hex
        self.addCleanup(events.forget_chat, rid, [rid])
        self.inbox = Mock()
        self.sent = []
        self.options = dict(request_id=rid, chat_id=rid, live_input=self.inbox, shared_context="Rules:\nExample")
        _, data = providers.provider_request("claude", "Original", [], None, self.options)
        self.client = live_run.Claude(self.sent.append, data, self.options)
        self.client.event(dict(type="system", subtype="init"))
        self.inbox.take.return_value = SimpleNamespace(text="Addition", image=None)
        self.client.offer()

    def test_live_addition_does_not_repeat_shared_context(self):
        self.assertEqual([p["text"] for p in self.sent[0]["message"]["content"]], ["Original"])
        self.assertEqual(self.sent[1]["message"]["content"], [{"type":"text", "text":"Addition"}])
        self.assertEqual(self.options["shared_context"], "Rules:\nExample")

    def test_only_user_replay_can_acknowledge_the_pending_message(self):
        ack = dict(self.sent[1], isReplay=True)
        for update in (dict(isReplay=False), dict(parent_tool_use_id="sub"), dict(tool_use_result={"status":"ok"}),
                       dict(message=dict(role="user", content=[dict(type="tool_result", tool_use_id="cmd")])),
                       dict(message=dict(role="user", content=[])), dict(uuid="other")):
            with self.subTest(update=update):
                self.client.event(ack | update)
                self.inbox.resolve.assert_not_called()
        self.client.event(ack)
        self.client.event(ack)
        self.inbox.resolve.assert_called_once_with(True)
        self.assertEqual(len(self.sent), 2)

    def test_claude_jsonl_preserves_unicode_line_and_paragraph_separators(self):
        answer = "A\u2028B\u2029C\u0085D"
        raw = json.dumps(dict(type="result", subtype="success", result=answer), ensure_ascii=False)
        self.assertEqual(providers.claude_result(raw + "\r\n"), answer)

    def test_batch_codex_progress_is_never_the_reply(self):
        def read(*items):
            raw = b"".join(json.dumps(dict(type="item.completed", item=dict(type="agent_message",
                           text=text, phase=phase))).encode() + b"\n" for phase,text in items)
            process = Mock(stdout=io.BytesIO(raw), stdin=io.BytesIO())
            process.wait.return_value = 0
            return providers._stream(process, b"request", self.options, threading.Event(), idle_timeout=3)
        for phase in ("commentary", "partial_answer"):
            with self.assertRaises(providers.ProviderError) as error:
                read((phase, "Working."))
            self.assertEqual(error.exception.reason, "empty")
            self.assertEqual(read(("final_answer", "Done."), (phase, "Working.")), "Done.")
            self.assertEqual(events.read(self.options["request_id"])["text"], "Done.")
            self.assertEqual(events.public_trace(self.options["request_id"])["notes"][-1], "Working.")
        self.assertEqual(read((None, "Legacy")), "Legacy")
