"""Local CLI launch on Windows. Pure checks run everywhere, real processes only on Windows.

No real model is started: the CLI is replaced by a fake Python script.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import providers
import win_provider

WINDOWS = os.name == "nt"
ANSWER = b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'
PROMPT = "private prompt text"


class Pipe(io.BytesIO):
    """Keeps the written payload after _stream closes stdin."""
    written = b""

    def close(self):
        if not self.closed:
            self.written = self.getvalue()
        super().close()


class PathRulesTest(unittest.TestCase):
    def test_valid_path(self):
        for value in (r"C:\Users\u\proj", r"d:\a b\c.d", r"C:\Users\u\AppData\Local\KESTIR Core\Workspace"):
            self.assertTrue(win_provider.valid_path(value), value)
        for value in ("C:\\", "C:", r"C:x\y", r"\\server\share\x", r"\\?\C:\x", r"\\.\pipe\x",
                      r"C:\x\..\y", r"C:\x\.\y", r"C:\x\file:ads", r"C:\x\CON", r"C:\x\com1.txt",
                      r"C:\x\a.", r"C:\x\a ", r"relative\x", "C:/x", "C:\\x\\", "C:\\x\x00", None, 5):
            self.assertFalse(win_provider.valid_path(value), value)

    def test_resolve_prefers_native_exe(self):
        env = dict(USERPROFILE=r"C:\Users\u", APPDATA=r"C:\Users\u\AppData\Roaming",
                   LOCALAPPDATA=r"C:\Users\u\AppData\Local", PROGRAMFILES=r"C:\Program Files")
        native = r"C:\Users\u\.local\bin\claude.exe"
        node = r"C:\Users\u\AppData\Local\Programs\node\node.exe"
        script = r"C:\Users\u\AppData\Roaming\npm\node_modules\@openai\codex\bin\codex.js"
        trusted = {native, node, script}.__contains__
        self.assertEqual([native], win_provider.resolve("claude", env, trusted=trusted))
        self.assertEqual([node, script], win_provider.resolve("codex", env, trusted=trusted))
        system_node = r"C:\Program Files\nodejs\node.exe"
        self.assertEqual([system_node, script],
                         win_provider.resolve("codex", env, trusted={system_node, script}.__contains__))
        self.assertIsNone(win_provider.resolve("codex", env, trusted={script}.__contains__))
        self.assertIsNone(win_provider.resolve("codex", env, trusted={node}.__contains__))
        self.assertIsNone(win_provider.resolve("cmd", env, trusted=lambda _: True))
        # Missing or network profile folders are never used.
        self.assertIsNone(win_provider.resolve("claude", {}, trusted=lambda _: True))
        self.assertIsNone(win_provider.resolve("claude", dict(env, USERPROFILE=r"\\srv\u", APPDATA=r"\\srv\a"),
                                               trusted=lambda _: True))

    def test_environment_drops_secrets_and_unsafe_path_entries(self):
        environ = {"SystemRoot": r"C:\Windows", "USERPROFILE": r"C:\Users\u", "Temp": r"C:\Users\u\Temp",
                   "Path": "C:\\Windows\\system32;.;\\\\srv\\share\\bin;relative;C:\\Tools\\;;\"C:\\Quoted\"",
                   "ANTHROPIC_API_KEY": "s", "OPENAI_API_KEY": "s", "CLAUDE_CODE_OAUTH_TOKEN": "s",
                   "NODE_OPTIONS": "--require x", "HTTPS_PROXY": "s", "PYTHONPATH": "s", "GH_TOKEN": "s",
                   "CLAUDE_CODE_GIT_BASH_PATH": r"C:\Program Files\Git\bin\bash.exe"}
        command = [r"C:\Users\u\AppData\Local\Programs\node\node.exe", r"C:\npm\codex.js"]
        env = win_provider.environment("codex", command, environ)
        self.assertFalse({"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "NODE_OPTIONS",
                          "HTTPS_PROXY", "PYTHONPATH", "GH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH"} & set(env))
        self.assertNotIn("s", env.values())
        self.assertEqual((r"C:\Windows", r"C:\Users\u\Temp"), (env["SYSTEMROOT"], env["TEMP"]))
        path = env["PATH"].split(";")
        self.assertEqual(r"C:\Users\u\AppData\Local\Programs\node", path[0])
        self.assertIn("C:\\Tools\\", path)
        self.assertIn(r"C:\Quoted", path)
        self.assertEqual(1, sum(p.lower() == r"c:\windows\system32" for p in path))
        for entry in path:
            self.assertRegex(entry, r"^[A-Za-z]:\\")
        self.assertEqual("1", env["NoDefaultCurrentDirectoryInExePath"])
        with patch.object(win_provider.os.path, "isfile", return_value=True):
            claude = win_provider.environment("claude", [r"C:\Users\u\.local\bin\claude.exe"], environ)
            self.assertEqual(environ["CLAUDE_CODE_GIT_BASH_PATH"], claude["CLAUDE_CODE_GIT_BASH_PATH"])
            self.assertEqual(environ["CLAUDE_CODE_OAUTH_TOKEN"], claude["CLAUDE_CODE_OAUTH_TOKEN"])
            self.assertNotIn("ANTHROPIC_API_KEY", claude)
            environ["CLAUDE_CODE_GIT_BASH_PATH"] = r"\\srv\bash.exe"
            claude = win_provider.environment("claude", [r"C:\Users\u\.local\bin\claude.exe"], environ)
            self.assertNotIn("CLAUDE_CODE_GIT_BASH_PATH", claude)


class WindowsRoutingTest(unittest.TestCase):
    """The providers.py Windows branch with a fake win_provider, runnable on any platform."""
    COMMAND = [r"C:\node\node.exe", r"C:\npm\codex.js"]

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.workspace = root / "Workspace"
        self.workspace.mkdir()
        self.fake = MagicMock()
        self.fake.resolve.return_value = list(self.COMMAND)
        self.fake.environment.return_value = {"PATH": "fake"}
        self.fake.check_folder.return_value = True
        self.process = self.fake.spawn.return_value
        self.process.__enter__.return_value = self.process
        self.process.__exit__.return_value = False
        self.process.stdin, self.process.stdout = Pipe(), io.BytesIO(ANSWER)
        self.process.wait.return_value = self.process.poll.return_value = 0
        self.enterContext(patch.object(providers, "WINDOWS", True))
        self.enterContext(patch.object(providers, "win_provider", self.fake, create=True))
        self.enterContext(patch.object(providers, "WORKSPACE", self.workspace))
        self.enterContext(patch.object(providers, "progress"))
        self.popen = self.enterContext(patch.object(providers.subprocess, "Popen"))

    def run_codex(self, cancel=None, **options):
        return providers.native_provider("codex", PROMPT, [], None, cancel or threading.Event(),
                                         options=dict(request_id="r", **options))

    def assert_error(self, reason, name="codex"):
        with self.assertRaises(providers.ProviderError) as caught:
            providers.native_provider(name, PROMPT, [], None, threading.Event(), options=dict(request_id="r"))
        self.assertEqual(reason, caught.exception.reason)

    def test_codex_runs_through_resolved_command(self):
        self.assertEqual("ok", self.run_codex(effort="high"))
        self.fake.secure_workspace.assert_called_once_with(self.workspace)
        self.fake.check_folder.assert_called_once_with(self.workspace)
        args, cwd, env = self.fake.spawn.call_args.args
        self.assertEqual(self.COMMAND, args[:2])
        self.assertEqual(["exec", "--ephemeral"], args[2:4])
        self.assertEqual(("--json", "-"), tuple(args[-2:]))
        self.assertFalse(any(PROMPT in a or str(self.workspace) in a for a in args))
        self.assertEqual((self.workspace, {"PATH": "fake"}), (cwd, env))
        self.fake.environment.assert_called_once_with("codex", args)
        self.assertEqual(PROMPT.encode(), self.process.stdin.written)
        self.process.terminate_tree.assert_called_once_with()
        self.popen.assert_not_called()

    def test_claude_screenshot_goes_through_stdin(self):
        self.fake.resolve.return_value = [r"C:\Users\u\.local\bin\claude.exe"]
        self.process.stdout = io.BytesIO(b'{"type":"result","subtype":"success","result":"done"}\n')
        reply = providers.native_provider("claude", PROMPT, [], b"PNG", threading.Event(),
                                          options=dict(request_id="r"))
        self.assertEqual("done", reply)
        args = self.fake.spawn.call_args.args[0]
        self.assertEqual(r"C:\Users\u\.local\bin\claude.exe", args[0])
        self.assertIn("--include-partial-messages", args)
        self.assertFalse(any(PROMPT in a for a in args))
        request = json.loads(self.process.stdin.written)
        self.assertEqual("image", request["message"]["content"][1]["type"])
        self.fake.environment.assert_called_once_with("claude", args)

    def test_codex_screenshot_file_in_workspace(self):
        self.run_codex()
        args = self.fake.spawn.call_args.args[0]
        self.assertNotIn("--image", args)
        self.process.stdin, self.process.stdout = Pipe(), io.BytesIO(ANSWER)
        providers.native_provider("codex", PROMPT, [], [b"A", b"B"], threading.Event(),
                                  options=dict(request_id="r"))
        args = self.fake.spawn.call_args.args[0]
        images = [args[i + 1] for i, a in enumerate(args) if a == "--image"]
        self.assertEqual(2, len(images))
        self.assertTrue(all(Path(p).parent.parent == self.workspace for p in images))
        self.assertEqual(["--", "-"], args[-2:])
        self.assertFalse(any(Path(p).exists() for p in images))

    def test_missing_cli(self):
        self.fake.resolve.return_value = None
        self.assert_error("missing")
        self.fake.spawn.assert_not_called()

    def test_unsafe_workspace(self):
        self.fake.check_folder.return_value = False
        self.assert_error("workspace")
        self.fake.secure_workspace.side_effect = PermissionError("owner")
        self.fake.check_folder.return_value = True
        self.assert_error("workspace")
        self.fake.spawn.assert_not_called()

    def test_launch_failure(self):
        self.fake.spawn.side_effect = PermissionError("job")
        self.assert_error("launch")
        self.fake.spawn.side_effect = FileNotFoundError("exe")
        self.assert_error("missing")

    def test_stop_terminates_tree(self):
        cancel = threading.Event()
        self.process.stdout = io.BytesIO()
        def wait(timeout=None):
            cancel.set()
            raise subprocess.TimeoutExpired("fake", timeout)
        self.process.wait.side_effect = wait
        with self.assertRaises(InterruptedError):
            self.run_codex(cancel)
        self.process.terminate_tree.assert_called_once_with()

    def test_failure_terminates_tree(self):
        self.process.wait.return_value = 3
        self.assert_error("failed")
        self.process.terminate_tree.assert_called_once_with()


@unittest.skipIf(WINDOWS, "Mac and POSIX behavior")
class MacUnchangedTest(unittest.TestCase):
    def test_no_windows_module_on_mac(self):
        self.assertFalse(providers.WINDOWS)
        self.assertFalse(hasattr(providers, "win_provider"))
        self.assertEqual([str(providers.BIN / "codex")], providers._command("codex"))
        self.assertIn("this Mac", providers.ProviderError("missing").args[0])


FAKE_CLI = r'''
import json, os, subprocess, sys, time
mode = sys.argv[1]
if mode == "echo":
    data = sys.stdin.buffer.read().decode()
    text = json.dumps(dict(argv=sys.argv[2:], cwd=os.getcwd(), stdin=data,
                           secret=any(k.startswith("KESTIR_TEST") for k in os.environ),
                           path=os.environ.get("PATH", "")))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}), flush=True)
    sys.exit(0)
child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"])
with open("pids.json", "w") as f:
    json.dump([os.getpid(), child.pid], f)
if mode == "progress":
    print(json.dumps({"type": "turn.started"}), flush=True)
time.sleep(120)
'''


def _alive(pid, wait_ms=5000):
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, wait_ms) != 0
    finally:
        kernel32.CloseHandle(handle)


@unittest.skipUnless(WINDOWS, "real Windows processes")
class WindowsProcessTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        local = self.root / "Local"
        local.mkdir()
        self.workspace = local / "KESTIR Core" / "Workspace"
        self.script = self.root / "fake_cli.py"
        self.script.write_text(FAKE_CLI)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(local), KESTIR_TEST_SECRET="s"))
        self.enterContext(patch.object(providers, "WORKSPACE", self.workspace))
        self.enterContext(patch.object(providers, "progress"))
        self.mode = "echo"
        self.enterContext(patch.object(providers, "_command",
                                       lambda name: [sys.executable, "-I", str(self.script), self.mode]))

    def run_codex(self, cancel):
        return providers.native_provider("codex", PROMPT, [], None, cancel, options=dict(request_id="r"))

    def test_real_process_stdin_cwd_and_env(self):
        result = json.loads(self.run_codex(threading.Event()))
        self.assertEqual(PROMPT, result["stdin"])
        self.assertTrue(os.path.samefile(self.workspace, result["cwd"]))
        self.assertFalse(any(PROMPT in a or str(self.workspace) in a for a in result["argv"]))
        self.assertEqual("-", result["argv"][-1])
        self.assertFalse(result["secret"])
        self.assertTrue(win_provider.check_folder(self.workspace))

    def pids(self):
        path = self.workspace / "pids.json"
        for _ in range(200):
            try:
                return json.loads(path.read_text())
            except (OSError, ValueError):
                time.sleep(.05)
        self.fail("fake CLI did not start")

    def assert_tree_ended(self, pids):
        for pid in pids:
            self.assertFalse(_alive(pid), pid)

    def test_stop_ends_descendants(self):
        self.mode = "hang"
        cancel = threading.Event()
        outcome = []
        def target():
            try:
                self.run_codex(cancel)
            except BaseException as exc:
                outcome.append(exc)
        thread = threading.Thread(target=target)
        thread.start()
        pids = self.pids()
        self.assertTrue(all(_alive(pid, 0) for pid in pids))
        started = time.monotonic()
        cancel.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 5)
        self.assertIsInstance(outcome[0], InterruptedError)
        self.assert_tree_ended(pids)

    def test_idle_timeout_ends_descendants(self):
        self.mode = "hang"
        self.enterContext(patch.object(providers, "LOCAL_IDLE_TIMEOUT", 2))
        with self.assertRaises(providers.ProviderError) as caught:
            self.run_codex(threading.Event())
        self.assertEqual("idle", caught.exception.reason)
        self.assert_tree_ended(self.pids())

    def test_deadline_ends_descendants(self):
        self.mode = "progress"
        self.enterContext(patch.object(providers, "LOCAL_TIMEOUT", 2))
        with self.assertRaises(providers.ProviderError) as caught:
            self.run_codex(threading.Event())
        self.assertEqual("deadline", caught.exception.reason)
        self.assert_tree_ended(self.pids())


@unittest.skipUnless(WINDOWS, "real Windows file system")
class WindowsFileSystemTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def junction(self, target, link):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("no junction support")
        _winapi.CreateJunction(str(target), str(link))

    def test_secure_workspace_creates_private_folder(self):
        path = self.root / "KESTIR Core" / "Workspace"
        win_provider.secure_workspace(path, base=self.root)
        win_provider.secure_workspace(path, base=self.root)
        self.assertTrue(path.is_dir())

    def test_secure_workspace_rejects_junction(self):
        (self.root / "elsewhere").mkdir()
        (self.root / "KESTIR Core").mkdir()
        self.junction(self.root / "elsewhere", self.root / "KESTIR Core" / "Workspace")
        with self.assertRaises(OSError):
            win_provider.secure_workspace(self.root / "KESTIR Core" / "Workspace", base=self.root)

    def test_check_folder_rejects_junction_component(self):
        (self.root / "real" / "sub").mkdir(parents=True)
        self.junction(self.root / "real", self.root / "link")
        self.assertTrue(win_provider.check_folder(self.root / "real" / "sub"))
        self.assertFalse(win_provider.check_folder(self.root / "link" / "sub"))
        self.assertFalse(win_provider.check_folder(self.root / "missing"))

    def test_resolve_real_files(self):
        profile, roaming, local = self.root / "u", self.root / "roaming", self.root / "local"
        env = dict(USERPROFILE=str(profile), APPDATA=str(roaming), LOCALAPPDATA=str(local),
                   PROGRAMFILES=str(self.root / "pf"))
        node = local / "Programs" / "node" / "node.exe"
        script = roaming / r"npm\node_modules\@openai\codex\bin\codex.js"
        for path in (node, script):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"x")
        self.assertEqual([str(node), str(script)], win_provider.resolve("codex", env))
        native = profile / ".local" / "bin" / "codex.exe"
        native.parent.mkdir(parents=True)
        native.write_bytes(b"")
        self.assertEqual([str(node), str(script)], win_provider.resolve("codex", env))  # empty file
        native.write_bytes(b"MZ")
        self.assertEqual([str(native)], win_provider.resolve("codex", env))
        self.assertIsNone(win_provider.resolve("claude", env))
        # A junction anywhere on the way disqualifies the binary.
        (self.root / "other" / "bin").mkdir(parents=True)
        (self.root / "other" / "bin" / "claude.exe").write_bytes(b"MZ")
        os.rename(profile / ".local", self.root / "old")
        self.junction(self.root / "other", profile / ".local")
        self.assertIsNone(win_provider.resolve("claude", env))


if __name__ == "__main__":
    unittest.main()
