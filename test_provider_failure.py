"""Local provider failures with a private test database, simulated pipes and clock."""

import io
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import core
import providers


ANSWER = b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'


class LocalRunTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "WORKSPACE", root / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "progress"))
        if providers.WINDOWS:
            self.enterContext(patch.object(providers, "_command", side_effect=lambda n: [n + ".exe"]))
            self.spawn = self.enterContext(patch.object(providers.win_provider, "spawn"))
        else:
            self.spawn = self.enterContext(patch.object(providers.subprocess, "Popen"))
            self.kill = self.enterContext(patch.object(providers.os, "killpg"))
        self.proc = self.spawn.return_value.__enter__.return_value
        if not providers.WINDOWS:
            self.proc.pid = 900001
            def signal_group(pid, sig):
                if sig == 0:
                    raise ProcessLookupError
            self.kill.side_effect = signal_group
        self.proc.stdin, self.proc.stdout = io.BytesIO(), io.BytesIO(ANSWER)
        self.proc.wait.return_value = self.proc.poll.return_value = 0
        self.clock = self.enterContext(patch.object(providers, "time")).monotonic
        self.clock.return_value = 0
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.chat = core.Chat(root / "state", core.native_provider)
        self.addCleanup(self.chat.close)
        self.request = dict(request_id="test", text="test", provider="codex")

    def finish(self, cid):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing and not self.chat.pending, 2))
        return self.chat.detail(cid)["messages"][0]

    def check_error(self, reason):
        result = self.finish(self.chat.submit(self.request)["chat_id"])
        self.assertEqual("error", result["status"])
        self.assertIsNone(result["reply"])
        self.assertEqual(providers.ProviderError.messages[reason], result["error"])
        self.assertNotIn("private", result["error"])
        self.assertEqual("error", self.chat.submit(self.request)["status"])
        self.spawn.assert_called_once()
        if not providers.WINDOWS:
            self.assertEqual(subprocess.DEVNULL, self.spawn.call_args.kwargs["stderr"])

    def delay_exit_until(self, seconds):
        def wait(timeout):
            self.proc.wait.side_effect = None
            self.clock.return_value = seconds
            raise subprocess.TimeoutExpired("private", timeout)
        self.proc.wait.side_effect = wait

    def test_activity_extends_idle_deadline_past_old_limit(self):
        def read(limit):
            self.clock.return_value = 20 * 60
            return output.readline(limit)
        output = io.BytesIO(ANSWER)
        self.proc.stdout = Mock(readline=read)
        self.delay_exit_until(40 * 60)
        result = self.finish(self.chat.submit(self.request)["chat_id"])
        self.assertEqual(("done", "ok"), (result["status"], result["reply"]))
        if not providers.WINDOWS:
            self.kill.assert_not_called()

    def test_idle_terminates_process_group(self):
        self.proc.stdout = io.BytesIO()
        self.proc.poll.return_value = None
        self.delay_exit_until(providers.LOCAL_IDLE_TIMEOUT)
        self.check_error("idle")
        if providers.WINDOWS:
            self.proc.terminate_tree.assert_called_once()
        else:
            self.assertEqual(self.kill.call_args_list, [call(self.proc.pid, signal.SIGTERM),
                                                       call(self.proc.pid, 0)])

    def test_no_total_limit_while_output_continues(self):
        # Regression: a run with steady output must survive well past the former 2 h cap.
        progress = b'{"type":"turn.started"}\n' * 12 + ANSWER
        output = io.BytesIO(progress)
        def read(limit):
            line = output.readline(limit)
            if line:
                self.clock.return_value += 20 * 60
            return line
        self.proc.stdout = Mock(readline=read)
        self.delay_exit_until(13 * 20 * 60 + 10 * 60)  # 4 h 30 min, 10 min after the last output
        result = self.finish(self.chat.submit(self.request)["chat_id"])
        self.assertEqual(("done", "ok"), (result["status"], result["reply"]))
        self.assertGreater(self.clock.return_value, 2 * 60 * 60)
        self.assertNotIn("deadline", providers.ProviderError.messages)
        if not providers.WINDOWS:
            self.kill.assert_not_called()

    def test_missing_cli(self):
        self.spawn.side_effect = FileNotFoundError("private")
        self.check_error("missing")

    def test_launch_denied(self):
        self.spawn.side_effect = PermissionError("private")
        self.check_error("launch")

    def test_folder_disappears_during_launch(self):
        self.spawn.side_effect = FileNotFoundError(2, "private", str(providers.WORKSPACE))
        self.check_error("workspace")

    def test_failed_exit_discards_partial_answer(self):
        self.proc.wait.return_value = 1
        self.check_error("failed")

    def test_failed_turn_discards_partial_answer(self):
        self.proc.stdout = io.BytesIO(ANSWER + b'{"type":"turn.failed","error":{"message":"private"}}\n')
        self.check_error("failed")

    def test_claude_failure_does_not_expose_result(self):
        self.request["provider"] = "claude"
        self.proc.stdout = io.BytesIO(b'{"type":"result","is_error":true,"result":"private"}\n')
        self.check_error("failed")

    def test_empty_reply(self):
        self.proc.stdout = io.BytesIO(b"private\n")
        self.check_error("empty")

    def test_oversized_output(self):
        self.proc.stdout = io.BytesIO(b"private" * 290_000)
        self.check_error("output")

    def test_non_streaming_timeout_does_not_resend_payload(self):
        def delayed(payload, timeout):
            self.clock.return_value += providers.LOCAL_IDLE_TIMEOUT // 2
            raise subprocess.TimeoutExpired("private", timeout)
        self.proc.communicate.side_effect = delayed
        with self.assertRaisesRegex(providers.ProviderError, "without provider output"):
            providers.native_provider("codex", "test", [], None, threading.Event())
        self.assertEqual([b"test", None], [c.args[0] for c in self.proc.communicate.call_args_list])
        self.spawn.assert_called_once()

    def test_stop_wins_over_late_result(self):
        started = threading.Event()
        def wait(timeout):
            started.set()
            raise subprocess.TimeoutExpired("private", timeout)
        self.proc.wait.side_effect = wait
        self.proc.poll.return_value = None
        cid = self.chat.submit(self.request)["chat_id"]
        self.assertTrue(started.wait(2))
        self.chat.stop(dict(request_id="test"))
        result = self.finish(cid)
        self.assertEqual(("stopped", None, None), (result["status"], result["reply"], result["error"]))
        if providers.WINDOWS:
            self.proc.terminate_tree.assert_called_once()
        else:
            self.kill.assert_any_call(self.proc.pid, signal.SIGTERM)
            self.kill.assert_any_call(self.proc.pid, signal.SIGKILL)
        self.spawn.assert_called_once()


@unittest.skipIf(providers.WINDOWS, "POSIX process groups")
class Cleanup(unittest.TestCase):
    def test_only_confirmed_missing_group_counts_as_stopped(self):
        child = SimpleNamespace(pid=900001, poll=lambda:0)
        with patch.object(providers.os, "killpg", side_effect=[PermissionError(), PermissionError(), ProcessLookupError()]):
            providers._terminate(child)
        with patch.object(providers.os, "killpg", side_effect=PermissionError()), patch.object(providers.time, "sleep"):
            with self.assertRaises(PermissionError):
                providers._terminate(child)
        child.poll = lambda:None
        with patch.object(providers.os, "killpg", side_effect=PermissionError()) as send:
            with self.assertRaises(PermissionError):
                providers._terminate(child)
            send.assert_called_once()
