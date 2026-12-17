"""Lifecycle tests only. Never invoke Tailscale or expose a real port."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import funnel
import mobile


class Transport(unittest.TestCase):
    def test_permission_prompt_is_strictly_filtered(self):
        import io
        child = Mock(permission_url=None)
        child.stdout = io.BytesIO(b"https://login.tailscale.com.invalid/f/funnel?node=abc\n"
                                  b"https://login.tailscale.com/f/funnel?node=abc&redirect=other\n"
                                  b"https://login.tailscale.com/f/funnel?node=abc/other\n"
                                  b"private details\n")
        funnel._read_permission(child)
        self.assertIsNone(child.permission_url)
        link = "https://login.tailscale.com/f/funnel?node=abc12"
        child.stdout = io.BytesIO(b"Please visit:\n  " + link.encode() + b"\n")
        funnel._read_permission(child)
        self.assertEqual(child.permission_url, link)
        local = Mock()
        local.status.return_value = {"url":"https://qa.example.ts.net:10000/"}
        with patch.object(funnel.bridge, "mapping", return_value={}), \
                patch.object(mobile, "enable_remote", return_value=local), \
                patch.object(funnel, "launch", return_value=child):
            child.poll.return_value = None
            with self.assertRaises(funnel.FunnelPermission):
                funnel.RemotePhone(Mock(capability="local"))
        child.stdin.close.assert_called_once()
        local.close.assert_called_once()

    def test_exact_mapping(self):
        target = "http://127.0.0.1:49123"
        host = "machine.example.ts.net:10000"
        config = {"Web": {host: {"Handlers": {"/": {"Proxy": target}}}}, "AllowFunnel": {host: True}}
        self.assertTrue(funnel.matches(config, host, target))
        self.assertTrue(funnel.matches({"Foreground":{"test":config}}, host, target))
        self.assertFalse(funnel.matches(config, "other.example.ts.net:10000", target))
        self.assertFalse(funnel.matches(config, host, target+"0"))
        self.assertFalse(funnel.occupied({"TCP":{"8443": {}}, "Web":{"machine:9443": {}}}))
        config["AllowFunnel"][host] = False
        self.assertFalse(funnel.matches(config, host, target))
        config["AllowFunnel"][host] = True
        config["Web"][host]["Handlers"]["/other"] = {"Proxy": "other"}
        self.assertFalse(funnel.matches(config, host, target))

    def test_cli_contract_and_eof(self):
        with patch.object(funnel.subprocess, "Popen") as start, patch.object(funnel.select, "select") as wait:
            child = start.return_value.__enter__.return_value
            child.poll.return_value = None
            wait.return_value = ([object()], [], [])
            funnel.supervise(49123, object())
            self.assertEqual(start.call_args.args[0],
                             [mobile.TS, "funnel", "--https=10000", "http://127.0.0.1:49123"])
            child.terminate.assert_called_once()
            child.wait.assert_called_once()
            with self.assertRaises(ValueError):
                funnel.supervise(0, object())
            start.assert_called_once()

    def test_parent_pipe_tears_down_real_child_without_network(self):
        # An isolated stand-in for the foreground CLI closes on SIGTERM.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script = folder / "simulate"
            script.write_text("#!/bin/sh\nexec /bin/sleep 20\n")
            script.chmod(0o700)
            read_fd, write_fd = os.pipe()
            with os.fdopen(read_fd, "rb") as reader, patch.object(mobile, "TS", str(script)):
                # Use a stand-in that ignores the CLI arguments.
                os.close(write_fd)
                start = time.monotonic()
                funnel.supervise(49123, reader)
                self.assertLess(time.monotonic()-start, 4)

    def test_failed_mapping_rolls_back(self):
        local = Mock()
        local.status.return_value = {"url":"https://qa.example.ts.net:10000/"}
        local.http.server_port = 49123
        child = Mock()
        child.poll.return_value = 1
        with patch.object(funnel.bridge, "mapping", return_value={}), \
                patch.object(mobile, "enable_remote", return_value=local), \
                patch.object(funnel, "launch", return_value=child):
            with self.assertRaises(RuntimeError):
                funnel.RemotePhone(Mock(capability="local"))
        local.http.access.suspend.assert_called_once()
        child.stdin.close.assert_called_once()
        local.close.assert_called_once()

    def test_native_capability_required(self):
        with patch.object(funnel.bridge, "mapping") as status, patch.object(funnel, "launch") as launch:
            with self.assertRaises(RuntimeError):
                funnel.RemotePhone(Mock(capability=None))
            launch.assert_not_called()
            status.assert_not_called()

    def test_isolated_supervisor_exits_with_parent_pipe(self):
        # Copy only the supervisor. Stub both imported modules so the subprocess
        # has no route to a real Tailscale binary, even if the test fails.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            module = folder / "funnel.py"
            module.write_bytes(Path(funnel.__file__).read_bytes())
            cli = folder / "offline-cli"
            cli.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$0.args"\nexec /bin/sleep 15\n')
            cli.chmod(0o700)
            (folder/"mobile.py").write_text("TS = " + repr(str(cli)))
            (folder/"bridge.py").write_text("ENV = {}")
            proof = folder / "offline-cli.args"
            with patch.object(funnel, "__file__", str(module)):
                child = funnel.launch(49123)
            try:
                deadline = time.monotonic() + 3
                while not proof.exists() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(proof.exists())
                self.assertIsNone(child.poll())
            finally:
                child.stdin.close()
                self.assertEqual(child.wait(timeout=5), 0)
            self.assertEqual(proof.read_text().splitlines(),
                             ["funnel", "--https=10000", "http://127.0.0.1:49123"])
