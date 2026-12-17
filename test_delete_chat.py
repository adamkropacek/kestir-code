"""Delete only synthetic conversations in a temporary SQLite database."""
import sqlite3
import unittest
from unittest.mock import patch

import core
import events
import extensions
import mobile
import outputs
import schedules
import test_sidebar_groups


class DeleteChat(unittest.TestCase):
    post = test_sidebar_groups.SidebarGroups.post
    close = test_sidebar_groups.SidebarGroups.close
    provider = test_sidebar_groups.SidebarGroups.provider

    def setUp(self):
        test_sidebar_groups.SidebarGroups.setUp(self)
        self.enterContext(patch("providers.WORKSPACE", self.root))
        self.release.set()

    def delete(self, cid, capability="desktop"):
        self.post({"action": "delete", "chat_id": cid}, capability)

    def finished(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing and not self.chat.pending, 3))

    def send(self, rid, **fields):
        cid = self.chat.submit(dict(provider="codex", text="For testing", request_id=rid, **fields))["chat_id"]
        self.finished()
        return cid

    def test_api_archive_and_validation(self):
        before = self.chat.detail("b")
        for value in (None, [], 0, 1, "true"):
            with self.assertRaises(core.Problem):
                self.chat.edit("a", {"archived": value})
        self.assertTrue(self.chat.edit("a", {"archived": True}, 40)["archived"])
        self.assertEqual(self.chat.detail("b"), before)
        self.assertFalse(self.chat.edit("a", {"archived": False})["archived"])
        for capability in (None, "wrong"):
            with self.assertRaises(core.Problem) as failure:
                self.delete("a", capability)
            self.assertEqual(failure.exception.status, 403)
        with self.assertRaises(core.Problem):
            mobile.chat_route(self.chat, "/api/sidebar", {"action": "delete", "chat_id": "a"})
        for body in ({"action":"delete"}, {"action":"delete", "chat_id":"a", "all":True},
                     {"action":"delete", "chat_id":[]}, {"action":"delete", "chat_id":"missing"}):
            with self.assertRaises(core.Problem):
                self.post(body)
        self.chat.edit("a", {"archived": True})
        self.delete("a")
        for action in (lambda: self.delete("a"), lambda: self.chat.detail("a"),
                       lambda: mobile.chat_route(self.chat, "/api/chats/a/page/40", None)):
            with self.assertRaises(core.Problem) as failure:
                action()
            self.assertEqual(failure.exception.status, 404)

    def test_busy_queued_and_still_stopping(self):
        self.release.clear()
        self.addCleanup(self.release.set)
        self.chat.submit(dict(chat_id="a", provider="codex", text="Running", request_id="busy"))
        self.assertTrue(self.started.wait(3))
        self.chat.submit(dict(chat_id="a", provider="codex", text="Queued", request_id="later", delivery="queue"))
        self.assertTrue(self.chat.edit("a", {"archived": True})["archived"])
        for status in ("running", "queued", "stopped"):
            self.assertEqual(self.chat.detail("a")["status"], status)
            with self.assertRaises(core.Problem) as blocked:
                self.delete("a")
            self.assertEqual(blocked.exception.status, 409)
            if status != "stopped":
                self.chat.stop(dict(request_id="busy" if status=="running" else "later"))
        self.release.set()
        self.finished()
        self.delete("a")

    def test_children_and_branches_survive(self):
        self.send("root", chat_id="a")
        branch = self.chat.branch({"chat_id":"a"})["id"]
        self.send("own", chat_id=branch)
        self.post(dict(action="move", chat_id=branch, parent_id="d"))
        self.post(dict(action="move", chat_id="e", parent_id="a"))
        parallel = self.send("parallel", chat_id="a", delivery="parallel")
        saved = {cid:self.chat.detail(cid)["messages"] for cid in (branch, parallel)}
        self.delete("a")
        for cid in (branch, parallel):
            row = self.chat.detail(cid)
            self.assertIsNone(row["parent_id"])
            self.assertIsNone(row["parent_request_id"])
            self.assertFalse(row["is_subsession"])
            self.assertEqual(row["messages"], saved[cid])
        self.assertEqual(self.chat.detail(branch)["sidebar_parent"], "d")
        self.assertEqual(self.chat.detail("e")["sidebar_parent"], "")
        self.assertEqual(self.chat.detail("c")["parent_id"], "b")
        self.assertEqual(extensions.activity(self.chat)["stats"]["total"], 2)
        self.delete(parallel)
        self.assertEqual(extensions.activity(self.chat)["stats"]["total"], 1)

    def test_no_replay_after_restart_or_late_draft(self):
        message = dict(provider="codex", text="For testing", request_id="first", draft_id="new")
        cid = self.chat.submit(message)["chat_id"]
        self.finished()
        self.chat.save_draft(dict(chat_id=cid, text="Draft", held="Next", provider="codex"))
        self.chat.save_draft(dict(chat_id="b", text="Keep", provider="codex"))
        with self.chat.db as db:
            db.execute("UPDATE chats SET group_name='Legacy' WHERE id=?", (cid,))
            db.execute("CREATE TABLE transferred(chat_id TEXT PRIMARY KEY REFERENCES chats(id))")
            db.execute("INSERT INTO transferred VALUES (?)", (cid,))
            db.execute("INSERT INTO outputs VALUES ('out',?,'default','txt','Report','report.txt',1,X'00',X'00')", (cid,))
        path = self.root / "report.txt"
        path.write_text("Keep this file")
        self.delete(cid)
        self.assertEqual(path.read_text(), "Keep this file")
        self.chat.close()
        self.chat = core.Chat(self.root, self.provider)
        self.assertIn("Legacy", self.chat.list_chats()["sidebar_groups"])
        self.assertEqual(self.chat.receipt("first"), {"accepted":False})
        self.assertEqual([d["text"] for d in self.chat.drafts()["drafts"]], ["Keep"])
        for table in ("outputs", "draft_origins", "held_drafts", "transferred"):
            self.assertEqual(self.chat.db.execute("SELECT count(*) FROM "+table).fetchone()[0], 0)
        for action in (lambda: self.chat.submit(message), lambda: self.chat.save_draft(message),
                       lambda: self.chat.save_draft(dict(chat_id=cid, provider="codex", text="late")),
                       lambda: self.chat.submit(dict(chat_id=cid, provider="codex", text="late", request_id="retry"))):
            with self.assertRaises(core.Problem):
                action()
        self.assertFalse(self.chat.busy())

    def test_deleting_latest_file_owner_does_not_expose_file_in_prior_chat(self):
        body = dict(action="create", workspace_id="default", kind="page", title="Example",
                    request_id="first", chat_id="a", content="Original")
        original = outputs.handle(self.chat, body)["output"]
        path = self.root / original["path"]
        path.rename(self.root / "original-copy")
        replacement = outputs.handle(self.chat, dict(body, chat_id="b", request_id="second", content="New"))["output"]
        self.assertEqual(original["path"], replacement["path"])
        before = path.read_bytes()
        self.delete("b")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(outputs.matches(self.chat, "default", original["path"], before))
        self.assertEqual(outputs.handle(self.chat, dict(action="list", workspace_id="default", chat_id="a")),
                         {"outputs":[]})

    def test_schedule_claim_and_atomic_rollback(self):
        schedules.Scheduler(self.chat)
        self.send("schedule_one", chat_id="a")
        with self.chat.db as db:
            db.execute("INSERT INTO schedules VALUES ('s','Review','Check','default','codex','daily',NULL,'10:00',1,99)")
            db.execute("INSERT INTO schedule_runs VALUES ('schedule_one','s',42,'manual','interrupted')")
            db.execute("""CREATE TRIGGER fail_delete BEFORE DELETE ON chats BEGIN
                           SELECT RAISE(ABORT,'testing rollback'); END""")
        events.progress(dict(chat_id="a",request_id="schedule_one"),
                        dict(type="assistant",message={"content":[dict(type="tool_use",name="Agent",id="task",
                                                                             input={"name":"Check"})]}))
        self.assertTrue(events.subagents("a"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.delete("a")
        self.assertTrue(events.subagents("a"))
        self.assertTrue(self.chat.receipt("schedule_one")["accepted"])
        self.assertEqual(self.chat.detail("b")["parent_id"], "a")
        self.assertEqual(self.chat.db.execute("SELECT count(*) FROM deleted_requests").fetchone()[0], 0)
        with self.chat.db as db:
            db.execute("DROP TRIGGER fail_delete")
        self.delete("a")
        self.assertFalse(events.subagents("a"))
        snapshot = schedules._snapshot(self.chat)
        self.assertTrue(snapshot["loops"][0]["enabled"])
        self.assertIsNone(snapshot["runs"][0]["chat_id"])
        self.assertEqual(snapshot["runs"][0]["status"], "done")
        self.assertEqual(self.chat.db.execute("PRAGMA foreign_key_check").fetchall(), [])
