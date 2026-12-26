"""Portable document policy checks. No process or shell is started."""
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
import unittest
from unittest.mock import Mock, patch

import windows
from windows import documents


class Documents(unittest.TestCase):
    def setUp(self):
        self.root = PureWindowsPath("C:/Projects/Studio")
        self.chat = Mock()
        self.chat.workspace.return_value = dict(id="default", name="Studio", path=str(self.root))
        self.enterContext(patch.object(documents, "Path", PureWindowsPath))
        self.walk = Mock(side_effect=self.hold)
        self.enterContext(patch.object(windows, "files", Mock(walk=self.walk), create=True))
        self.pinned = False
        self.open = self.enterContext(patch.object(documents.os, "startfile", create=True, side_effect=self.called))
        self.reveal = self.enterContext(patch.object(documents, "reveal", side_effect=self.called))

    @contextmanager
    def hold(self, root, parts, directory):
        self.assertEqual(root, self.root)
        if "blocked" in parts or directory != (not parts or parts[-1] == "folder"):
            raise ValueError("unavailable")
        self.pinned = True
        try:
            yield
        finally:
            self.pinned = False

    def called(self, *args):
        self.assertTrue(self.pinned)

    def perform(self, target, action="preview", **more):
        return documents.perform(self.chat, dict(target=target, workspace_id="default", action=action, **more))

    def test_preview_sections_and_directories(self):
        for target in ("./docs/Résumé.pdf", "c:/projects/STUDIO/docs/Résumé.pdf",
                       "docs\\Résumé.pdf"):
            self.assertEqual(self.perform(target)["path"], "docs/Résumé.pdf")
        page = self.perform("index.htm#clips")
        self.assertEqual((page["path"], page["fragment"]), ("index.htm", "clips"))
        folder = self.perform("./folder/")
        self.assertEqual((folder["path"], folder["directory"]), ("", "folder"))
        self.open.assert_not_called()
        self.reveal.assert_not_called()

    def test_launch_and_select_once_while_pinned(self):
        self.assertTrue(self.perform("docs/Notes 1.PDF", "native"))
        self.open.assert_called_once_with(str(self.root / "docs" / "Notes 1.PDF"), "open")
        self.assertFalse(self.pinned)
        self.perform("./folder/", "reveal")
        self.reveal.assert_called_once_with(self.root / "folder")
        self.perform("index.html#clips", "reveal")
        self.reveal.assert_called_with(self.root / "index.html")
        self.perform(".", "reveal")
        self.reveal.assert_called_with(self.root)
        self.assertFalse(self.pinned)

    def test_bad_path_or_denied_walk_never_opens(self):
        for target in ("//remote/share/f.pdf", "C:/Projects/Studio-2/f.pdf", "D:/Studio/f.pdf",
                       "C:foo.pdf", "/absolute.pdf", "folder/../other.pdf", "folder/.env", "a.txt:other.pdf",
                       ".git/data.txt", "passwords.txt", "NUL.pdf", "bad\rname.pdf", "blocked/f.pdf",
                       "doc~1.pdf", "bad./test.pdf", "x.pdf ", "x.txt\u202e.pdf", "a//b.pdf"):
            for action in ("native", "reveal", "preview"):
                with self.subTest(target=target, action=action), self.assertRaises(ValueError):
                    self.perform(target, action)
        for target in ("folder", "folder/", ".", "run.py", "run.ps1", "run.cmd", "run.exe",
                       "run.ps1.txt.exe", "go.url", "shortcut.lnk", "page.html", "page.hta", "sample.docm"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.perform(target, "native")
        with self.assertRaises(ValueError):
            self.perform("a.txt", "unknown")
        with self.assertRaises(ValueError):
            self.perform("a.txt", "native", folder="C:/")
        self.chat.workspace.return_value["id"] = "other"
        with self.assertRaises(ValueError):
            self.perform("a.txt", "native")
        self.open.assert_not_called()
        self.reveal.assert_not_called()

    def test_bundle_and_private_pipe(self):
        host = Path(__file__).parent / "windows"
        self.assertIn("'documents.py'", (host / "build.ps1").read_text(encoding="utf-8"))
        self.assertIn('if not smoke and raw.startswith(b"document ")', (host / "desktop.py").read_text(encoding="utf-8"))
        cs = (host / "KestirLocal.cs").read_text(encoding="utf-8")
        self.assertIn("e.Source != origin || browser.CoreWebView2.Source != origin", cs)
        self.assertIn("message.StartsWith(documentGate, StringComparison.Ordinal)", cs)
        self.assertIn("!event.isTrusted || event.button !== 0", cs)
        self.assertIn('body.Contains("\\r") || body.Contains("\\n")', cs)
        self.assertEqual(cs.count('WriteLine("document " + body)'), 1)
