"""Offline desktop provider setup. Never use installed CLIs, credentials or a real login."""
from contextlib import contextmanager
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

import core
import providers
import provider_setup as setup


def archive(*entries):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as package:
        for name, kind in entries:
            entry = tarfile.TarInfo(name)
            entry.mode = 0o755
            entry.type = kind
            entry.size = 4
            package.addfile(entry, io.BytesIO(b"fake"))
    return stream.getvalue()


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "Providers"
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(providers, "PROVIDER_ROOT", self.root))
        self.enterContext(patch.object(providers, "CLI_DIRS", (self.home / "tools",), create=True))
        self.enterContext(patch.object(setup.sys, "platform", "darwin"))
        self.enterContext(patch.object(setup.platform, "machine", return_value="arm64"))
        self.enterContext(patch.object(providers, "WINDOWS", False))
        self.enterContext(patch.object(setup.urllib.request, "urlopen", side_effect=AssertionError("network")))

    def test_missing_does_not_run_a_probe(self):
        with patch.object(subprocess, "run") as call:
            self.assertEqual(setup.status(), {name: {"state": "missing", "can_install": True}
                                             for name in ("claude", "codex")})
            with self.assertRaises(setup.SetupError):
                setup.perform("claude", "login")
            call.assert_not_called()
        self.assertFalse(self.root.exists())

    @unittest.skipIf(os.name == "nt", "POSIX test CLI")
    def test_only_status_subcommands_and_no_secrets(self):
        directory = providers.CLI_DIRS[0]
        directory.mkdir()
        for name, args, output in [("codex", "login status", "Not logged in"),
                                   ("claude", "auth status", '{"loggedIn":true,"email":"private"}')]:
            path = directory / name
            path.write_text(f"""#!/bin/sh
[ "$*" = "{args}" ] && [ -z "$OPENAI_API_KEY$ANTHROPIC_API_KEY" ] || exit 3
echo '{output}' {" >&2" if name == "codex" else ""}
exit {1 if name == "codex" else 0}
""")
            path.chmod(0o700)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "private", "ANTHROPIC_API_KEY": "private"}):
            self.assertEqual(setup.status(), {"codex": {"state": "signed_out", "can_install": False},
                                              "claude": {"state": "ready", "can_install": False}})

    def test_claude_identity_requires_a_user_and_binds_the_organization(self):
        data = dict(loggedIn=True, authMethod="claude.ai", subscriptionType="pro", orgId="org")
        with patch.object(providers, "cli_command", return_value=["fake"]), \
                patch.object(providers, "cli_environment", return_value={}), \
                patch.object(subprocess, "run") as call:
            def probe(**fields):
                call.return_value = subprocess.CompletedProcess([], 0, json.dumps(data | fields).encode())
                return setup.account_probe("claude", {})
            for email in (None, 42, "", "  "):
                self.assertIsNone(probe(email=email)["identity"])
            user = "test@example.test"
            result = probe(email=user)
            self.assertNotIn(user, repr(result))
            self.assertEqual(result["identity"], hashlib.sha256(str([user, "org"]).encode()).hexdigest())
            self.assertNotEqual(result["identity"], probe(email=user, orgId="other")["identity"])

    def test_codex_local_identity_uses_no_refresh_or_usage_request(self):
        with patch.object(providers, "cli_command", return_value=["fake"]), \
                patch.object(providers, "cli_environment", return_value={}), \
                patch.object(subprocess, "Popen") as launch:
            proc = launch.return_value.__enter__.return_value
            proc.stdin = io.BytesIO()
            user = "test@example.test"
            account = dict(type="chatgpt", email=user)
            proc.stdout = io.BytesIO(b'{"id":0,"result":{}}\n' +
                                     json.dumps(dict(id=1, result=dict(account=account))).encode() + b"\n")
            result = setup.account_probe("codex", {}, identity_only=True)
            self.assertEqual(result, dict(state="local", identity=hashlib.sha256(user.encode()).hexdigest()))
            sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
            self.assertEqual([msg["method"] for msg in sent], ["initialize", "account/read"])
            self.assertEqual(sent[1]["params"], {"refreshToken": False})
            self.assertNotIn(user, repr(sent))

    def test_failure_is_not_a_sign_out(self):
        with patch.object(providers, "cli_command", return_value=["/fake"]), \
                patch.object(providers, "cli_environment", return_value={}), \
                patch.object(subprocess, "run") as call:
            for name, code, out, state in [("codex", 0, b"Logged in using ChatGPT", "ready"),
                                            ("codex", 1, b"configuration error", "unknown"),
                                            ("claude", 1, b'{"loggedIn":false}', "signed_out"),
                                            ("claude", 1, b"private diagnostic", "unknown"),
                                            ("claude", 0, b'{"loggedIn":"yes"}', "unknown")]:
                call.return_value = subprocess.CompletedProcess([], code, out)
                self.assertEqual(setup._state(name), state)
                self.assertEqual(call.call_args.kwargs["timeout"], 4)
            call.side_effect = subprocess.TimeoutExpired("fake", 4)
            self.assertEqual(setup._state("codex"), "unknown")

    @contextmanager
    def package(self, payload, digest=None):
        response = io.BytesIO(payload)
        response.url = "https://example.invalid/fake"
        digest = digest or hashlib.sha256(payload).hexdigest()
        with patch.object(setup, "_package", return_value=(response.url, digest)), \
                patch.object(setup.urllib.request, "urlopen", return_value=response):
            yield

    @unittest.skipIf(os.name == "nt", "Mac installation directory checks")
    def test_installs_then_finds_both_providers_without_restart(self):
        data = archive(("bin/codex", tarfile.REGTYPE), ("codex-path/rg", tarfile.REGTYPE))
        for name, payload in (("codex", data), ("claude", b"standalone")):
            with self.package(payload):
                setup.perform(name, "install")
            expected = self.root / name / "bin" / name
            self.assertEqual(providers._command(name), [str(expected)])
            self.assertTrue(os.access(expected, os.X_OK))
            self.assertRaises(setup.SetupError, setup.perform, name, "install")
        self.assertEqual((self.root / "codex/codex-path/rg").read_bytes(), b"fake")
        self.assertEqual((self.root / "claude/bin/claude").read_bytes(), b"standalone")

    @unittest.skipIf(os.name == "nt", "Mac installation directory checks")
    def test_checksum_and_unsafe_archive_leave_no_installation(self):
        with self.package(b"bad", "0" * 64), self.assertRaisesRegex(setup.SetupError, "verification"):
            setup.perform("claude", "install")
        for path, kind in [("../escape", tarfile.REGTYPE), ("/escape", tarfile.REGTYPE),
                           ("bin/codex", tarfile.SYMTYPE), ("bin/code:x", tarfile.REGTYPE),
                           ("wrong-file", tarfile.REGTYPE)]:
            with self.package(archive((path, kind))), self.assertRaises(setup.SetupError):
                setup.perform("codex", "install")
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse((self.home / "escape").exists())

    @unittest.skipIf(os.name == "nt", "Mac installation directory checks")
    def test_refuses_concurrent_install_and_existing_files(self):
        self.root.mkdir()
        existing = self.root / "claude"
        existing.write_text("unchanged")
        with setup._INSTALL_LOCK, self.assertRaisesRegex(setup.SetupError, "in progress"):
            setup.perform("codex", "install")
        self.assertRaises(setup.SetupError, setup.perform, "claude", "install")
        self.assertEqual(existing.read_text(), "unchanged")

    @unittest.skipIf(os.name == "nt", "Mac installation directory checks")
    def test_refuses_linked_destination(self):
        target = self.home / "other"
        target.mkdir()
        self.root.symlink_to(target, target_is_directory=True)
        self.assertRaises(setup.SetupError, setup.perform, "codex", "install")
        self.assertFalse(any(target.iterdir()))

    @unittest.skipIf(os.name == "nt", "Mac terminal")
    def test_failed_mac_login_removes_launcher_and_hides_diagnostics(self):
        with patch.object(providers, "cli_command", return_value=["/fake"]), \
                patch.object(subprocess, "run", side_effect=OSError("private diagnostic")) as launch:
            with self.assertRaises(setup.SetupError) as caught:
                setup.perform("codex", "login")
            self.assertNotIn("private diagnostic", str(caught.exception))
            self.assertFalse(Path(launch.call_args.args[0][-1]).exists())

    @unittest.skipIf(os.name == "nt", "Mac terminal")
    def test_mac_login_quotes_path_and_passes_fixed_arguments(self):
        path = self.home / "space ' $(exit 3)" / "claude"
        path.parent.mkdir()
        path.write_text('#!/bin/sh\n[ -z "$OPENAI_API_KEY" ] || exit 7\nprintf "%s\\n" "$@"\n')
        path.chmod(0o700)
        executable = str(path)
        with patch.object(providers, "cli_command", return_value=[executable]), \
                patch.object(subprocess, "run") as launch, patch.dict(os.environ, {"OPENAI_API_KEY":"private"}):
            setup.perform("claude", "login")
            args = launch.call_args.args[0]
            self.assertEqual(args[:3], ["/usr/bin/open", "-b", "com.apple.Terminal"])
            script = Path(args[3])
            self.addCleanup(script.unlink, missing_ok=True)
            text = script.read_text()
            self.assertNotIn("private", text.replace(str(self.home), ""))
            self.assertEqual(shlex.split(text.split("exec ", 1)[1])[-3:], [executable, "auth", "login"])
            self.assertEqual(script.stat().st_mode & 0o777, 0o700)
        result = subprocess.run([str(script)], env={"HOME": str(self.home), "OPENAI_API_KEY": "private"},
                                check=True, stdout=subprocess.PIPE, timeout=3)
        self.assertEqual(result.stdout, b"auth\nlogin\n")
        self.assertFalse(script.exists())

    def test_windows_uses_new_console_without_shell(self):
        command = [r"C:\Program Files\node.exe", r"C:\User & Co\codex.js"]
        with patch.object(providers, "WINDOWS", True), patch.object(providers, "cli_command", return_value=command), \
                patch.object(providers, "cli_environment", return_value={}), \
                patch.object(subprocess, "CREATE_NEW_CONSOLE", 16, create=True), patch.object(subprocess, "Popen") as run:
            setup.perform("codex", "login")
            run.assert_called_once_with(command + ["login"], cwd=self.home, env={}, creationflags=16)

    def test_windows_installs_sandbox_and_trusted_executable(self):
        fake = Mock()
        fake.resolve.return_value = None
        fake.secure_workspace.side_effect = lambda path: path.mkdir()
        with patch.object(providers, "WINDOWS", True), patch.object(providers, "win_provider", fake, create=True):
            with self.package(archive(("bin/codex.exe", tarfile.REGTYPE),
                                      ("codex-resources/codex-command-runner.exe", tarfile.REGTYPE))):
                setup.perform("codex", "install")
            self.assertEqual(providers._command("codex"), [str(self.root / "codex/bin/codex.exe")])
            self.assertTrue((self.root / "codex/codex-resources/codex-command-runner.exe").exists())
            fake.trusted_file.return_value = False
            self.assertIsNone(providers.cli_command("codex"))

    def test_platform_matrix(self):
        for system, arch in (("darwin", "arm64"), ("darwin", "x86_64"), ("win32", "AMD64"), ("linux", "x86_64")):
            with patch.object(setup.sys, "platform", system), patch.object(setup.platform, "machine", return_value=arch):
                for provider in ("codex", "claude"):
                    package = setup._package(provider)
                    if system == "linux":
                        self.assertIsNone(package)
                    else:
                        self.assertTrue(package[0].startswith("https://"))
                        self.assertRegex(package[1], r"^[0-9a-f]{64}$")


class DesktopRouteTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "data"
        self.server = self.enterContext(core.make_server(state_dir=folder, port=0, capability="test"))
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.headers = {"Origin": "http://" + self.host, "Cookie": "kestir=test",
                        "Content-Type": "application/json", "X-Kestir": "1"}

    def request(self, data=None, expected=200, **headers):
        client = http.client.HTTPConnection(self.host, timeout=3)
        try:
            client.request("GET" if data is None else "POST", "/api/providers",
                           None if data is None else json.dumps(data), self.headers | headers)
            response = client.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, expected, body)
            return body
        finally:
            client.close()

    def test_cookie_and_native_desktop_required(self):
        with patch.object(setup, "status") as status, patch.object(setup, "perform") as perform:
            self.request(expected=403, Cookie="kestir=incorrect")
            self.request({"provider":"claude", "action":"login"}, 403, Origin="https://example.invalid")
            with patch.object(self.server.chat, "provider", Mock()):
                self.request(expected=403)
                self.request({"provider":"codex", "action":"login"}, 403)
            with patch.object(self.server, "capability", None):
                self.request(expected=403)
            status.assert_not_called()
            perform.assert_not_called()

    def test_status_and_strict_actions(self):
        with patch.object(setup, "status", return_value={"example": True}), patch.object(setup, "perform") as perform:
            self.assertEqual(self.request(), {"example": True})
            for bad in [{}, {"provider":"codex", "action":"login", "command":"--other"},
                        {"provider":"claude;exit", "action":"login"}, {"provider":["codex"], "action":"login"},
                        {"provider":"claude", "action":"logout"}]:
                self.request(bad, 400)
            perform.assert_not_called()
            self.assertEqual(self.request({"provider":"claude", "action":"install"}), {"ok": True})
            perform.assert_called_once_with("claude", "install")
            perform.side_effect = setup.SetupError("Try again.")
            self.assertIn("Try again.", json.dumps(self.request({"provider":"codex", "action":"login"}, 409)))
