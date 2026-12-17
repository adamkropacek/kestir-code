"""Loopback API checks with a synthetic database from before pinning."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import core
import mobile
import test_core


class PinTest(unittest.TestCase):
    launch = test_core.ChatTest.launch
    close = test_core.ChatTest.close
    request = test_core.ChatTest.request
    path = "/api/chats/old"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core.providers, "WORKSPACE", self.root / "workspace"))
        with closing(sqlite3.connect(self.root / "chat.sqlite3")) as db, db:
            db.execute("""CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL,
                          provider TEXT NOT NULL, updated_at INTEGER NOT NULL)""")
            db.execute("INSERT INTO chats VALUES ('old','Sample','codex',1)")
        self.fake = Mock(return_value="ok")
        self.launch()
        self.addCleanup(self.close)

    def test_existing_chat_pin_restart_and_unpin(self):
        self.assertIs(self.request("/api/chats")["chats"][0]["pinned"], False)
        self.assertIs(self.request(self.path)["pinned"], False)
        self.assertIs(self.request(self.path + "/page/40", {"pinned": True})["pinned"], True)
        self.assertTrue(self.request("/api/changes/1-1")["changed"])
        self.close()
        self.launch()
        self.assertIs(self.request("/api/chats")["chats"][0]["pinned"], True)
        self.assertIs(self.request(self.path, {"title": "Renamed"})["pinned"], True)
        self.assertIs(self.request(self.path, {"pinned": False})["pinned"], False)
        self.assertIs(self.request(self.path + "/page/40")["pinned"], False)
        self.fake.assert_not_called()

    def test_only_boolean_desktop_edits(self):
        for value in (0, 1, "true", None, [], {}):
            self.request(self.path, {"title": "Bad", "pinned": value}, status=400)
        self.assertEqual(self.request(self.path)["title"], "Sample")
        body = dict(request_id="one", chat_id="old", text="test", provider="codex", pinned=True)
        self.request("/api/messages", body, status=400)
        self.assertIs(self.request(self.path)["pinned"], False)
        self.fake.assert_not_called()

    def test_phone_can_only_read_pin(self):
        self.request(self.path, {"pinned": True})
        chat = self.server.chat
        self.assertIs(mobile.chat_route(chat, "/api/chats", None)["chats"][0]["pinned"], True)
        for path in (self.path, self.path + "/page/40"):
            self.assertIs(mobile.chat_route(chat, path, None)["pinned"], True)
            with self.assertRaises(core.Problem) as denied:
                mobile.chat_route(chat, path, {"pinned": False})
            self.assertEqual(denied.exception.status, 404)
        self.assertIs(self.request(self.path)["pinned"], True)

    def test_machine_label_only_on_desktop_workspaces(self):
        chat = self.server.chat
        chat.register_workspace(self.root)
        with patch.object(core.socket, "gethostname", return_value="Test-Mac.local") as hostname:
            self.assertEqual(mobile.chat_route(chat, "/api/workspaces", None),
                             {"workspaces": [{"id": "default", "name": "Mac"}]})
            self.assertNotIn("machine_label", self.request(self.path))
            hostname.assert_not_called()
            self.assertEqual(self.request("/api/workspaces"),
                             dict(chat.workspaces(), machine_label="Test-Mac"))
        with patch.object(core.socket, "gethostname", side_effect=OSError):
            self.assertEqual(self.request("/api/workspaces"), dict(chat.workspaces(), machine_label="Mac"))
