"""Mac process ownership and terminal delivery. All CLIs are fixtures of this test."""
from collections import OrderedDict
from contextlib import closing
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import core
import events
import live_run
import providers


@unittest.skipIf(providers.WINDOWS, "POSIX process groups")
class StopTests(unittest.TestCase):
    # The self-expiring child keeps the output pipe open after its leader exits.
    child = """import signal, sys, time
if sys.argv[1] != 'success':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('ready', flush=True)
time.sleep(.25 if sys.argv[1] == 'success' else 3)
print('survived', flush=True)"""
    parent = """import subprocess, sys, time
subprocess.Popen([sys.executable, '-I', '-c', sys.argv[1], sys.argv[2]])
if sys.argv[2] != 'exited':
    time.sleep(4)"""

    def test_stop_and_timeout_even_after_leader_exit(self):
        for mode, reason in (("running", "stop"), ("exited", "stop"), ("exited", "idle")):
            with self.subTest(mode=mode, reason=reason):
                cancel = threading.Event()
                def simulate(proc, *args):
                    self.assertEqual(proc.stdout.readline(), b"ready\n")
                    if mode == "exited":
                        self.assertEqual(proc.wait(timeout=2), 0)
                    self.pgid = proc.pid
                    self.assertNotEqual(self.pgid, os.getpgrp())
                    if reason == "stop":
                        cancel.set()
                        raise InterruptedError()
                    raise providers.ProviderError("idle")
                args = [sys.executable, "-I", "-c", self.parent, self.child, mode]
                start = time.monotonic()
                with patch.object(live_run, "run", side_effect=simulate), self.assertRaises(
                        InterruptedError if reason == "stop" else providers.ProviderError):
                    providers._invoke(args, b"", cancel, Path.cwd(), {"live_input": True}, provider="codex")
                self.assertLess(time.monotonic() - start, 2.5)
                with self.assertRaises(ProcessLookupError):
                    os.killpg(self.pgid, 0)

    def test_success_only_closes_cli(self):
        cmd = [sys.executable, "-I", "-c", self.parent, self.child, "success"]
        with subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.PIPE) as proc:
            self.assertEqual(proc.stdout.readline(), b"ready\n")
            providers._terminate(proc, stop_group=False)
            self.assertEqual(proc.stdout.read(), b"survived\n")

    def test_never_signal_own_group(self):
        with patch.object(providers.os, "killpg") as signal_group:
            providers._terminate(SimpleNamespace(pid=os.getpgrp()))
            signal_group.assert_not_called()


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(events, _PROGRESS=OrderedDict(), _ACTIVE_REQUESTS=set()))
        self.options = dict(request_id="current", chat_id="chat", live_input=Mock(),
                            run_receipt={"events": 0, "checks": {}})
        self.options["live_input"].take.return_value = None
        self.final = dict(type="agentMessage", id="final", phase="final_answer", text="FINAL")

    def session(self):
        session = live_run.Codex(lambda _: None, None, self.options)
        session.thread, session.turn, session.started = "thread", "turn", True
        return session

    @staticmethod
    def message(method, **params):
        return dict(method=method, params=dict(threadId="thread", turnId="turn", **params))

    def test_late_text_never_replaces_completed_final(self):
        older = dict(type="agentMessage", id="old", text="OLD")
        for late in (self.message("item/started", item=older), self.message("item/completed", item=older),
                     self.message("item/agentMessage/delta", itemId="old", delta="OLD")):
            for items in ([], [self.final]):
                with self.subTest(late=late["method"], snapshot=bool(items)):
                    session = self.session()
                    session.event(self.message("item/completed", item=self.final))
                    session.event(late)
                    self.assertEqual(events.read("current")["text"], "FINAL")
                    result = session.event(self.message("turn/completed",
                                           turn=dict(id="turn", status="completed", items=items)))
                    self.assertEqual(result, "FINAL")

    def test_final_snapshot_can_correct_incomplete_text(self):
        session = self.session()
        session.event(self.message("item/agentMessage/delta", itemId="final", delta="Incomplete"))
        session.event(self.message("item/completed", item=self.final | {"text": ""}))
        result = session.event(self.message("turn/completed",
                               turn=dict(id="turn", status="completed", items=[self.final])))
        self.assertEqual(result, "FINAL")

    def test_batch_late_unlabelled_text_is_ignored(self):
        items = [self.final | {"type": "agent_message"}, dict(type="agent_message", id="old", text="OLD")]
        raw = b"".join(json.dumps(dict(type="item.completed", item=i)).encode() + b"\n" for i in items)
        proc = Mock(stdout=io.BytesIO(raw), stdin=io.BytesIO())
        proc.wait.return_value = 0
        self.assertEqual(providers._stream(proc, b"", self.options, threading.Event(), idle_timeout=2), "FINAL")
        self.assertEqual(events.read("current")["text"], "FINAL")

    def transport(self, completed):
        session = self.session()
        session.open_tools["pending"] = "commandExecution"
        end = self.message("turn/completed", turn=dict(id="turn", status="completed", items=[self.final]))
        raw = io.BytesIO()
        if completed:
            raw.write(json.dumps(end).encode() + b"\n")
        raw.write(b"x" * (32 * 1024 * 1024 + 1))
        raw.seek(0)
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=raw)
        with patch.object(live_run, "Codex", return_value=session):
            return live_run.run(proc, "codex", None, self.options, threading.Event())

    def test_oversized_report_preserves_terminal_reply_and_records_both_issues(self):
        self.assertEqual(self.transport(True), "FINAL")
        checks = self.options["run_receipt"]["checks"]
        self.assertEqual(checks["late_transport_error"], "output")
        self.assertEqual((checks["pending_tools"], checks["unconfirmed_commands"]), (1, 1))
        self.assertNotIn("waiting_for_tools", events.read("current"))

    def test_oversized_record_before_confirmation_still_fails(self):
        with self.assertRaises(providers.ProviderError) as error:
            self.transport(False)
        self.assertEqual(error.exception.reason, "output")
        self.assertNotIn("late_transport_error", self.options["run_receipt"]["checks"])

    @unittest.skipIf(providers.WINDOWS, "POSIX process groups")
    def test_inherited_pipe_does_not_delay_success(self):
        end = self.message("turn/completed", turn=dict(id="turn", status="completed", items=[self.final]))
        script = """import subprocess, sys, time
subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(2)'])
print(sys.argv[1], flush=True)
time.sleep(4)"""
        args = [sys.executable, "-I", "-c", script, json.dumps(end)]
        with patch.object(live_run, "Codex", return_value=self.session()):
            start = time.monotonic()
            result = providers._invoke(args, None, threading.Event(), Path.cwd(), self.options, provider="codex")
        self.assertEqual(result, "FINAL")
        self.assertLess(time.monotonic() - start, 1.5)

    def test_keep_live_progress_through_commit_and_bound_history_on_release(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "WORKSPACE", root / "workspace"))
        calls = []
        def provider(name, text, history, image, cancel, *, options):
            calls.append(options["request_id"])
            events.progress(options, dict(type="item.updated", item=dict(type="todo_list", items=[
                dict(text="Check", status="in_progress")])))
            events.progress(options, dict(type="reply", text="Progress"))
            events.progress(options, dict(type="usage", model="test", total=dict(input_tokens=2, output_tokens=3)))
            for index in range(75):
                events.progress(dict(request_id=str(index), chat_id="other"), dict(type="reply", text="Other"))
            return "DONE"
        with closing(core.Chat(root / "state", provider)) as chat:
            cid = chat.submit(dict(provider="codex", request_id="current", text="Test"))["chat_id"]
            with chat.lock:
                self.assertTrue(chat.lock.wait_for(lambda: not chat.pending and not chat.executing, 4))
                self.assertEqual(tuple(chat.db.execute("SELECT model,input_tokens,output_tokens FROM turn_usage "
                                                      "WHERE request_id='current'").fetchone()), ("test", 2, 3))
            self.assertEqual(events.read("current")["text"], "Progress")
            self.assertTrue(events.read("current")["plan"])
            self.assertEqual(len(events._PROGRESS), 48)
            self.assertNotIn("current", events._ACTIVE_REQUESTS)
        with closing(core.Chat(root / "state", provider)) as reopened:
            self.assertEqual(reopened.detail(cid)["messages"][-1]["reply"], "DONE")
            self.assertEqual(calls, ["current"])
        for index in range(48):
            events.progress(dict(request_id=f"new{index}", chat_id="other"), dict(type="reply", text="Other"))
        self.assertEqual(events.read("current"), {})
        self.assertEqual(len(events._PROGRESS), 48)
