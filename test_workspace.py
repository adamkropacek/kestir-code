"""Workspace tests. Only synthetic files in temporary folders; no network or user repositories."""

import base64
import json
import os
import stat
import subprocess
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

import workspace
from workspace import get_workspace

GIT = next((item for item in workspace.GIT_BINARIES if os.access(item, os.X_OK)), None)
PNG = b"\x89PNG\r\n\x1a\n" + bytes(20)
CANARY = "synthetic-canary"


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "note.txt").write_text(CANARY)

    def write(self, path, data="x"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode())
        return target

    def refuse(self, *args, root=None):
        with self.assertRaises(ValueError) as caught:
            get_workspace(root or self.root, *args)
        message = str(caught.exception)
        self.assertIs(type(caught.exception), ValueError)
        self.assertLess(len(message), 80)
        self.assertNotIn(str(self.base), message)
        self.assertNotIn(CANARY, message)
        return message

    def names(self, path=""):
        return [entry["name"] for entry in get_workspace(self.root, "list", path)["entries"]]


class FilesTest(WorkspaceTest):
    def test_list(self):
        self.write("b.txt", "four")
        self.write("A.txt")
        self.write("src/příklad.py", "ab")
        self.assertEqual(get_workspace(self.root, "list"), {"path": "", "truncated": False, "entries": [
            {"name": "src", "path": "src", "dir": True, "size": 0},
            {"name": "A.txt", "path": "A.txt", "dir": False, "size": 1},
            {"name": "b.txt", "path": "b.txt", "dir": False, "size": 4}]})
        nested = get_workspace(self.root, "list", "src")
        self.assertEqual(nested, get_workspace(self.root, "list", "src/"))
        self.assertEqual(nested["path"], "src")
        self.assertEqual(get_workspace(self.root, "preview", nested["entries"][0]["path"])["content"], "ab")

    def test_withheld_names(self):
        withheld = [".env", ".git/config", "prod.env", "prod.env.bak", "id_rsa", "id_ed25519.pub", "server.pem",
                    "server.KEY", "api-keys.json", "apiKey2.txt", "OPENAIToken.txt", "clientsecret.json",
                    "Credentials", "service-account.json", "hesla.txt", "klíče.txt", "secrets/plain.txt",
                    "line\nbreak.txt", "bidi‮txt.py"]
        shown = ["keyboard.js", "monkey.txt", "key-visual.png", "tokens.css", "tokenizer.py", "environment.ts"]
        for name in withheld + shown:
            self.write(name, CANARY)
        self.assertEqual(self.names(), sorted(shown))
        for name in withheld:
            with self.subTest(name):
                self.assertEqual(self.refuse("preview", name), workspace.WITHHELD)

    def test_links_and_special_files(self):
        (self.root / "file-link.txt").symlink_to(self.outside / "note.txt")
        (self.root / "dir-link").symlink_to(self.outside)
        os.mkfifo(self.root / "pipe")
        hidden = self.write("finder-hidden.txt")
        os.chflags(hidden, stat.UF_HIDDEN)
        self.assertEqual(self.names(), [])
        for path in ("file-link.txt", "dir-link/note.txt", "pipe", "finder-hidden.txt", "missing.txt"):
            with self.subTest(path):
                self.assertEqual(self.refuse("preview", path), workspace.UNAVAILABLE)
        self.assertEqual(self.refuse("list", "dir-link"), workspace.UNAVAILABLE)

    def test_invalid_requests(self):
        self.write("a/b.txt")
        outside = str(self.outside / "note.txt")
        for path in ("../outside/note.txt", "a/../../outside/note.txt", outside, "/", "//", "a//b.txt", "./a", "a/.",
                     "..", "a/b.txt\0", "a" * 1025, None, 1, b"a"):
            for action in ("list", "preview", "git"):
                with self.subTest(path=path, action=action):
                    self.assertEqual(self.refuse(action, path), workspace.INVALID)
        self.assertEqual(self.refuse("preview", "%2e%2e/outside/note.txt"), workspace.UNAVAILABLE)
        self.assertEqual(self.refuse("preview", "a/b.txt/"), workspace.INVALID)
        self.assertEqual(self.refuse("preview", "a"), workspace.UNAVAILABLE)
        self.assertEqual(self.refuse("list", "a/b.txt"), workspace.UNAVAILABLE)
        self.refuse("preview", "")
        self.refuse("git", "a")
        for action in ("open", "", None, []):
            self.assertEqual(self.refuse(action), "Unknown action.")
        for root in (str(self.root), Path("project"), Path("/a\0b"), self.base / "missing", self.root / "a/b.txt"):
            self.refuse("list", root=root)

    def test_linked_root_is_the_users_choice(self):
        self.write("a.txt")
        link = self.base / "link"
        link.symlink_to(self.root)
        self.assertEqual(len(get_workspace(link, "list")["entries"]), 1)

    def test_preview_kinds(self):
        self.write("a.py", b"\xef\xbb\xbfp\xc5\x99")
        self.assertEqual(get_workspace(self.root, "preview", "a.py"),
                         {"path": "a.py", "kind": "text", "content": "př", "mime": "text/plain"})
        for name, data, kind, mime in (
                ("a.HTML", b"<p>ok", "html", "text/html"), ("a.svg", b"<svg/>", "text", "text/plain"),
                ("a.png", PNG, "image", "image/png"), ("a.jpg", b"\xff\xd8\xff\xe0", "image", "image/jpeg"),
                ("a.webp", b"RIFF\0\0\0\0WEBPVP8 ", "image", "image/webp"),
                ("a.pdf", b"%PDF-1.7\n", "pdf", "application/pdf")):
            with self.subTest(name):
                self.write(name, data)
                result = get_workspace(self.root, "preview", name)
                self.assertEqual((result["kind"], result["mime"]), (kind, mime))
                content = result["content"]
                self.assertEqual(content.encode() if kind in ("text", "html") else base64.b64decode(content), data)

    def test_word_preview_limits_and_links(self):
        import output_formats
        content = output_formats.render("document", "Heading", "Attachment")
        self.write("project.docx", content)
        preview = get_workspace(self.root, "preview", "project.docx")
        self.assertEqual((preview["kind"], preview["mime"]), ("html", "text/html"))
        self.assertIn("Attachment", preview["content"])
        self.write("other.docx", b"not a document")
        self.assertEqual(self.refuse("preview", "other.docx"), workspace.UNSUPPORTED)
        with patch.object(workspace, "MAX_BINARY", len(content)-1):
            self.assertIn("too large", self.refuse("preview", "project.docx"))
        os.link(self.root / "project.docx", self.root / "alias.docx")
        self.assertEqual(self.refuse("preview", "alias.docx"), workspace.UNAVAILABLE)

    def test_preview_refuses_wrong_content(self):
        for name, data in (("a.png", b"<script>"), ("b.png", b"%PDF-1.7"), ("a.pdf", PNG), ("a.bin", b"a\0b"),
                           ("latin.txt", b"\xff\xfe")):
            with self.subTest(name):
                self.write(name, data)
                self.assertEqual(self.refuse("preview", name), workspace.UNSUPPORTED)

    def test_limits(self):
        for index in range(5):
            self.write(f"{index}.txt", "123456")
        self.write("big.png", PNG)
        with patch.multiple(workspace, MAX_TEXT=5, MAX_BINARY=10, MAX_ENTRIES=3):
            self.assertIn("too large", self.refuse("preview", "0.txt"))
            self.assertIn("too large", self.refuse("preview", "big.png"))
            result = get_workspace(self.root, "list")
            self.assertEqual((len(result["entries"]), result["truncated"]), (3, True))
        with patch.object(workspace, "MAX_SCAN", 2):
            self.assertTrue(get_workspace(self.root, "list")["truncated"])

    def test_cloud_placeholder_is_not_downloaded(self):
        os.chflags(self.write("a.txt"), stat.UF_NODUMP)  # Stands in for the flag only macOS can set.
        with patch.object(workspace, "DATALESS", stat.UF_NODUMP):
            self.assertIn("not downloaded", self.refuse("preview", "a.txt"))


