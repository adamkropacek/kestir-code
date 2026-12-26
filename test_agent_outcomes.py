"""Simulate delayed and out-of-order child status updates without a provider."""
import io
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import events
import live_run


class ChildReplies(unittest.TestCase):
    def setUp(self):
        self.key = uuid.uuid4().hex
        self.addCleanup(events.forget_chat, self.key, [self.key])
        self.options = dict(request_id=self.key, chat_id=self.key, workspace="/tmp", effort="medium",
                            live_input=SimpleNamespace(take=lambda: None), run_receipt={"checks": {}, "events": 0})

    def test_receipt_before_task_only_notice(self):
        session = self.claude()
        self.receipt(session)
        session.event(dict(type="result", subtype="success", result="Started"))
        session.event(dict(type="system", subtype="task_notification", task_id="child",
                           status="completed", summary="Report"))
        session.event(dict(type="system", subtype="init"))
        self.assertEqual(session.event(dict(type="result", subtype="success", result="Final")), "Final")
        agent, = events.subagents(self.key)
        self.assertEqual((agent["status"], agent["summary"]), ("done", "Report"))

    def test_notice_before_launch_receipt(self):
        session = self.claude()
        session.event(dict(type="system", subtype="task_started", task_type="local_agent", is_backgrounded=True,
                           tool_use_id="use", task_id="child"))
        session.event(dict(type="system", subtype="task_notification", task_id="child", tool_use_id="use",
                           status="completed", summary="Report"))
        self.receipt(session)
        session.event(dict(type="result", subtype="success", result="Started"))
        session.event(dict(type="system", subtype="init"))
        self.assertEqual(session.event(dict(type="result", subtype="success", result="Final")), "Final")

    def claude(self):
        s = live_run.Claude(lambda msg: None, b'{"type":"user"}', self.options)
        s.event(dict(type="system", subtype="init"))
        s.event(dict(type="assistant", message=dict(content=[
            dict(type="tool_use", id="use", name="Agent", input=dict(run_in_background=True))])))
        return s

    @staticmethod
    def receipt(session):
        session.event(dict(type="user", tool_use_result=dict(status="async_launched", agentId="child"),
                           message=dict(content=[dict(type="tool_result", tool_use_id="use")])))

    def codex(self, delay):
        messages = [
            dict(id=1, result={}), dict(id=2, result={"thread": {"id": "p"}}),
            dict(id=3, result={"turn": {"id": "parent"}}),
            dict(method="thread/started", params={"thread": dict(parentThreadId="p", id="a", name="Review")}),
            dict(method="turn/started", params=dict(threadId="a", turn=dict(id="child"))),
            dict(method="item/completed", params=dict(threadId="p", turnId="parent",
                 item=dict(id="reply", type="agentMessage", phase="final_answer", text="Parent"))),
            dict(method="turn/completed", params=dict(threadId="p", turn=dict(id="parent", status="completed"))),
            dict(method="turn/completed", params=dict(threadId="other", turn=dict(id="child", status="completed",
                 items=[dict(type="agentMessage", phase="final_answer", text="Unrelated")]))),
            dict(method="turn/completed", params=dict(threadId="a", turn=dict(id="child", status="completed",
                 items=[dict(type="agentMessage", phase="final_answer", text="Reviewed")])))]
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(b"".join(
            (json.dumps(m) + "\n").encode() for m in messages)))
        offset = [0.]
        receive = live_run.Codex.event
        def event(client, msg):
            value = receive(client, msg)
            if value == "Parent":
                offset[0] = delay
            return value
        with patch.object(live_run.Codex, "event", event), patch.object(
                live_run, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + offset[0])):
            self.assertEqual(live_run.run(proc, "codex", ("Start", None), self.options, threading.Event()), "Parent")
        self.assertNotIn("waiting_for_tools", events.read(self.key))
        agent, = events.subagents(self.key)
        return agent["status"], agent["summary"]

    def test_delayed_child(self):
        self.assertEqual(self.codex(12), ("done", "Reviewed"))

    def test_no_result_after_deadline(self):
        self.assertEqual(self.codex(61), ("unknown", ""))
