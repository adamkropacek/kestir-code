"""Desktop outputs use temporary workspaces and an in-process fake provider only."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core
import extensions
import mobile
import output_preview
import outputs
import providers
import workspace


class Outputs(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.work = self.home / "Workspace"
        self.project = self.home / "Project"
        self.project.mkdir()
        self.enterContext(patch.object(providers, "WORKSPACE", self.work))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.chat = self.new_chat()
        self.addCleanup(lambda: self.chat.close())
        self.wid = self.chat.register_workspace(self.project)["id"]
        self.create = dict(action="create", chat_id=None, workspace_id="default", request_id="first",
                           kind="page", title="Résumé", content="Unique synthetic content 395112")

    def new_chat(self):
        return core.Chat(self.home / "state", lambda *args, **kwargs: "ok")

    def save(self, **fields):
        return outputs.handle(self.chat, self.create | fields)["output"]

    def listing(self, **fields):
        body = dict(action="list", chat_id=None, workspace_id="default") | fields
        return outputs.handle(self.chat, body)["outputs"]

    def submit(self, rid, **fields):
        return self.chat.submit(dict(request_id=rid, text="hello", provider="codex") | fields)["chat_id"]

    def test_default_is_lazy_persistent_and_contains_only_real_outputs(self):
        self.assertEqual(self.listing(), [])
        self.assertFalse(self.work.exists())
        item = self.save()
        self.assertEqual(set(item), {"id", "kind", "title", "path", "workspace_id", "created_at"})
        self.assertEqual(item["path"], "Outputs/Résumé.md")
        saved = self.work / item["path"]
        self.assertIn(self.create["content"], saved.read_text(encoding="utf-8"))
        self.assertEqual(workspace.get_workspace(self.work, "preview", item["path"])["kind"], "text")
        (saved.parent / "unrelated.md").write_bytes(b"other")
        self.chat.close()
        self.chat = self.new_chat()
        self.assertEqual(self.listing(), [item])
        self.assertEqual(self.save(), item)
        self.assertNotIn(self.create["content"].encode(), (self.chat.root / "chat.sqlite3").read_bytes())
        saved.unlink()
        self.assertEqual(self.listing(), [])
        with self.assertRaises(core.Problem):
            self.save()
        self.assertFalse(saved.exists())

    def test_file_check_binds_workspace_path_and_actual_bytes(self):
        item = self.save(workspace_id=self.wid, kind="document")
        path = item["path"]
        data = (self.project / path).read_bytes()
        self.assertTrue(outputs.matches(self.chat, self.wid, path, data))
        self.assertFalse(outputs.matches(self.chat, "default", path, data))
        self.assertFalse(outputs.matches(self.chat, self.wid, path + "x", data))
        self.assertFalse(outputs.matches(self.chat, self.wid, path, data + b"x"))
        self.assertFalse(outputs.matches(self.chat, self.wid, path, None))

    def test_desktop_features_are_unavailable_without_desktop_capability(self):
        for server in (SimpleNamespace(chat=self.chat), SimpleNamespace(chat=self.chat, capability=None)):
            for method, path, body in [("POST", "/api/outputs", self.create),
                                       ("GET", "/api/processes/sample", {})]:
                with self.assertRaises(core.Problem) as denied:
                    extensions.route(server, method, path, body)
                self.assertEqual(denied.exception.status, 403)
        self.assertFalse(self.work.exists())
        for remote in (True, False):
            self.assertNotIn(b"/overview.js", mobile.app_html(remote=remote))

    def test_preview_uses_only_original_bytes_and_never_opens_replacements(self):
        record = self.chat.workspace(self.wid)
        body = 'Test <script> [link](https://example.test) &amp; a@b.test &#91;'
        for kind in ("document", "presentation", "spreadsheet", "page"):
            item = self.save(workspace_id=self.wid, kind=kind, content=body, request_id=kind)
            path = item["path"]
            preview = output_preview.generated_preview(self.chat, record, path)
            if kind == "page":
                self.assertIn(body, preview["content"])
            else:
                self.assertIn("&lt;script&gt;", preview["content"])
                self.assertNotIn("<script>", preview["content"])
            (self.project / path).write_bytes(b"replaced")
            with patch.object(output_preview, "ZipFile", side_effect=AssertionError):
                self.assertIsNone(output_preview.generated_preview(self.chat, record, path))

    def test_reused_name_does_not_transfer_another_chats_file_or_preview(self):
        cid = self.submit("one")
        other = self.submit("two")
        original = self.save(chat_id=cid)
        path = self.work / original["path"]
        before = path.read_bytes()
        path.unlink()
        replacement = self.save(chat_id=other, request_id="replacement", content="Other chat")
        self.assertEqual(original["path"], replacement["path"])
        self.assertEqual(self.listing(chat_id=cid), [])
        self.assertEqual(self.listing(chat_id=other), [replacement])
        self.assertFalse(outputs.matches(self.chat, "default", original["path"], before))
        with self.assertRaises(core.Problem):
            self.save(chat_id=cid)

    def test_independent_slots_and_transactional_first_message(self):
        first = self.save(draft_id="a")
        second = self.save(draft_id="b", request_id="second")
        main = self.save(request_id="main")
        with patch.object(self.chat, "_promote_followup", side_effect=core.Problem(409, "Test rollback")):
            with self.assertRaises(core.Problem):
                self.submit("rollback", draft_id="a")
        self.assertEqual(self.listing(draft_id="a"), [first])
        cid = self.submit("sent", draft_id="a")
        self.assertEqual(self.listing(chat_id=cid), [first])
        self.assertEqual(self.listing(draft_id="a"), [])
        self.assertEqual(self.listing(draft_id="b"), [second])
        self.assertEqual(self.listing(chat_id=self.submit("phone_mock")), [])
        self.assertEqual(self.listing(chat_id=self.submit("schedule_mock")), [])
        self.assertEqual(self.listing(), [main])
        self.assertEqual(self.listing(chat_id=self.submit("local")), [main])
        self.assertEqual(self.listing(), [])

    def test_scope_and_remote_conversation_use_only_registered_local_folder(self):
        cid = self.submit("one", workspace_id=self.wid)
        other = self.submit("two", workspace_id=self.wid)
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE chats SET machine='server',server_workspace='/ignored' WHERE id=?", (cid,))
        item = self.save(workspace_id=self.wid, chat_id=cid)
        self.assertTrue((self.project / item["path"]).is_file())
        self.assertFalse(self.work.exists())
        self.assertEqual(self.listing(chat_id=cid, workspace_id=self.wid), [item])
        self.assertEqual(self.listing(chat_id=other, workspace_id=self.wid), [])
        self.assertEqual(self.listing(workspace_id=self.wid), [])
        for bad in (dict(chat_id=cid), dict(chat_id="missing"), dict(workspace_id="pc"),
                    dict(workspace_id="server"), dict(workspace_id="view_123")):
            with self.subTest(bad=bad), self.assertRaises(core.Problem):
                self.listing(**bad)
            with self.subTest(bad=bad), self.assertRaises(core.Problem):
                self.save(request_id="wrong", **bad)
        self.chat.edit(cid, {"workspace_id": "default"})
        self.assertEqual(self.listing(chat_id=cid), [])
        with self.assertRaises(core.Problem):
            self.listing(chat_id=cid, workspace_id=self.wid)

    def test_request_retries_and_duplicate_names_are_independent(self):
        folder = self.work / "Outputs"
        folder.mkdir(parents=True)
        existing = folder / "Notes.md"
        existing.write_bytes(b"original")
        with ThreadPoolExecutor(max_workers=5) as pool:
            same = list(pool.map(lambda _: self.save(title="Notes.md"), range(6)))
            others = list(pool.map(lambda i: self.save(title="Notes", request_id=f"new{i}"), range(3)))
        self.assertEqual(same, [same[0]] * len(same))
        self.assertEqual(same[0]["path"], "Outputs/Notes (2).md")
        self.assertEqual({i["path"] for i in others}, {f"Outputs/Notes ({i}).md" for i in (3, 4, 5)})
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertEqual(len(self.listing()), 4)
        for changed in (dict(title="Changed"), dict(content="changed"), dict(kind="site"),
                        dict(draft_id="other"), dict(workspace_id=self.wid)):
            with self.subTest(changed=changed), self.assertRaises(core.Problem) as error:
                self.save(**(dict(title="Notes.md") | changed))
            self.assertEqual(error.exception.status, 409)

    def test_order_and_limit_when_multiple_saves_share_a_timestamp(self):
        with patch.object(core, "now", return_value=12345), patch.object(outputs, "MAX_LIST", 2):
            self.save(request_id="one")
            second = self.save(request_id="two")
            last = self.save(request_id="three")
            self.assertEqual(self.listing(), [last, second])

    def test_reject_invalid_names_content_and_parameters_before_writing(self):
        bad_names = ("", "  ", ".", "..", ".env", "  .git", "foo.env", "id_ed25519", "apiKey",
                     "Credentials", "klíče", "CON", "con.txt", "NUL", "LPT¹", "COM1.docx",
                     "../escape", "/absolute", "a\\b", "a:b", "a*", "end.", "a\0b", "a\nb",
                     "\u202eabc", "\ud800", "A" * 121, None, [])
        for title in bad_names:
            with self.subTest(title=repr(title)), self.assertRaises(core.Problem):
                self.save(title=title)
        for change in (dict(action="delete"), dict(action=[]), dict(chat_id=0), dict(workspace_id=[]),
                       dict(chat_id="fake", draft_id="draft"), dict(path="escape"), dict(kind=[]),
                       dict(kind="exe"), dict(draft_id="../x"), dict(content=None), dict(content="\ud800"),
                       dict(content="x" * (outputs.MAX_CONTENT + 1)), dict(content="x\0y"),
                       dict(request_id=""), dict(request_id=[]), dict(server_workspace="/ignored")):
            with self.subTest(keys=list(change)), self.assertRaises(core.Problem):
                self.save(**change)
        with self.assertRaises(core.Problem):
            self.listing(content="not a list option")
        self.assertFalse(self.work.exists())

    @unittest.skipIf(os.name == "nt", "Creating links may require elevation on Windows")
    def test_directory_links_are_rejected_and_leaf_links_never_followed(self):
        self.work.symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(core.Problem):
            self.save()
        self.work.unlink()
        self.work.mkdir()
        folder = self.work / "Outputs"
        folder.symlink_to(self.project, target_is_directory=True)
        with self.assertRaises(core.Problem):
            self.save()
        self.assertEqual(list(self.project.iterdir()), [])
        folder.unlink()
        folder.mkdir()
        target = self.project / "outside"
        (folder / "test.md").symlink_to(target)
        item = self.save(title="test")
        self.assertEqual(item["path"], "Outputs/test (2).md")
        self.assertFalse(target.exists())
        actual = self.work / item["path"]
        actual.unlink()
        actual.symlink_to(target)
        self.assertEqual(self.listing(), [])
        self.assertFalse(target.exists())

    @unittest.skipIf(os.name == "nt", "Creating links may require elevation on Windows")
    def test_default_parent_link_and_registered_folder_swap(self):
        alias = self.home / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        with patch.object(providers, "WORKSPACE", alias / "new"), self.assertRaises(core.Problem):
            self.save()
        self.assertEqual(list(self.project.iterdir()), [])
        replacement = self.home / "moved"
        self.project.rename(replacement)
        self.project.symlink_to(replacement, target_is_directory=True)
        with self.assertRaises(core.Problem):
            self.save(workspace_id=self.wid)
        self.assertEqual(list(replacement.iterdir()), [])

    def test_write_and_database_failure_leave_no_partial_file(self):
        with patch("outputs.os.fsync", side_effect=OSError("test detail")), self.assertRaises(core.Problem) as error:
            self.save()
        self.assertNotIn("test detail", str(error.exception))
        self.assertEqual(list((self.work / "Outputs").iterdir()), [])
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("""CREATE TRIGGER reject_output BEFORE INSERT ON outputs
                                    BEGIN SELECT RAISE(FAIL,'test rollback'); END""")
        with self.assertRaises(core.Problem):
            self.save()
        self.assertEqual(list((self.work / "Outputs").iterdir()), [])
        self.assertEqual(self.listing(), [])

    def test_renderer_rejection_creates_nothing(self):
        with patch("output_formats.render", side_effect=ValueError("Limit exceeded.")):
            with self.assertRaisesRegex(core.Problem, "Limit exceeded"):
                self.save(content="")
        self.assertFalse(self.work.exists())
