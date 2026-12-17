"""Sidebar placement only. Isolated SQLite, no sockets, user catalogs or real provider."""
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core


class SidebarGroups(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Local"
        self.root.mkdir()
        self.enterContext(patch("providers.codex_models", return_value=[]))
        self.enterContext(patch("providers.claude_models", return_value=[]))
        # A previous installation has group_name and parent_id but no sidebar metadata.
        db = sqlite3.connect(self.root / "chat.sqlite3")
        try:
            db.executescript("""
                CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,provider TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,group_name TEXT NOT NULL DEFAULT '',parent_id TEXT);
                INSERT INTO chats VALUES ('a','A','codex',1,'Legacy',NULL),('b','B','codex',2,'Legacy','a'),
                    ('c','C','codex',3,'','b'),('d','D','codex',4,'',NULL),('e','E','codex',5,'',NULL);
            """)
        finally:
            db.close()
        self.started, self.release = threading.Event(), threading.Event()
        self.chat = core.Chat(self.root, self.provider)
        self.addCleanup(self.close)

    def provider(self, name, text, history, image, cancel):
        self.started.set()
        self.release.wait(5)
        return "ok"

    def close(self):
        self.release.set()
        self.chat.close()

    def post(self, body, capability="desktop"):
        raw = json.dumps(body).encode()
        headers = Message()
        for key, value in (("Host", "127.0.0.1:1234"), ("Origin", "http://127.0.0.1:1234"),
                           ("Content-Type", "application/json"), ("Content-Length", str(len(raw))),
                           ("X-Kestir", "1"), ("Cookie", "kestir=desktop")):
            headers[key] = value
        server = SimpleNamespace(chat=self.chat, capability=capability, server_port=1234, extension_route=None)
        request = SimpleNamespace(command="POST", path="/api/sidebar", headers=headers, rfile=BytesIO(raw), server=server)
        self.assertEqual(core.Handler.route(request), {"ok": True})

    def move(self, cid, **target):
        self.post(dict(action="move", chat_id=cid, **target))

    def groups(self):
        return self.chat.list_chats()["sidebar_groups"]

    def test_migration_restart_and_empty_groups(self):
        self.assertEqual(self.groups(), ["Legacy"])
        self.assertIsNone(self.chat.detail("b")["sidebar_parent"])
        self.post(dict(action="create", name="   First   group  "))
        self.post(dict(action="create", name="Empty"))
        self.move("b", group="First group")
        self.move("e", parent_id="b")
        self.chat.close()
        self.chat = core.Chat(self.root, self.provider)
        self.assertCountEqual(self.groups(), ["Legacy", "First group", "Empty"])
        items = {c["id"]: c for c in self.chat.list_chats()["chats"]}
        self.assertEqual((items["b"]["sidebar_parent"], items["b"]["parent_id"]), ("", "a"))
        self.assertEqual((items["e"]["sidebar_parent"], items["e"]["parent_id"]), ("b", None))

    def test_move_tree_pins_rename_ungroup(self):
        self.move("e", parent_id="b")
        for cid in ("a", "b", "d"):
            self.chat.edit(cid, {"pinned": True})
        self.chat.edit("d", {"group": "Target", "pinned": True})
        self.move("a", parent_id="d")
        self.assertFalse(self.chat.detail("a")["pinned"])
        self.assertIsNone(self.chat.detail("a")["pin_rank"])
        self.assertTrue(all(self.chat.detail(cid)["pinned"] for cid in ("b", "d")))
        self.assertEqual(self.chat.detail("c")["group"], "")
        self.assertIn("Legacy", self.groups())
        self.post(dict(action="rename", name="Target", new_name="Other"))
        for cid in ("a", "b", "d", "e"):
            self.assertEqual(self.chat.detail(cid)["group"], "Other")
        self.post(dict(action="ungroup", name="Other"))
        self.assertEqual(self.groups(), ["Legacy"])
        self.assertEqual(self.chat.detail("a")["sidebar_parent"], "d")
        self.assertEqual(self.chat.detail("e")["sidebar_parent"], "b")
        self.assertEqual(self.chat.detail("b")["parent_id"], "a")
        self.assertEqual(self.chat.detail("c")["sidebar_parent"], "")
        self.assertEqual(self.chat.detail("c")["parent_id"], "b")
        self.assertTrue(all(not self.chat.detail(cid)["group"] for cid in "abcde"))
        self.move("b", group="")
        self.assertEqual(self.chat.detail("b")["sidebar_parent"], "")
        self.assertFalse(self.chat.detail("b")["pinned"])

    def test_mixed_cycles_missing_and_archived(self):
        self.move("d", parent_id="b")
        with self.chat.db:
            self.chat.db.execute("UPDATE chats SET archived=1 WHERE id='e'")
        before = self.chat.list_chats()
        for cid, parent in (("a","a"), ("a","b"), ("a","d"), ("b","d"), ("a","missing"),
                            ("missing","a"), ("e","a"), ("a","e"), ("a","")):
            with self.subTest(chat=cid,parent=parent), self.assertRaises(core.Problem):
                self.move(cid, parent_id=parent)
        for cid, group in (("e","Legacy"), ("a","unknown"), ("missing","")):
            with self.assertRaises(core.Problem):
                self.move(cid, group=group)
        self.assertEqual(before, self.chat.list_chats())

    def test_names_and_existing_edit(self):
        self.post(dict(action="create", name="Český tým"))
        for name in ("český   TÝM", "C\u030ceský tým", "Legacy", "LEGACY"):
            with self.assertRaises(core.Problem):
                self.post(dict(action="create", name=name))
        for name in (None, {}, [], 1, True, "", "   ", "a\tb", "a\n", "x\0y", "x"*81, "\ud800"):
            with self.subTest(name=repr(name)), self.assertRaises(core.Problem):
                self.post(dict(action="create", name=name))
            if name != "":
                with self.assertRaises(core.Problem):
                    self.chat.edit("a", {"group": name})
        self.chat.edit("a", {"group": "  čESKÝ  tým "})
        self.assertEqual(self.chat.detail("b")["group"], "Český tým")
        self.chat.edit("b", {"group": "New"})
        self.assertEqual(self.chat.detail("b")["sidebar_parent"], "")
        self.assertIn("New", self.groups())
        self.post(dict(action="create", name="x"*80))
        with self.assertRaises(core.Problem):
            self.post(dict(action="rename", name="New", new_name="LEGACY"))
        before = self.chat.list_chats()
        with self.assertRaises(core.Problem):
            self.chat.edit("a", {"group": "Do not save", "provider": "invalid"})
        self.assertEqual(before, self.chat.list_chats())

    def test_existing_spelling_and_mixed_branch_cycles(self):
        with self.chat.db:
            self.chat.db.execute("UPDATE chats SET group_name='Původní  název' WHERE id='d'")
        with self.assertRaises(core.Problem):
            self.post(dict(action="create", name="PŮVODNÍ název"))
        self.move("e", group="Původní název")
        self.assertEqual(self.chat.detail("e")["group"], "Původní  název")
        self.post(dict(action="rename", name="Původní  název", new_name="Fixed"))
        self.assertEqual(self.chat.detail("e")["group"], "Fixed")
        self.move("b", group="")
        self.move("e", parent_id="b")
        with self.assertRaises(core.Problem):
            self.move("a", parent_id="e")

    def test_transaction_rolls_back_subtree(self):
        self.move("e", parent_id="b")
        before = self.chat.list_chats()
        with self.assertRaises(core.Problem):
            self.chat.edit("a", {"group": "Do not save", "pinned": 1})
        self.assertEqual(before, self.chat.list_chats())

    def test_request_contract_and_desktop_only(self):
        create = dict(action="create", name="Desktop")
        for cap in (None, "wrong"):
            with self.assertRaises(core.Problem) as failure:
                self.post(create, cap)
            self.assertEqual(failure.exception.status, 403)
        for body in (None, 42, [], {}, {"action":[]}, dict(create,extra=True),
                     dict(action="rename",name="Legacy"), dict(action="ungroup",name="unknown"),
                     dict(action="move",chat_id="a",group="",parent_id="d"),
                     dict(action="move",chat_id="a",parent_id=False), dict(action="move",chat_id=[],group=""),
                     dict(action="move",chat_id="a",group=None), dict(action="move",chat_id="a",group="   ")):
            with self.subTest(body=body), self.assertRaises(core.Problem):
                self.post(body)
        self.post(create)
        phone = self.chat.list_chats(phone=True)
        self.assertNotIn("sidebar_groups", phone)
        self.assertTrue(all("sidebar_parent" not in chat for chat in phone["chats"]))
        import mobile
        view = mobile.chat_route(self.chat, "/api/chats", None)
        self.assertNotIn("sidebar_groups", view)
        self.assertTrue(all("sidebar_parent" not in chat for chat in view["chats"]))
        with self.assertRaises(core.Problem):
            mobile.chat_route(self.chat, "/api/sidebar", create)

    def test_branch_history_is_independent_of_sidebar(self):
        self.release.set()
        self.chat.submit(dict(chat_id="a", text="history", request_id="first", provider="codex"))
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=3))
        branch = self.chat.branch(dict(chat_id="a", request_id="first"))
        self.assertIsNone(branch["sidebar_parent"])
        self.move(branch["id"], parent_id="d")
        moved = self.chat.detail(branch["id"])
        self.assertEqual((moved["parent_id"], moved["parent_request_id"]), ("a", "first"))
        self.assertEqual(moved["sidebar_parent"], "d")
        self.assertEqual(moved["messages"], branch["messages"])
        self.assertEqual(moved["group"], "")

    def test_running_chat_retains_every_nonplacement_field(self):
        self.chat.submit(dict(chat_id="b", text="test", request_id="stable", provider="codex"))
        self.assertTrue(self.started.wait(2))
        before = self.chat.detail("b")
        running = self.chat.executing["b"]
        self.move("b", parent_id="d")
        after = self.chat.detail("b")
        for field in set(before) - {"updated_at", "group", "sidebar_parent", "pinned", "pin_rank"}:
            self.assertEqual(before[field], after[field], field)
        self.assertIs(self.chat.executing["b"], running)
        self.assertFalse(running.cancel.is_set())
        self.assertEqual(after["status"], "running")


if __name__ == "__main__":
    unittest.main()
