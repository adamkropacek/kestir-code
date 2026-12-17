"""Turn timestamps with a controlled clock, temporary SQLite storage and an in-process fake."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import mobile


T = 1_800_000_000_000


class TimingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core.providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(core.providers, "WORKSPACE", self.root))
        self.clock = self.enterContext(patch.object(core, "now", return_value=T))
        self.running = threading.Event()
        self.release = threading.Event()
        self.calls = []

    def fake(self, name, text, history, image, cancel):
        self.calls.append(text)
        if text == "hold":
            self.running.set()
            self.release.wait(3)
        if text == "fail":
            raise core.providers.ProviderError("failed")
        return "ok"

    def open_chat(self):
        chat = self.enterContext(closing(core.Chat(self.root, self.fake)))
        self.addCleanup(self.release.set)
        return chat

    def submit(self, chat, rid, cid=None):
        return chat.submit(dict(provider="codex", text=rid, request_id=rid, chat_id=cid))["chat_id"]

    def wait_done(self, chat):
        with chat.lock:
            self.assertTrue(chat.lock.wait_for(lambda: not chat.pending and not chat.executing, 2))

    def start(self, chat):
        with chat.lock:  # Keep the worker away while observing the queued state.
            cid = self.submit(chat, "hold")
            summary = chat.list_chats()["chats"][0]
            self.assertEqual((summary["status"], summary["active_created_at"], summary["active_started_at"]),
                             ("queued", T, None))
            self.clock.return_value = T + 5000
        self.assertTrue(self.running.wait(2))
        return cid

    def test_running_then_done_persists_across_reopen_and_branch(self):
        with closing(core.Chat(self.root, self.fake)) as chat:
            cid = self.start(chat)
            path = "/api/chats/" + cid + "/page/1"
            for record in (chat.list_chats()["chats"][0], chat.detail(cid),
                           mobile.chat_route(chat, "/api/chats", None)["chats"][0],
                           mobile.chat_route(chat, path, None)):
                self.assertEqual((record["status"], record["active_created_at"], record["active_started_at"]),
                                 ("running", T, T + 5000))
            turn = mobile.chat_route(chat, path, None)["messages"][0]
            self.assertEqual((turn["created_at"], turn["started_at"], turn["finished_at"]), (T, T + 5000, None))
            self.clock.return_value = T + 6321
            self.release.set()
            self.wait_done(chat)
        self.clock.return_value = T + 90000
        chat = self.open_chat()
        self.assertEqual(self.submit(chat, "hold"), cid)
        for detail in (chat.detail(cid), chat.branch({"chat_id": cid}), mobile.chat_route(chat, path, None)):
            self.assertIsNone(detail["active_created_at"])
            self.assertIsNone(detail["active_started_at"])
            turn = detail["messages"][0]
            self.assertEqual((turn["status"], turn["started_at"], turn["finished_at"]),
                             ("done", T + 5000, T + 6321))
        self.assertEqual(self.calls, ["hold"])

    def test_stop_and_queued_cancel_do_not_overwrite_run_times(self):
        chat = self.open_chat()
        cid = self.start(chat)
        self.clock.return_value = T + 6000
        self.submit(chat, "later", cid)
        self.assertEqual(chat.stop(dict(request_id="hold", only_if_queued=True))["status"], "running")
        self.assertEqual(chat.stop(dict(request_id="later", only_if_queued=True))["status"], "stopped")
        self.assertEqual(chat.detail(cid)["active_started_at"], T + 5000)
        self.clock.return_value = T + 7000
        chat.stop(dict(request_id="hold"))
        self.clock.return_value = T + 8000
        chat.stop(dict(request_id="hold"))
        self.release.set()
        self.wait_done(chat)
        stopped, cancelled = chat.detail(cid)["messages"]
        self.assertEqual((stopped["status"], stopped["started_at"], stopped["finished_at"]),
                         ("stopped", T + 5000, T + 7000))
        self.assertEqual((cancelled["status"], cancelled["started_at"], cancelled["finished_at"]),
                         ("stopped", None, None))
        self.assertEqual(self.calls, ["hold"])

    def test_next_turn_gets_its_own_start_and_error_cutoff(self):
        chat = self.open_chat()
        cid = self.start(chat)
        self.clock.return_value = T + 6000
        self.submit(chat, "fail", cid)
        self.clock.return_value = T + 9000
        self.release.set()
        self.wait_done(chat)
        first, failed = chat.detail(cid)["messages"]
        self.assertEqual(first["finished_at"], T + 9000)
        self.assertEqual((failed["status"], failed["created_at"], failed["started_at"], failed["finished_at"]),
                         ("error", T + 6000, T + 9000, T + 9000))

    def test_old_schema_and_crash_recovery_never_invent_times(self):
        with closing(sqlite3.connect(self.root / "chat.sqlite3")) as db, db:
            db.executescript("""
                CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT,provider TEXT,updated_at INTEGER);
                CREATE TABLE turns(seq INTEGER PRIMARY KEY,request_id TEXT UNIQUE,chat_id TEXT,digest BLOB,
                    text TEXT,has_image INTEGER,created_at INTEGER,status TEXT,reply TEXT,error TEXT);
                INSERT INTO chats VALUES ('old','Title','codex',100);
                INSERT INTO turns VALUES (1,'past','old',x'00','past',0,10,'done','ok',NULL);
                INSERT INTO turns VALUES (2,'pending','old',x'01','pending',0,20,'queued',NULL,NULL);
            """)
        with closing(core.Chat(self.root, self.fake)) as chat:
            old, queued = chat.detail("old")["messages"]
            self.assertEqual((old["status"], old["reply"], old["started_at"], old["finished_at"]),
                             ("done", "ok", None, None))
            self.assertEqual((queued["status"], queued["started_at"], queued["finished_at"]),
                             ("interrupted", None, None))
            self.submit(chat, "new", "old")
            self.wait_done(chat)
        # A crash leaves a committed running row. Opening the app is not its finish time.
        with closing(sqlite3.connect(self.root / "chat.sqlite3")) as db, db:
            db.execute("UPDATE turns SET status='running',reply=NULL,finished_at=NULL WHERE request_id='new'")
        self.clock.return_value += 86400000
        chat = self.open_chat()
        turn = chat.detail("old", 1)["messages"][0]
        self.assertEqual((turn["status"], turn["started_at"], turn["finished_at"]), ("interrupted", T, None))
        self.assertEqual(self.calls, ["new"])

    def test_controlled_interrupt_ends_only_started_runs(self):
        chat = self.open_chat()
        cid = self.start(chat)
        self.submit(chat, "later", cid)
        self.clock.return_value = T + 7000
        chat.interrupt()
        self.release.set()
        self.wait_done(chat)
        self.assertEqual([(t["status"], t["started_at"], t["finished_at"]) for t in chat.detail(cid)["messages"]],
                         [("interrupted", T + 5000, T + 7000), ("queued", None, None)])

    def test_tools_are_aligned_and_desktop_only(self):
        chat = self.open_chat()
        cid = self.submit(chat, "one")
        self.submit(chat, "two", cid)
        self.wait_done(chat)
        labels = {"one": ["Command", "Tool"], "two": ["Search"]}
        timings = {"one": [None, {"started_at": T}], "two": [None]}
        facts = {"one": [{"title":"Git", "target":"status"}, {"title":"Tool"}], "two":[{"title":"Search"}]}
        snapshot = (labels, timings, {"one": ["git status", ""]}, facts)
        with patch.object(core.events, "activity_snapshot", return_value=snapshot):
            detail = chat.detail(cid)
        first, second = detail["messages"]
        self.assertEqual(first["tool_details"], ["git status", ""])
        self.assertEqual(first["tools"], labels["one"])
        self.assertEqual(first["tool_facts"], facts["one"])
        self.assertEqual(first["tool_timings"], timings["one"])
        self.assertNotIn("tool_timings", second)
        phone = mobile.mobile_chat(dict(detail, permission="bypass", private="hidden"))
        self.assertTrue(phone["phone_locked"])
        self.assertNotIn("private", phone)
        self.assertNotIn("tools", phone["messages"][0])
        self.assertNotIn("tool_details", phone["messages"][0])
        self.assertNotIn("tool_facts", phone["messages"][0])
        self.assertNotIn("tool_timings", phone["messages"][0])


if __name__ == "__main__":
    unittest.main()
