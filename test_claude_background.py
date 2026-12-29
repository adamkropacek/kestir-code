"""Protocol regressions for multi-turn local Claude sessions. No CLI calls."""
import io
import json
from types import SimpleNamespace
import threading
import unittest
import uuid

import events
import live_run
import providers


def result(text):
    return dict(type="result", subtype="success", is_error=False, result=text,
                usage=dict(input_tokens=42, output_tokens=7))


def start(task, kind="local_agent", background=True):
    return dict(type="system", subtype="task_started", task_type=kind, task_id=task,
                tool_use_id="use-" + task, is_backgrounded=background)


def notice(task, status="completed"):
    return dict(type="system", subtype="task_notification", task_id=task, status=status,
                tool_use_id="use-" + task, summary="Child report")


INIT = dict(type="system", subtype="init")


class BackgroundTasks(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.cid = uuid.uuid4().hex
        self.options = dict(request_id=self.cid, chat_id=self.cid, live_input=self, run_receipt={"checks": {}})
        self.session = live_run.Claude(self.sent.append, b'{"type":"user"}', self.options)
        self.event = self.session.event
        self.event(INIT)

    def tearDown(self):
        events.forget_chat(self.cid, [self.cid])

    def take(self):
        return None

    def launch(self, task, *, with_start=True):
        tool = "use-" + task
        self.event(dict(type="assistant", message=dict(content=[
            dict(type="tool_use", name="Agent", id=tool, input=dict(run_in_background=True))])))
        if with_start:
            self.event(start(task))
        self.event(dict(type="user", tool_use_result=dict(status="async_launched", agentId=task),
                        message=dict(content=[dict(type="tool_result", tool_use_id=tool, content="private")])))

    def stream(self, *messages, cancel=None):
        data = b"".join(json.dumps(m).encode() + b"\n" for m in messages)
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(data))
        return live_run.run(proc, "claude", b'{"type":"user"}', self.options, cancel or threading.Event())

    def test_five_agents_finish_across_six_results(self):
        for task in "abcde":
            self.launch(task)
        self.event(dict(type="stream_event", event=dict(delta=dict(type="text_delta", text="Starting now"))))
        self.assertIsNone(self.event(result("Starting now")))
        self.assertEqual(events.read(self.cid)["text"], "")
        self.assertEqual([x["status"] for x in events.subagents(self.cid)], ["running"] * 5)
        for task in "daecb":
            self.event(notice(task))
            self.event(INIT)
            self.assertEqual(self.event(result("Final" if task == "b" else "")), "Final" if task == "b" else None)
        self.assertEqual([x["status"] for x in events.subagents(self.cid)], ["done"] * 5)
        self.assertEqual(self.options["run_receipt"]["checks"]["intermediate_results"], 5)
        self.assertEqual(events.turn_usage(self.cid, self.cid)[1:], (42, 7))
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("private", str(events.read(self.cid)))

    def test_workflow_and_early_blank(self):
        self.assertEqual(self.stream(INIT, start("w", "local_workflow"), result(""), notice("w"),
                                     INIT, result("Final")), "Final")

    def test_notice_overtakes_first_result(self):
        self.assertEqual(self.stream(INIT, start("a"), notice("a"), result("Started"), INIT, result("Final")), "Final")

    def test_race_without_next_turn(self):
        self.assertEqual(self.stream(INIT, start("a"), notice("a"), result("Final")), "Final")

    def test_missing_start_and_unrelated_notifications(self):
        self.launch("x", with_start=False)
        self.event(notice("other"))
        self.event(dict(notice("x"), tool_use_id="wrong"))
        self.event(dict(notice("x"), parent_tool_use_id="nested"))
        self.event(notice("x", "running"))
        self.assertIsNone(self.event(result("")))
        self.event(notice("x", "failed"))
        self.event(INIT)
        self.assertEqual(self.event(result("Review failed")), "Review failed")
        self.assertEqual(events.subagents(self.cid)[0]["status"], "error")

    def test_no_wait_for_foreground_shell_or_remote(self):
        for kind in ("local_bash", "remote_agent", "remote_workflow"):
            self.event(start(kind, kind))
        self.event(start("fg", background=False))
        self.assertEqual(self.event(result("Final")), "Final")

    def test_resume_notice_does_not_end_the_new_message(self):
        # Order recorded from Claude Code 2.1.358 after a background command outlived its process.
        old = dict(notice("old", "stopped"), reason="unfinished_at_resume")
        for text in ("", "The old command stopped"):
            for receipt in (dict(type="command_lifecycle", state="started"),
                            dict(type="user", isReplay=True, message=dict(
                                role="user", content=[dict(type="text", text="Question")]))):
                sent = []
                session = live_run.Claude(sent.append, b'{"type":"user"}', self.options)
                key = "command_uuid" if receipt["type"] == "command_lifecycle" else "uuid"
                queued = dict(type="command_lifecycle", state="queued", command_uuid=session.initial_id)
                for _ in range(2):
                    for msg in (old, queued, INIT, dict(result(text), origin=dict(kind="task-notification"))):
                        self.assertIsNone(session.event(msg))
                session.event(dict(receipt, **{key: session.initial_id}))
                session.event(INIT)
                self.assertEqual(session.event(result("Answer")), "Answer")
                self.assertEqual(len(sent), 1)

    def test_resume_notice_alone_is_not_an_answer(self):
        with self.assertRaises(providers.ProviderError):
            self.stream(INIT, dict(result("Old command stopped"), origin=dict(kind="task-notification")))
        # An empty reply to our own message and a failed notice turn stay visible.
        for msg in (result(""), dict(result("x"), origin=dict(kind="task-notification"), is_error=True)):
            session = live_run.Claude(self.sent.append, b'{"type":"user"}', self.options)
            session.event(INIT)
            with self.assertRaises(providers.ProviderError):
                session.event(msg)
        session = live_run.Claude(self.sent.append, b'{"type":"user"}', self.options)
        session.event(dict(type="command_lifecycle", state="started", command_uuid=session.initial_id))
        self.assertEqual(session.event(dict(result("Late"), origin=dict(kind="task-notification"))), "Late")

    def test_actual_failure_and_no_output_are_not_success(self):
        with self.assertRaises(providers.ProviderError) as error:
            self.event(result(""))
        self.assertEqual(error.exception.reason, "empty")
        self.event(start("x"))
        with self.assertRaises(providers.ProviderError):
            self.event(dict(type="result", subtype="error_during_execution", is_error=True))

    def test_lost_stream_does_not_promote_progress_or_replay(self):
        with self.assertRaises(providers.ProviderError):
            self.stream(INIT, start("a"), result("Starting"))
        self.assertEqual(self.stream(INIT, result("New answer")), "New answer")

    def test_cancel_during_background_work(self):
        cancel = threading.Event()
        previous = self.take
        def stop():
            if self.options["run_receipt"]["checks"].get("intermediate_results"):
                cancel.set()
            return previous()
        self.take = stop
        with self.assertRaises(InterruptedError):
            self.stream(INIT, start("a"), result("Starting"), cancel=cancel)
