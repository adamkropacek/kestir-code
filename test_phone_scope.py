"""Approved phone, same chat and permission, no live provider calls."""
import unittest
from unittest.mock import patch

import test_remote_sessions as base
import phone_targets


class PhoneScope(unittest.TestCase):
    setUp = base.RemoteSessions.setUp
    desktop = base.RemoteSessions.desktop
    approve = base.RemoteSessions.approve
    request_pair = base.RemoteSessions.request_pair
    send = base.RemoteSessions.send
    fake = base.RemoteSessions.fake

    def test_bound_switch(self):
        self.approve()
        self.chat.claude_models = [dict(id="sonnet", name="Sonnet", efforts=["medium"])]
        wid = self.chat.register_workspace(self.root)["id"]
        cid = self.chat.submit(dict(request_id="start", text="Wait", provider="codex",
                                    permission="bypass", workspace_id=wid))["chat_id"]
        self.assertTrue(self.ready.wait(3))
        path = "/api/chats/" + cid
        detail = self.send(path)
        body = dict(request_id="next", chat_id=cid, provider="claude", model="sonnet", effort="medium",
                    permission="bypass", phone_grant=detail["phone_grant"], text="Continue")
        for change in (dict(phone_grant="old"), dict(machine="pc"), dict(workspace_id="default"),
                       dict(permission="read-only"), dict(provider="custom"), dict(model="unknown")):
            self.send("/api/messages", dict(body, **change), 403)
        if phone_targets.DEFAULT_PERMISSION == "read-only":
            self.assertNotIn("claude", detail["phone_providers"])
            self.send("/api/messages", body, 403)
            self.chat.submit(dict(request_id="shared", text="Ready", provider="claude", model="sonnet",
                                  permission="bypass", workspace_id=wid, effort="medium"))
        self.assertIn("claude", self.send(path)["phone_providers"])
        ack = self.send("/api/messages", body)
        self.assertEqual(ack["chat_id"], cid)
        self.assertEqual(self.send("/api/receipt/next")["request_id"], ack["request_id"])
        self.assertNotEqual(self.send(path)["phone_grant"], detail["phone_grant"])
        self.send("/api/messages", dict(body, request_id="stale"), 403)
        self.assertEqual(self.send("/api/progress/start")["text"], "partial")
        self.send("/api/stop", {"request_id": "start"})
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=4))
        options = next(c[2] for c in self.calls if c[0] == "Continue")
        self.assertEqual((options["model"], options["workspace_id"], options["permission"]),
                         ("sonnet", wid, "bypass"))
        self.assertEqual([m["provider"] for m in self.send(path)["messages"]], ["codex", "claude"])

    def test_saved_host_models(self):
        self.approve()
        for target in ("pc", "server"):
            info = dict(online=True, providers=["codex", "claude"],
                        models=[dict(id=name, efforts=["medium"]) for name in ("first", "second")])
            setattr(self.chat, target + "_info", info)
            with patch.object(self.chat, target + "_status", return_value=info):
                cid = self.chat.submit(dict(request_id="start"+target, text="Intro", provider="codex",
                                            machine=target, permission="bypass", model="first", effort="medium"))["chat_id"]
                detail = self.send("/api/chats/" + cid)
                body = dict(request_id="next"+target, chat_id=cid, provider="codex", model="second",
                            text="Next", permission="bypass", phone_grant=detail["phone_grant"])
                self.send("/api/messages", dict(body, model="wrong"), 403)
                if target == "server":
                    self.assertNotIn("claude", detail["phone_providers"])
                    self.send("/api/messages", dict(body, provider="claude", model="opus"), 403)
                self.assertEqual(self.send("/api/messages", body)["chat_id"], cid)
                with self.chat.lock:
                    self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=4))
                self.assertEqual((self.calls[-1][2]["model"], self.calls[-1][2]["machine"]), ("second", target))
