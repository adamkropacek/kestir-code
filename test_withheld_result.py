"""An agent can deliver a result even when none of it is safe to preview."""
from collections import OrderedDict
from io import BytesIO
import json
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import completion
import events
import live_run
from test_subagents import codex, opts, tool_use, tool_result


HIDDEN = "Review passed. ID=private-demo"
FINAL = dict(type="agentMessage", phase="final_answer", text=HIDDEN)


class WithheldResults(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(events, "_AGENTS", OrderedDict()))
        self.addCleanup(events.forget_chat, "c1", ["r1"])

    def row(self):
        row, = events.subagents("c1")
        self.assertNotIn("private-demo", json.dumps([row, events.agent_activity("c1", row["id"]),
                                                   events.public_trace("r1")]))
        return row

    def outcome(self, reason):
        row = self.row()
        self.assertEqual(completion.decide("Report delivered.", agents=[row]),
                         ("done" if reason == "complete" else "incomplete", reason))
        if reason == "complete":
            self.assertEqual((row["summary"], row["summary_kind"]), ("", "withheld"))

    def spawn(self):
        events.progress(opts(), codex("item.completed", "spawnAgent", ["child"]))

    def child(self, method, turn_id="first", **data):
        events.codex_child(opts(), "child", method, dict(turnId=turn_id, **data))

    def test_receipt_requires_terminal_status_and_is_reset_on_followup(self):
        self.spawn()
        self.child("turn/started")
        self.child("item/completed", item=FINAL)
        self.outcome("agent_open")
        self.child("turn/completed", turn={"id": "first", "status": "completed"})
        self.outcome("complete")
        self.child("turn/started", turn_id="second")
        self.child("item/completed", item=FINAL)
        self.child("turn/completed", turn={"id": "second", "status": "completed"})
        self.outcome("agent_no_result")

    def test_late_result_and_safe_preview(self):
        self.spawn()
        self.child("turn/completed", turn={"id": "first", "status": "completed"})
        self.outcome("agent_no_result")
        self.child("item/completed", item=FINAL)
        self.outcome("complete")
        self.child("item/completed", item=dict(FINAL, text=HIDDEN + "\nThree checks passed."))
        self.child("item/completed", item=FINAL)
        self.assertEqual(self.row()["summary"], "Three checks passed.")
        self.assertEqual(self.row()["summary_kind"], "answer")

    def test_empty_moderated_and_intermediate_items_do_not_count(self):
        self.spawn()
        self.child("turn/completed", turn={"id": "first", "status": "completed", "items": [
            dict(FINAL, phase="commentary"), dict(FINAL, phase="partial_answer"),
            dict(FINAL, moderation={"moderated": True}), dict(FINAL, moderation={"display": "blocked"}),
            *(dict(FINAL, text=value) for value in ("Done.", "Completed!", "", "  ", None, 1))]})
        self.outcome("agent_no_result")

    def test_failed_or_stopped_turn_wins_over_preview(self):
        self.spawn()
        self.child("item/completed", item=FINAL)
        self.child("turn/completed", turn={"id": "first", "status": "failed"})
        self.child("item/completed", item=FINAL)
        self.outcome("agent_failed")
        self.assertEqual(self.row()["summary_kind"], "")

    def test_completed_collaboration_state_survives_normalization(self):
        self.spawn()
        def wait(**state):
            item = live_run._tool(dict(type="collabAgentToolCall", tool="wait", id="w", status="completed",
                receiverThreadIds=["child"], agentsStates={"child": dict(status="completed", **state)}))
            self.assertNotIn("private-demo", json.dumps(item))
            events.progress(opts(), {"type": "item.completed", "item": item})
        wait(summary_kind="withheld")
        wait(message="Done.")
        wait(message=HIDDEN, moderation={"moderated": True})
        self.outcome("agent_no_result")
        wait(message=HIDDEN)
        self.outcome("complete")
        events.progress(opts(), codex("item.completed", "followupTask", ["child"], {"child": "running"}))
        self.assertEqual(self.row()["summary_kind"], "")
        self.outcome("agent_open")

    def test_claude_requires_explicit_completion(self):
        events.progress(opts(), tool_use("agent"))
        events.progress(opts(), tool_result("agent", HIDDEN, meta={"status": "completed", "content": [
            {"type": "thinking", "text": HIDDEN}, {"type": "text", "text": "Done."}]}))
        self.outcome("agent_no_result")
        events.progress(opts(), tool_result("agent", HIDDEN, meta={"status": "completed", "content": [
            {"type": "text", "text": HIDDEN}]}))
        self.outcome("complete")

    def test_claude_notification(self):
        events.progress(opts(), tool_use("agent", run_in_background=True))
        events.progress(opts(), dict(type="system", subtype="task_notification", tool_use_id="agent",
                                     status="completed", summary=HIDDEN))
        self.outcome("complete")

    def test_no_late_wait_when_filtered_result_precedes_parent_reply(self):
        options = dict(opts(), live_input=SimpleNamespace(take=lambda: None), workspace="/tmp", effort="medium",
                       run_receipt={"checks": {}, "events": 0})
        messages = [
            dict(id=1, result={}), dict(id=2, result={"thread": {"id": "a"}}),
            dict(id=3, result={"turn": {"id": "b"}}),
            dict(method="thread/started", params={"thread": dict(parentThreadId="a", id="child")}),
            dict(method="turn/completed", params=dict(threadId="child", turn=dict(
                id="c", status="completed", items=[FINAL]))),
            dict(method="item/completed", params=dict(threadId="a", turnId="b",
                 item=dict(id="reply", type="agentMessage", phase="final_answer", text="Parent"))),
            dict(method="turn/completed", params=dict(threadId="a", turn=dict(id="b", status="completed")))]
        process = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(b"".join(
            (json.dumps(m) + "\n").encode() for m in messages)))
        self.assertEqual(live_run.run(process, "codex", ("Start", None), options, Event()), "Parent")
        self.assertNotIn("late_agent_check", options["run_receipt"]["checks"])
        self.outcome("complete")
