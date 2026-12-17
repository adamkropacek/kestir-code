"""Portable meter and Windows-native storage, workspace and pipe checks. No actual model calls."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from windows import usage


class Meter(unittest.TestCase):
    def test_numeric_fields_only(self):
        event = {"timestamp":"2026-12-17T13:15:30.000Z", "type":"event_msg",
                 "payload":{"type":"token_count","rate_limits":{"limit_id":"codex","plan_type":"private text",
                    "primary":{"used_percent":12.5,"window_minutes":300,"resets_at":1800000000},
                    "secondary":{"used_percent":70,"window_duration_mins":10080},"extra":"never forwarded"}}}
        stamp, data = usage.record(json.dumps(event).encode())
        self.assertEqual(data, dict(observedAtMs=stamp, plan=None, session=dict(usedPct=12.5, resetAtMs=1800000000000),
                                    weekly=dict(usedPct=70,resetAtMs=None)))
        self.assertIsNone(usage.record(b"garbage"))
        self.assertIsNone(usage.window(True))
        self.assertIsNone(usage.window(101))
        self.assertIsNone(usage.window(float("nan")))


@unittest.skipUnless(os.name == "nt", "requires the Windows file system and launcher")
class Desktop(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.base / "Café project"
        self.folder.mkdir()
        (self.folder / "hello.txt").write_text("A naïve résumé", encoding="utf-8")
        (self.folder / ".env").write_text("unavailable")
        (self.folder / "credentials.json").write_text("{}")

    def test_workspace_and_aliases(self):
        import workspace
        import _winapi
        root = self.folder
        other = self.base / "other"
        other.mkdir()
        (other / "outside.txt").write_text("private")
        _winapi.CreateJunction(str(other), str(root / "junction"))
        os.link(other / "outside.txt", root / "hardlink.txt")
        allowed = {e["name"] for e in workspace.get_workspace(root, "list")["entries"]}
        self.assertIn("hello.txt", allowed)
        self.assertFalse(allowed & {"junction", ".env", "credentials.json"})
        self.assertEqual(workspace.get_workspace(root, "preview", "hello.txt")["content"], "A naïve résumé")
        for path in ("../other/outside.txt", r"..\other\outside.txt", "junction/outside.txt", "hardlink.txt",
                     "hello.txt:stream", "hello.txt.", ".env", "credentials.json", "C:/Windows/win.ini", "NUL"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                workspace.get_workspace(root, "preview", path)

    def test_git_read_only(self):
        import workspace
        from windows import files
        git = next((p for p in files.git_paths() if Path(p).is_file()), None)
        if not git:
            self.skipTest("Git for Windows not installed")
        def run(*args):
            subprocess.run([git, *args], cwd=self.folder, capture_output=True, check=True)
        run("init", "-q", "-b", "main")
        run("add", "hello.txt")
        run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgSign=false",
            "commit", "-q", "-m", "test")
        (self.folder / "hello.txt").write_text("Revised résumé", encoding="utf-8")
        index = (self.folder / ".git/index").read_bytes()
        result = workspace.get_workspace(self.folder, "git")
        self.assertEqual(result["branch"], "main")
        self.assertIn("+Revised résumé", result["diff"])
        self.assertEqual([x["path"] for x in result["changes"]], ["hello.txt"])
        self.assertEqual(index, (self.folder / ".git/index").read_bytes())

    def test_native_pipe_and_local_cookie(self):
        script = Path(__file__).parent / "windows/desktop.py"
        with subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", "-u", str(script), "--self-test"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                line = child.stdout.readline().decode().split()
                if len(line) != 3 or line[0] != "ready":
                    self.fail("Desktop backend did not start")
                _, port, key = line
                client = http.client.HTTPConnection("127.0.0.1", int(port), timeout=4)
                def get(path, status, **headers):
                    client.request("GET", path, headers=headers)
                    response = client.getresponse()
                    raw = response.read()
                    self.assertEqual(response.status, status)
                    return raw
                get("/", 403)
                get("/api/chats", 403, Cookie="kestir=incorrect")
                authenticated = {"Cookie":"kestir=" + key}
                get("/", 403, Origin="https://invalid.example", **authenticated)
                self.assertNotIn(key.encode(), get("/", 200, **authenticated))
                self.assertFalse(json.loads(get("/api/chats", 200, **authenticated))["chats"])
                get("/api/phone", 404, **authenticated)
                child.stdin.write(json.dumps({"folder":str(self.folder)}).encode()+b"\n")
                child.stdin.flush()
                item = json.loads(child.stdout.readline().decode().removeprefix("folder "))
                self.assertEqual(item["name"], self.folder.name)
                client.close()
            finally:
                child.stdin.close()
                child.wait(10)
            self.assertEqual(child.returncode, 0)

    def test_start_menu_migration_and_rollback(self):
        import zipfile
        # Run the real installer against a disposable Programs folder and inert binaries.
        original = (Path(__file__).parent / "windows/install.ps1").read_text(encoding="utf-8")
        menu = "[Environment]::GetFolderPath('Programs')"
        self.assertEqual(original.count(menu), 1)
        self.assertEqual(original.count("$env:LOCALAPPDATA"), 1)
        installer = self.base / "install.ps1"
        installer.write_text(original.replace(menu, "Join-Path $PSScriptRoot 'menu'")
                             .replace("$env:LOCALAPPDATA", "$PSScriptRoot"), encoding="utf-8-sig")
        with zipfile.ZipFile(self.base / "update.zip", "w") as archive:
            for name in ("KESTIR CODE.exe", "python/python.exe", "app/windows/desktop.py",
                         "app/index.html", "WebView2Loader.dll"):
                archive.writestr("KESTIR CODE/" + name, b"placeholder")
        script = self.base / "check.ps1"
        script.write_text(r"""
$ErrorActionPreference = 'Stop'
$menu = New-Item -ItemType Directory -Path "$PSScriptRoot\menu"
$legacy = "$menu\KESTIR CODE Local.lnk"
$link = "$menu\KESTIR CODE.lnk"
$old = "$PSScriptRoot\Programs\KESTIR CODE Local\old\KESTIR CODE Local.exe"
[void](New-Item -Path $old -ItemType File -Force)
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($legacy)
$shortcut.TargetPath = $old
$shortcut.Description = 'KESTIR CODE Local'
$shortcut.Save()
& "$PSScriptRoot\install.ps1" -Archive "$PSScriptRoot\update.zip"
$installed = $shell.CreateShortcut($link)
if ((Test-Path $legacy) -or $installed.Description -ne 'KESTIR CODE' -or
    $installed.TargetPath -eq $old -or !(Test-Path $installed.TargetPath)) { throw 'Migration failed' }
& "$PSScriptRoot\install.ps1" -Archive "$PSScriptRoot\update.zip"
& "$PSScriptRoot\install.ps1" -Restore
if ((Test-Path $link) -or $shell.CreateShortcut($legacy).TargetPath -ne $old) { throw 'Rollback failed' }
$other = $shell.CreateShortcut($link)
$other.TargetPath = "$PSScriptRoot\check.ps1"
$other.Save()
try { & "$PSScriptRoot\install.ps1" -Archive "$PSScriptRoot\update.zip"; throw 'Collision ignored' }
catch { if ($_.Exception.Message -notlike '*different application*') { throw } }
if ($shell.CreateShortcut($link).TargetPath -ne $other.TargetPath) { throw 'Foreign link overwritten' }
""", encoding="utf-8-sig")
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-File", str(script)], check=True, timeout=60, cwd=self.base)