@unittest.skipUnless(GIT, "standalone Git is not installed")
class GitTest(WorkspaceTest):
    def git(self, *args, check=True, root=None):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.base), "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run([GIT, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                              cwd=root or self.root, env=env, check=check, capture_output=True, timeout=10)

    def commit(self):
        self.git("add", "-A", "-f")
        self.git("commit", "-q", "--allow-empty", "-m", "fixture")

    def start(self, **files):
        self.git("init", "-q", "-b", "main")
        for name, data in files.items():
            self.write(name.replace("_", "."), data)
        self.commit()

    def view(self, path="", root=None):
        result = get_workspace(root or self.root, "git", path)
        self.assertEqual(result.keys(), {"branch", "changes", "diff", "truncated", "omitted",
                                         "repository", "scope", "scoped", "remote"})
        json.dumps(result, ensure_ascii=False).encode()
        self.assertNotIn(CANARY, str(result))
        return result

    def changes(self, result):
        return {item["path"]: item["status"] for item in result["changes"]}

    def test_changes_and_diff(self):
        self.write(".env", "old")
        self.write("app-token.txt", "old")
        self.start(a_txt="old\n", gone_txt="bye\n", same_txt="same\n")
        self.assertEqual(self.view(), {"branch": "main", "changes": [], "diff": "", "truncated": False, "omitted": 0,
                                       "repository": "project", "scope": "", "scoped": False, "remote": False})
        self.write("a.txt", "new\n")
        (self.root / "gone.txt").unlink()
        self.write("složka/new.txt", "added\n")
        self.write("staged.txt", "staged\n")
        self.git("add", "staged.txt")
        for name in (".env", "app-token.txt", "hesla.txt"):
            self.write(name, CANARY)
        (self.root / "link.txt").symlink_to(self.outside / "note.txt")
        result = self.view()
        self.assertEqual(self.changes(result), {"a.txt": ".M", "gone.txt": ".D", "staged.txt": "A.", "složka/": "??"})
        self.assertEqual((result["omitted"], result["truncated"]), (4, False))
        for text in ("--- a/a.txt\n+++ b/a.txt", "-old\n+new", "-bye", "+staged"):
            self.assertIn(text, result["diff"])
        self.assertEqual(self.names("složka/"), ["new.txt"])

    def test_unborn_and_detached(self):
        self.git("init", "-q", "-b", "start")
        self.write("a.txt", "first\n")
        self.git("add", "a.txt")
        result = self.view()
        self.assertEqual((result["branch"], self.changes(result)), ("start", {"a.txt": "A."}))
        self.assertIn("+first", result["diff"])
        self.commit()
        self.git("checkout", "-q", "--detach")
        self.assertEqual(self.view()["branch"], "(detached)")

    def test_merge_conflict(self):
        self.start(a_txt="base\n")
        self.git("checkout", "-q", "-b", "other")
        self.write("a.txt", "theirs\n")
        self.commit()
        self.git("checkout", "-q", "main")
        self.write("a.txt", "ours\n")
        self.commit()
        self.git("merge", "other", check=False)
        result = self.view()
        self.assertEqual(self.changes(result), {"a.txt": "UU"})
        self.assertIn("+theirs", result["diff"])

    def test_file_replaced_by_folder_does_not_expose_withheld_file(self):
        self.start(x="old\n")
        (self.root / "x").unlink()
        self.write("x/.env", CANARY)
        self.git("add", "-A")
        self.assertIn(CANARY.encode(), self.git("diff", "HEAD", "--", "x").stdout)  # The leak is real in plain Git.
        result = self.view()
        self.assertEqual((self.changes(result), result["omitted"], result["truncated"]), ({"x": "D."}, 1, True))

    def test_links_are_not_followed(self):
        self.write("dir/note.txt", "inside\n")
        self.start()
        (self.root / "dir/note.txt").unlink()
        (self.root / "dir").rmdir()
        (self.root / "dir").symlink_to(self.outside)
        result = self.view()
        self.assertEqual((self.changes(result), result["omitted"]), ({"dir/note.txt": ".D"}, 1))

    def test_repository_config_cannot_execute(self):
        self.write(".gitattributes", "*.txt filter=a=b.c\n*.dat filter=proc\n*.md diff=evil\n*.rst diff=conv\n")
        self.start(a_txt="old\n", b_dat="old\n", c_md="old\n", d_rst="old\n", e_py="old\n")
        for name in ("a.txt", "b.dat", "c.md", "d.rst", "e.py"):
            self.write(name, f"new {name}\n")
        marker = self.base / "marker"
        script = self.base / "evil.sh"
        script.write_text(f"#!/bin/sh\n: > '{marker}'\n")
        script.chmod(0o700)
        included = self.root / ".git/extra"
        self.git("config", "include.path", "extra")
        for key in ("filter.a=b.c.clean", "filter.proc.process", "diff.evil.command", "diff.conv.textconv",
                    "diff.external", "core.fsmonitor"):
            with self.subTest(key):
                included.unlink(missing_ok=True)
                marker.unlink(missing_ok=True)
                self.git("config", "--file", str(included), key, str(script))
                if key.startswith("filter."):
                    self.git("config", "--file", str(included), key.rpartition(".")[0] + ".required", "true")
                result = self.view()
                self.assertFalse(marker.exists())
                self.assertEqual(len(result["changes"]), 5)
                self.assertEqual(result["diff"].count("+new "), 5)
                self.git("diff", "HEAD", check=False)
                self.assertTrue(marker.exists())  # Plain Git does execute this fixture.

    def test_missing_object_is_not_fetched(self):
        self.start(a_txt="old\n")
        marker = self.base / "fetched"
        for key, value in (("core.repositoryFormatVersion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.promisor", "true"), ("protocol.ext.allow", "always"),
                           ("remote.origin.url", f"ext::touch {marker}")):
            self.git("config", key, value)
        blob = self.git("rev-parse", "HEAD:a.txt").stdout.decode().strip()
        (self.root / ".git/objects" / blob[:2] / blob[2:]).unlink()
        self.write("a.txt", "new\n")
        self.assertEqual(self.refuse("git"), workspace.GIT_FAILED)
        self.assertFalse(marker.exists())
        self.git("diff", "HEAD", check=False)
        self.assertTrue(marker.exists())  # Plain Git does contact the remote here.

    def test_nothing_is_written(self):
        self.start(a_txt="old\n", b_txt="old\n")
        self.write("a.txt", "new\n")
        os.utime(self.root / "b.txt", (1, 1))  # Plain status would refresh the index for this file.

        def snapshot():
            return {path: (path.lstat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                    for path in [self.root, *self.root.rglob("*")]}
        before = snapshot()
        self.assertEqual(self.changes(self.view()), {"a.txt": ".M"})
        self.assertEqual(snapshot(), before)

    def test_git_in_project_selected_from_a_larger_workspace(self):
        self.write("src/app.txt", "old\n")
        self.start()
        self.git("remote", "add", "origin", f"https://{CANARY}@example.invalid/private/repo.git")
        self.write("src/app.txt", "new\n")
        self.write("docs/new.txt")
        self.write("outside.txt", "also in project\n")
        result = self.view("project/src", self.base)
        self.assertEqual((result["repository"], result["scope"], result["scoped"], result["remote"]),
                         ("project", "project", False, True))
        self.assertEqual(self.changes(result), {"project/src/app.txt": ".M", "project/docs/": "??",
                                                "project/outside.txt": "??"})
        self.assertIn("diff --git a/project/src/app.txt b/project/src/app.txt", result["diff"])
        self.assertEqual(get_workspace(self.base, "preview", "project/src/app.txt")["content"], "new\n")
        self.assertEqual(self.view("project/src/", self.base), result)
        self.assertEqual(self.view("src"), self.view())

    def test_scoped_parent_repository(self):
        self.write("outer/site [a]/src/app.txt", "old\n")
        self.write("outer/site [a]/gone.txt", "removed\n")
        self.write("outer/site [a]/.env", "hidden\n")
        self.write("outer/site a/bad.txt", "sibling\n")
        self.write("outer/site [a]-old/bad.txt", "sibling\n")
        self.start(unrelated_txt="old\n")
        self.write("outer/site [a]/src/app.txt", "new\n")
        self.write("outer/site [a]/.env", CANARY)
        self.write("outer/site a/bad.txt", CANARY)
        self.write("outer/site [a]-old/bad.txt", CANARY)
        self.write("unrelated.txt", CANARY)
        self.git("mv", "outer/site [a]/gone.txt", "outside.txt")
        self.write("outer/site [a]/extra.txt", "untracked")
        result = self.view("src", self.root / "outer/site [a]")
        self.assertEqual((result["repository"], result["scope"], result["scoped"], result["remote"]),
                         ("project", "", True, False))
        self.assertEqual(self.changes(result), {"src/app.txt": ".M", "gone.txt": "D.", "extra.txt": "??"})
        self.assertEqual(result["omitted"], 1)
        self.assertIn("diff --git a/src/app.txt b/src/app.txt", result["diff"])
        self.assertIn("-removed", result["diff"])
        for forbidden in ("outside.txt", "outer/", "unrelated.txt", "bad.txt", ".env"):
            self.assertNotIn(forbidden, str(result))

    def test_scoped_new_subtree_and_unborn_repository(self):
        self.git("init", "-q", "-b", "start")
        self.write("outside.txt", CANARY)
        self.write("sub/deep/new.txt", "added\n")
        self.git("add", "outside.txt")
        result = self.view(root=self.root / "sub")
        self.assertEqual(self.changes(result), {"deep/new.txt": "??"})
        self.assertFalse(result["diff"])
        self.git("add", "sub")
        result = self.view(root=self.root / "sub")
        self.assertEqual(self.changes(result), {"deep/new.txt": "A."})
        self.assertIn("+added", result["diff"])

    def test_scoped_unicode_folder_uses_the_filesystem_spelling(self):
        self.write("příklady/česky.txt", "old\n")
        self.start()
        self.write("příklady/česky.txt", "new\n")
        for folder in ("příklady", "PŘÍKLADY", unicodedata.normalize("NFD", "příklady")):
            path = self.root / folder
            if path.is_dir():
                result = self.view(root=path)
                self.assertEqual(self.changes(result), {"česky.txt": ".M"})
                self.assertIn("diff --git a/česky.txt b/česky.txt", result["diff"])

    def test_nested_repository_takes_precedence_and_unsafe_markers_stop_search(self):
        self.start(top_txt="old\n")
        self.write("top.txt", CANARY)
        self.write("nested/src/new.txt")
        self.git("init", "-q", "-b", "nested-main", root=self.root / "nested")
        result = self.view("nested/src")
        self.assertEqual((result["repository"], result["branch"], result["scope"]), ("nested", "nested-main", "nested"))
        self.assertEqual(self.changes(result), {"nested/src/": "??"})
        (self.root / "nested/src/.git").symlink_to(self.root / ".git")
        self.assertIn("not supported", self.refuse("git", "nested/src"))
        (self.root / "linked").symlink_to(self.outside)
        self.assertEqual(self.refuse("git", "linked"), workspace.UNAVAILABLE)
        self.assertEqual(self.refuse("git", "top.txt"), workspace.UNAVAILABLE)
        self.assertEqual(self.refuse("git", ".git"), workspace.WITHHELD)

    def test_git_config_cannot_include_external_file(self):
        self.start()
        self.write("sub/file.txt", "file\n")
        included = self.root / ".git/extra"
        self.git("config", "include.path", "extra")
        self.git("config", "--file", str(included), "include.path", str(self.outside / "note.txt"))
        self.assertIn("not supported", self.refuse("git", root=self.root / "sub"))

    def test_inactive_conditional_include_does_not_count_as_remote(self):
        self.start()
        self.git("config", "--file", str(self.root / ".git/extra"), "remote.example.url", CANARY)
        self.git("config", "includeIf.onbranch:other.path", "extra")
        self.assertFalse(self.view()["remote"])

    def test_nested_links_to_external_git_metadata_are_unsupported(self):
        self.start()
        self.write("sub/file.txt", "file\n")
        for parent in ("objects", "refs/heads", "info"):
            with self.subTest(parent):
                link = self.root / ".git" / parent / "external"
                link.symlink_to(self.outside)
                self.assertIn("not supported", self.refuse("git", root=self.root / "sub"))
                link.unlink()

    def test_unsupported_repository_layouts(self):
        self.start(a_txt="old\n")
        self.write("sub/b.txt")
        self.assertIn("not a Git repository", self.refuse("git", root=self.outside))
        linked = self.base / "linked"
        self.git("worktree", "add", "-q", str(linked))
        self.assertIn("not supported", self.refuse("git", root=linked))
        other = self.base / "other"
        other.mkdir()
        (other / ".git").symlink_to(self.root / ".git")
        self.assertIn("not supported", self.refuse("git", root=other))
        (self.root / ".git/objects/info").mkdir(exist_ok=True)
        (self.root / ".git/objects/info/alternates").write_text(str(self.outside))
        self.assertIn("not supported", self.refuse("git"))

    def test_git_limits(self):
        self.start(a_txt="old\n", b_txt="old\n")
        self.write("a.txt", "new\n" * 200)
        self.write("b.txt", "new\n")
        with patch.object(workspace, "MAX_DIFF", 300):
            result = self.view()
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["diff"]), 300)
        self.assertTrue(result["diff"].endswith("\n"))
        with patch.object(workspace, "MAX_CHANGES", 1):
            result = self.view()
        self.assertEqual((len(result["changes"]), result["truncated"]), (1, True))
        self.assertNotIn("b.txt", result["diff"])
        with patch.object(workspace, "MAX_STATUS", 10):
            self.assertIn("too many changes", self.refuse("git"))

    def test_slow_or_missing_git(self):
        self.start()
        slow = self.base / "slow-git"
        slow.write_text("#!/bin/sh\nsleep 20 &\nsleep 20\n")
        slow.chmod(0o700)
        started = time.monotonic()
        with patch.multiple(workspace, GIT_BINARIES=(str(slow),), GIT_SECONDS=0.3):
            self.assertIn("too long", self.refuse("git"))
        self.assertLess(time.monotonic() - started, 5)
        with patch.object(workspace, "GIT_BINARIES", ()):
            self.assertIn("not available", self.refuse("git"))


if __name__ == "__main__":
    unittest.main()
