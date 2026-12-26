"""Local-only prompt image persistence and scoped phone access."""
import base64
import json
import sqlite3
import unittest
from unittest.mock import patch

import core
import mobile
import providers
import test_core
import test_multi_images as pics
import test_remote_sessions as phone


class SentImages(unittest.TestCase):
    launch = test_core.ChatTest.launch
    close = test_core.ChatTest.close
    fake = test_core.ChatTest.fake
    request = test_core.ChatTest.request

    def setUp(self):
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        test_core.ChatTest.setUp(self)
        self.server.capability = "desktop-fixture"
        self.headers["Cookie"] = "kestir=desktop-fixture"

    def get(self, path, status=200):
        return self.request(path, headers=self.headers, status=status)

    def send(self, **kw):
        message = dict(pics.MESSAGE, save_previews=True)
        message.update(kw)
        ack = self.request("/api/messages", message)
        cid = ack["chat_id"]
        with self.server.chat.lock:
            self.assertTrue(self.server.chat.lock.wait_for(lambda: not self.server.chat.busy(), timeout=3))
        return cid

    def test_round_trip_access_and_retry(self):
        cid = self.send()
        path = "/api/prompt-image/pics/"
        self.request(path + "0", status=403)
        self.request(path + "0", headers=dict(self.headers, Origin="https://invalid.test"), status=403)
        for suffix in ("-1", "2", "100", "0?extra", "../0", "00"):
            self.get(path + suffix, 404)
        self.request(path + "0", {}, status=404)
        self.assertEqual(self.send(), cid)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][-1], pics.DATA)
        self.close()
        self.launch(capability="desktop-fixture")
        self.headers["Cookie"] = "kestir=desktop-fixture"
        self.assertEqual(self.send(), cid)
        for i, data in enumerate(pics.DATA):
            self.assertEqual(self.get(path + str(i)), {"content": base64.b64encode(data).decode()})
        page = self.get("/api/chats/" + cid + "/page/1")
        self.assertIs(page["messages"][0]["has_previews"], True)
        self.send(chat_id=cid, request_id="later", text="Continue", images=[])
        self.assertEqual(len(self.calls), 2)
        self.assertIsNone(self.calls[-1][-1])
        for record in (self.get("/api/chats"), self.get("/api/chats/" + cid), page,
                       self.get("/api/receipt/pics"), self.calls[-1][2]):
            self.assertNotIn(pics.URIS[0].split(",")[1], json.dumps(record))

    def test_branch_order_and_delete(self):
        cid = self.send(request_id="legacy", save_previews=False)
        self.send(chat_id=cid, request_id="private", text="without memory")
        self.send(chat_id=cid)
        self.send(chat_id=cid, request_id="later", images=pics.URIS[::-1])
        branch = self.request("/api/branch", dict(chat_id=cid, request_id="pics"))
        old, private, copied = branch["messages"]
        self.assertNotIn("has_previews", old)
        self.assertIs(private["has_previews"], True)
        self.assertIs(copied["has_previews"], True)
        self.assertNotEqual(copied["request_id"], "pics")
        self.server.chat._delete_chat(cid)
        self.get("/api/prompt-image/pics/0", 404)
        path = "/api/prompt-image/" + copied["request_id"] + "/1"
        self.assertEqual(self.get(path)["content"], pics.URIS[1].split(",")[1])
        self.server.chat._delete_chat(branch["id"])
        self.get(path, 404)
        self.assertEqual(self.server.chat.db.execute("SELECT count(*) FROM prompt_images").fetchone()[0], 0)

    def test_privacy_and_atomic_failure(self):
        for value in (1, "true", None):
            self.request("/api/messages", dict(pics.MESSAGE, save_previews=value), status=400)
        for i, settings in enumerate(({}, {"save_previews": False}, {"save_previews": False, "text": "Without memory"})):
            rid = "unsaved" + str(i)
            body = dict(pics.MESSAGE, request_id=rid, **settings)
            ack = self.request("/api/messages", body)
            with self.server.chat.lock:
                self.assertTrue(self.server.chat.lock.wait_for(lambda: not self.server.chat.busy(), timeout=3))
            self.assertNotIn("has_previews", self.get("/api/chats/" + ack["chat_id"])["messages"][0])
            self.get("/api/prompt-image/" + rid + "/0", 404)
        chat = self.server.chat
        with chat.lock, chat.db:
            chat.db.execute("""CREATE TEMP TRIGGER fail_second BEFORE INSERT ON prompt_images
                             WHEN NEW.ordinal=1 BEGIN SELECT raise(ABORT,'full'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            chat.submit(dict(pics.MESSAGE, save_previews=True))
        self.assertFalse(chat.receipt("pics")["accepted"])
        self.assertEqual(chat.db.execute("SELECT count(*) FROM prompt_images").fetchone()[0], 0)
        self.assertEqual(len(self.calls), 3)
        with chat.lock, chat.db:
            chat.db.execute("DROP TRIGGER fail_second")
        self.send()
        self.assertEqual(len(self.calls), 4)


class PhoneSentImages(unittest.TestCase):
    setUp = phone.RemoteSessions.setUp
    desktop = phone.RemoteSessions.desktop
    approve = phone.RemoteSessions.approve
    request_pair = phone.RemoteSessions.request_pair
    send = phone.RemoteSessions.send
    fake = phone.RemoteSessions.fake

    def test_pairing_visibility_and_scope(self):
        self.approve()
        body = dict(pics.MESSAGE, save_previews=True)
        ack = self.send("/api/messages", body)
        self.assertEqual(self.send("/api/messages", body)["request_id"], ack["request_id"])
        rid, cid = ack["request_id"], ack["chat_id"]
        path = "/api/prompt-image/" + rid + "/1"
        self.assertTrue(rid.startswith("phone_"))
        self.send(path, status=401, headers={"X-Kestir-Phone": "invalid"})
        self.send("/api/prompt-image/pics/1", status=404)
        detail = self.send("/api/chats/" + cid)
        self.assertIs(detail["messages"][0]["has_previews"], True)
        self.assertNotIn(pics.URIS[1].split(",")[1], json.dumps(detail))
        self.assertEqual(self.send(path)["content"], pics.URIS[1].split(",")[1])
        self.chat.edit(cid, {"remote_enabled": False})
        self.send(path, status=404)
        self.chat.edit(cid, {"remote_enabled": True, "permission": "bypass"})
        self.send(path, status=404)
        self.assertNotIn("has_previews", self.send("/api/chats/" + cid)["messages"][0])
        self.chat.edit(cid, {"permission": "read-only"})
        self.assertIn("content", self.send(path))
        self.send("/api/disconnect", {})
        self.send(path, status=401)

    def test_viewer_is_inline_in_both_modes(self):
        for remote in (True, False):
            page = mobile.app_html(remote=remote)
            self.assertNotIn(b'<script src="/viewer.js">', page)
            self.assertIn(b".viewer-shell", page)
