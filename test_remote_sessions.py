"""Remote Sessions through real loopback HTTP; no public network or real accounts."""
import contextlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import core
import events
import extensions
import funnel
import mobile
import providers

HOST = "qa.example.ts.net"
ORIGIN = "https://" + HOST + ":10000"


@contextlib.contextmanager
def isolated():
    """Only replace the Tailscale boundary. Keep the two separate HTTP listeners."""
    child = Mock()
    child.poll.return_value = None
    state = {}

    def launch(port):
        host = HOST + ":10000"
        state["Foreground"] = {"qa": {"TCP": {"10000": {"HTTPS": True}},
            "Web": {host: {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}},
            "AllowFunnel": {host: True}}}
        return child

    child.stdin.close.side_effect = state.clear
    with patch.object(funnel.bridge, "mapping", side_effect=lambda: dict(state)), \
            patch.object(funnel.bridge, "url_qr", return_value=None), \
            patch.object(funnel, "launch", side_effect=launch), \
            patch.object(mobile, "identity", return_value=(b"owner", "https://" + HOST + ":9443")):
        yield child


def call(port, path, body=None, key=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    request = {"Host": ORIGIN[8:]}
    if body is not None:
        request.update({"Origin": ORIGIN, "X-Kestir": "1", "Content-Type": "application/json"})
    if key:
        request["X-Kestir-Phone"] = key
    request.update(headers or {})
    try:
        connection.request("POST" if body is not None else "GET", path,
                           None if body is None else json.dumps(body), request)
        response = connection.getresponse()
        data = response.read()
        if response.getheader("Content-Type").startswith("application/json"):
            data = json.loads(data)
        return response.status, data
    finally:
        connection.close()


class RemoteSessions(unittest.TestCase):
    def setUp(self):
        self.child = self.enterContext(isolated())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root / "Workspace"))
        self.calls = []
        self.ready = threading.Event()
        self.server = self.enterContext(core.make_server(state_dir=self.root / "state", port=0,
            provider=self.fake, capability="desktop-fixture"))
        self.chat = self.server.chat
        extensions.start(self.server)
        self.addCleanup(extensions.stop, self.server)
        self.key = None
        self.initial = self.desktop({"action": "start-remote"})
        self.phone = self.server.phone
        self.port = self.phone.local.http.server_port
        self.access = self.phone.local.http.access

    def fake(self, model, text, history, image, cancel, *, options):
        self.calls.append((text, history, options))
        if text == "Wait":
            events.progress(options, {"type": "item.completed", "item": {"type": "agent_message", "text": "partial"}})
            self.ready.set()
            cancel.wait(6)
        return "Done"

    def desktop(self, body=None):
        return extensions.route(self.server, "POST" if body else "GET", "/api/phone", body or {})

    def send(self, path, body=None, status=200, headers=None):
        actual, result = call(self.port, path, body, self.key, headers)
        self.assertEqual(actual, status, path)
        return result

    def request_pair(self):
        pair = self.send("/api/pair", {"code": self.desktop()["code"]})
        self.key = pair["key"]
        return pair["verify"]

    def approve(self):
        self.assertTrue(self.desktop({"action": "approve", "verify": self.request_pair()})["paired"])

    def test_isolation_and_approval(self):
        self.assertEqual(self.initial["url"], ORIGIN + "/")
        self.assertNotEqual(self.port, self.server.server_port)
        self.assertNotEqual(self.port, mobile.PORT)
        self.assertIn(b"Remote Sessions", self.send("/"))
        self.send("/extras.js", status=401)
        self.send("/controls.js", status=401)
        self.assertNotIn(self.initial["code"].encode(), self.send("/"))
        self.send("/api/chats", status=401, headers={"Tailscale-User-Login":"owner", "Cookie":"kestir=desktop-fixture"})
        for headers in ({"Host": "wrong"}, {"Origin": "https://wrong"}, {"X-Kestir":"0"}):
            self.send("/api/pair", {"code": self.initial["code"]}, 403, headers)
        self.send("/api/pair", {"code":"0"*300}, 413)
        verify = self.request_pair()
        self.assertFalse(self.desktop()["paired"])
        self.assertTrue(self.desktop()["verify"] == verify)
        self.assertFalse(self.send("/api/pair-status")["paired"])
        self.send("/api/pair-status", status=401, headers={"X-Kestir-Phone":"wrong"})
        self.send("/app", status=403)
        self.send("/api/chats", status=403)
        self.send("/api/phone", {"action":"approve","verify":verify}, 403)
        with self.assertRaises(core.Problem):
            self.desktop({"action":"approve","verify":"invalid"})
        self.desktop({"action":"approve","verify":verify})
        self.assertTrue(self.send("/api/pair-status")["paired"])
        self.assertNotIn("verify", self.desktop())
        self.assertNotIn(self.key.encode(), self.send("/app"))
        self.send("/api/pair", {"code": self.initial["code"]}, 403)
        for path in ("phone", "loops", "workspace", "preferences", "activity", "import"):
            self.send("/api/"+path, {"action":"grant"}, 404)
        self.desktop({"action":"renew"})
        self.send("/api/chats", status=401)
        self.assertFalse(self.desktop()["paired"])

    def test_usage_requires_approval_and_only_returns_numeric_windows(self):
        now = core.now()
        self.server.usage_provider = Mock(return_value={
            "codex": {"observedAtMs": now, "plan": "private", "email": "hidden",
                      "session": {"usedPct": 0, "resetAtMs": now + 8000, "tokens": 900},
                      "weekly": {"usedPct": 45.5, "resetAtMs": "hidden", "observedAtMs": now - 1},
                      "history": [{"usedPct": 80}]},
            "claude": {"observedAtMs": now, "source": "hidden", "session": {"usedPct": 100}},
            "other": {"observedAtMs": now, "session": {"usedPct": 25}}})
        self.send("/api/usage", status=401)
        verify = self.request_pair()
        self.send("/api/usage", status=403)
        self.desktop({"action": "approve", "verify": verify})
        self.send("/api/usage", {}, status=404)
        self.send("/api/usage", status=403, headers={"Origin": "https://wrong"})
        self.server.usage_provider.assert_not_called()
        expected = {"codex": {"observedAtMs": now, "session": {"usedPct": 0, "resetAtMs": now + 8000},
                              "weekly": {"usedPct": 45.5, "observedAtMs": now - 1}},
                    "claude": {"observedAtMs": now, "session": {"usedPct": 100}}}
        self.assertEqual(expected, self.send("/api/usage"))
        self.assertEqual(expected, self.send("/api/usage"))
        self.server.usage_provider.assert_called_once_with()
        self.desktop({"action": "renew"})
        self.send("/api/usage", status=401)
        self.approve()
        self.server.usage_provider.return_value = None
        self.assertEqual({}, self.send("/api/usage"))

    def test_invalid_usage_values_are_dropped(self):
        self.approve()
        self.server.usage_provider = lambda: {
            "codex": {"observedAtMs": True, "session": {"usedPct": "12", "resetAtMs": False},
                      "weekly": {"usedPct": float("nan"), "resetAtMs": 8640000000000001}},
            "claude": {"observedAtMs": "hidden", "session": {"usedPct": True, "resetAtMs": -1},
                       "weekly": {"usedPct": 101, "observedAtMs": float("inf")}}}
        self.assertEqual({}, self.send("/api/usage"))

    def test_usage_meter_failure_keeps_local_claude_windows(self):
        self.approve()
        self.server.usage_provider = Mock(side_effect=RuntimeError("private diagnostic"))
        now = core.now()
        self.chat.record_limits({"unifiedWindows": {
            "five_hour": {"resetsAt": now + 3600000, "utilization": .25},
            "seven_day": {"resetsAt": now + 86400000}}})
        observed = self.chat.account_usage({})["claude"]["observedAtMs"]
        self.assertEqual({"claude": {"observedAtMs": observed,
            "session": {"usedPct": 25, "resetAtMs": now + 3600000, "observedAtMs": observed},
            "weekly": {"resetAtMs": now + 86400000, "observedAtMs": observed}}}, self.send("/api/usage"))
        self.server.usage_provider = lambda: {"codex": {"session": {"usedPct": 15}, "observedAtMs": now}}
        self.access.usage_until = 0
        self.assertEqual({"usedPct": 15}, self.send("/api/usage")["codex"]["session"])

    def test_slow_usage_allows_revocation_and_discards_result(self):
        self.approve()
        started, release = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(3)
            return {"codex": {"observedAtMs": core.now(), "session": {"usedPct": 50}}}

        self.server.usage_provider = slow
        result = []
        request = threading.Thread(target=lambda: result.append(call(self.port, "/api/usage", key=self.key)))
        request.start()
        try:
            self.assertTrue(started.wait(2))
            self.assertEqual({}, self.send("/api/usage"))
            self.assertTrue(self.access.lock.acquire(timeout=1))
            try:
                self.access.renew()
            finally:
                self.access.lock.release()
        finally:
            release.set()
            request.join(4)
        self.assertEqual([401], [status for status, _ in result])
        self.assertNotIn("codex", result[0][1])

    def test_scope_and_same_thread(self):
        self.approve()
        wid = self.chat.register_workspace(self.root)["id"]
        cid = self.chat.submit(dict(request_id="mac", text="Wait", provider="codex",
            permission="bypass", workspace_id=wid))["chat_id"]
        self.assertTrue(self.ready.wait(3))
        path = "/api/chats/" + cid
        body = dict(request_id="phone", chat_id=cid, provider="codex", text="Continue")
        detail = self.send(path)
        self.assertFalse(detail["phone_locked"])
        self.assertNotIn(wid, json.dumps(detail))
        self.assertEqual(detail["permission"], "bypass")
        self.assertEqual(self.send("/api/progress/mac")["text"], "partial")
        self.send("/api/messages", body, 403)
        body.update(permission="bypass", phone_grant=detail["phone_grant"])
        for bad in (dict(machine="server"), dict(workspace_id=wid), dict(provider="claude"),
                    dict(permission="workspace-write"), dict(phone_grant="stale"), dict(chat_id=None)):
            self.send("/api/messages", dict(body, **bad), 403)
        ack = self.send("/api/messages", body)
        self.assertEqual(ack["chat_id"], cid)
        self.assertEqual(self.send("/api/messages", body)["request_id"], ack["request_id"])
        self.assertEqual(self.send("/api/receipt/phone")["request_id"], ack["request_id"])
        self.assertEqual(self.send("/api/stop", {"request_id":"mac"})["status"], "stopped")
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=4))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][2]["permission"], "bypass")
        self.assertEqual(self.calls[-1][2]["workspace_id"], wid)
        self.assertEqual(len(self.chat.detail(cid)["messages"]), 2)
        self.chat.edit(cid, {"remote_enabled": False})
        self.send(path, status=404)
        self.send("/api/messages", dict(body, request_id="later"), 404)
        self.assertEqual(self.send("/api/receipt/phone"), {"accepted": False})
        self.chat.edit(cid, {"remote_enabled": True})
        self.send("/api/messages", dict(body, request_id="oldgrant"), 403)
        fresh = self.send(path)["phone_grant"]
        self.chat.edit(cid, {"permission":"workspace-write"})
        self.chat.edit(cid, {"permission":"bypass"})
        self.assertNotEqual(self.send(path)["phone_grant"], fresh)
        self.send("/api/messages", dict(body, request_id="oldscope", phone_grant=fresh), 403)

    def test_hidden_read_only_blocks_history_control_and_private_phone(self):
        self.approve()
        cid = self.chat.submit(dict(request_id="mac", text="Wait", provider="codex"))["chat_id"]
        self.assertTrue(self.ready.wait(3))
        path = "/api/chats/" + cid
        self.assertEqual(self.send("/api/progress/mac")["text"], "partial")
        self.chat.edit(cid, {"remote_enabled": False})
        for url in (path, path+"/page/40"):
            self.send(url, status=404)
            with self.assertRaises(core.Problem):
                mobile.chat_route(self.chat, url, None)
        self.assertEqual(self.send("/api/chats")["chats"], [])
        self.assertFalse(self.send("/api/changes/0-0")["changed"])
        self.assertEqual(self.send("/api/progress/mac"), {})
        self.send("/api/stop", {"request_id":"mac"}, 403)
        self.send("/api/messages", dict(chat_id=cid, request_id="deny", text="No", provider="codex"), 404)
        self.send(path, {"remote_enabled":True}, 404)
        self.assertFalse(self.chat.detail(cid)["remote_enabled"])
        self.chat.edit(cid, {"remote_enabled": True})
        self.assertTrue(self.send("/api/changes/0-0")["changed"])
        self.assertEqual(self.send("/api/stop", {"request_id":"mac"})["status"], "stopped")

    def test_chat_switch_and_renew(self):
        self.approve()
        cid = self.chat.submit(dict(request_id="mac", text="One", provider="codex",
            permission="workspace-write"))["chat_id"]
        other = self.chat.submit(dict(request_id="mac2", text="Two", provider="codex",
            permission="workspace-write", remote_enabled=False))["chat_id"]
        token = self.send("/api/chats/"+cid)["phone_grant"]
        self.assertEqual([c["id"] for c in self.send("/api/chats")["chats"]], [cid])
        self.desktop({"action":"renew"})
        self.approve()
        self.assertNotEqual(self.send("/api/chats/"+cid)["phone_grant"], token)
        self.send("/api/chats/"+other, status=404)
        self.send("/api/messages", dict(chat_id=cid, text="No", request_id="renew", provider="codex",
            permission="workspace-write", phone_grant=token), 403)
        for machine in ("pc","server"):
            self.chat.edit(cid, {"machine":machine})
            detail = self.send("/api/chats/"+cid)
            self.assertFalse(detail["phone_locked"])
            self.assertIn("phone_grant", detail)
            self.assertNotIn(machine+"_workspace", detail)
        self.send("/api/messages", dict(text="New",request_id="new",provider="codex",permission="bypass"),403)
        ack = self.send("/api/messages", dict(text="New",request_id="new",provider="codex"))
        self.assertEqual(self.chat.detail(ack["chat_id"])["permission"], "read-only")

    def test_hidden_draft_and_children(self):
        self.approve()
        draft = dict(text="Secret", provider="codex", remote_enabled=False)
        self.chat.save_draft(draft)
        self.assertIs(self.chat.drafts()["drafts"][0]["remote_enabled"], False)
        cid = self.chat.submit(dict(draft, request_id="hidden"))["chat_id"]
        self.chat.submit(dict(chat_id=cid, text="Parallel", provider="codex", delivery="parallel", request_id="sub"))
        child = self.chat.branch({"chat_id":cid})["id"]
        self.assertEqual(self.send("/api/chats")["chats"], [])
        self.assertEqual(len(self.chat.list_chats()["chats"]), 3)
        self.chat.edit(child, {"remote_enabled":True})
        self.assertNotIn("parent_id", self.send("/api/chats/"+child))
        self.assertNotIn("parent_id", self.send("/api/chats")["chats"][0])
        for value in (1, "false", None):
            with self.assertRaises(core.Problem):
                self.chat.edit(cid, {"remote_enabled":value})
        with self.assertRaises(core.Problem):
            self.chat.submit(dict(draft, request_id="bad", chat_id=cid, remote_enabled=True))

    def test_sidebar_placement_respects_phone_visibility(self):
        self.approve()
        with self.chat.lock, self.chat.db as db:
            db.executemany("""INSERT INTO chats(id,title,provider,updated_at,group_name,parent_id,parent_request_id)
                            VALUES (?,?,'codex',1,'Shared',?,?)""",
                           [("original", "Original", None, None), ("destination", "Destination", None, None),
                            ("child", "Child", "original", "branch-point")])
        self.chat.sidebar(dict(action="create", name="Desktop only"))

        def check(placement, *, hidden=()):
            for path in (None, "/api/chats", "/api/chats/child", "/api/chats/child/page/40"):
                with self.subTest(path=path, placement=placement, hidden=hidden):
                    data = self.send(path) if path else self.chat.list_chats(phone=True)
                    self.assertNotIn("sidebar_groups", data)
                    for value in ("Desktop only", *hidden):
                        self.assertNotIn(value, json.dumps(data))
                    row = next(c for c in data["chats"] if c["id"] == "child") if "chats" in data else data
                    if placement is None:
                        self.assertNotIn("sidebar_parent", row)
                    else:
                        self.assertEqual(row["sidebar_parent"], placement)
                    if "original" in hidden:
                        self.assertNotIn("parent_id", row)
                        self.assertNotIn("parent_request_id", row)
                    else:
                        self.assertEqual(row["parent_id"], "original")
                        self.assertEqual(row["parent_request_id"], "branch-point")

        check(None)
        self.chat.sidebar(dict(action="move", chat_id="child", parent_id="destination"))
        check("destination")
        self.chat.edit("destination", {"remote_enabled": False})
        check("", hidden=("destination",))
        self.assertEqual(self.chat.detail("child")["sidebar_parent"], "destination")
        self.chat.edit("destination", {"remote_enabled": True})
        self.chat.edit("original", {"remote_enabled": False})
        check("destination", hidden=("original", "branch-point"))
        self.chat.edit("original", {"remote_enabled": True})
        self.chat.sidebar(dict(action="move", chat_id="child", group="Shared"))
        check("")

    def test_expired_request_never_approved(self):
        verify = self.request_pair()
        self.access.until = 0
        with self.assertRaises(core.Problem):
            self.desktop({"action":"approve","verify":verify})
        self.assertFalse(self.desktop()["enabled"])

    def test_expiry_and_stop(self):
        self.approve()
        self.access.expires_at = 0
        self.assertTrue(self.phone.stop.wait(2))
        self.phone.close()
        self.child.stdin.close.assert_called_once()
        self.assertFalse(self.phone.local.thread.is_alive())
        self.assertFalse(self.desktop()["enabled"])

    def test_disconnect(self):
        self.approve()
        self.send("/api/disconnect", {})
        self.assertTrue(self.phone.stop.wait(2))
        self.assertFalse(self.desktop()["enabled"])

    def test_unexpected_disconnect(self):
        self.approve()
        self.child.poll.return_value = 1
        self.assertTrue(self.phone.stop.wait(2))
        self.assertFalse(self.desktop()["enabled"])

    def test_no_takeover(self):
        with self.assertRaises(core.Problem):
            self.desktop({"action":"start-remote"})
        self.desktop({"enabled":False})
        for conflict in ({"TCP":{"10000":{}}}, {"Web":{"other:10000":{}}},
                         {"Foreground":{"test":{"AllowFunnel":{HOST+":10000":True}}}}):
            with patch.object(funnel.bridge, "mapping", return_value=conflict), patch.object(funnel, "launch") as launch:
                with self.assertRaises(core.Problem):
                    self.desktop({"action":"start-remote"})
                launch.assert_not_called()
        self.assertFalse(self.desktop()["enabled"])

    def test_attempt_limit(self):
        for i in range(5):
            self.send("/api/pair", {"code":"wrong"}, 429 if i == 4 else 403)
        self.assertTrue(self.phone.stop.wait(2))
        self.assertFalse(self.desktop()["enabled"])

    def remember(self):
        pair = self.send("/api/pair", {"code":self.initial["code"], "remember":True})
        self.key = pair["key"]
        self.assertFalse(self.server.phone_saved.exists())
        self.send("/app", status=403)
        status = self.desktop({"action":"approve", "verify":pair["verify"]})
        self.assertTrue(status["remember"])
        self.assertIsNone(status["expires_at"])
        self.assertNotIn(self.key, self.server.phone_saved.read_text())
        self.assertEqual(self.server.phone_saved.stat().st_mode & 0o777, 0o600)

    def test_remember_restart_and_revoke(self):
        self.remember()
        with patch.object(core,"now",return_value=core.now()+365*86400000):
            self.send("/api/chats")
        extensions.stop(self.server)
        self.assertTrue(self.server.phone_saved.exists())
        resumed = threading.Event()
        launch = funnel.launch
        def start(port):
            child = launch(port)
            resumed.set()
            return child
        with patch.object(funnel,"launch",side_effect=start):
            extensions.start(self.server)
            self.assertTrue(resumed.wait(3))
            self.assertTrue(self.desktop()["paired"])
        self.assertNotIn("code", self.desktop())
        self.port = self.server.phone.local.http.server_port
        self.send("/app")
        self.send("/api/chats",status=401,headers={"X-Kestir-Phone":"wrong"})
        self.desktop({"enabled":False})
        self.assertFalse(self.server.phone_saved.exists())

    def test_disconnect_and_new_code_forget(self):
        self.remember()
        self.initial = self.desktop({"action":"renew"})
        self.assertFalse(self.server.phone_saved.exists())
        self.send("/app",status=401)
        self.remember()
        self.send("/api/disconnect",{})
        self.assertFalse(self.server.phone_saved.exists())

    def test_no_resume_on_other_account(self):
        self.remember()
        extensions.stop(self.server)
        with patch.object(mobile, "identity",return_value=(b"other","https://"+HOST+":9443")), patch.object(funnel,"launch") as start:
            with self.assertRaises(ValueError):
                funnel.RemotePhone(self.server, resume=True)
            start.assert_not_called()
        self.desktop({"enabled":False})
        self.assertFalse(self.server.phone_saved.exists())

    def test_pc_server_control_and_folder_binding(self):
        self.approve()
        info = dict(online=True, providers=["codex"], models=[dict(id="qa-model",efforts=["medium"])])
        for target,folder in (("pc",r"C:\Projects\Release"),("server","/home/qa/project")):
            field = core.REMOTE_FOLDERS[target]
            setattr(self.chat,target+"_info",info)
            cid = self.chat.submit(dict(request_id="first"+target, text="Intro", provider="codex",
                    machine=target,permission="bypass",model="qa-model",effort="medium",**{field:folder}))["chat_id"]
            with self.chat.lock:
                self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(),timeout=3))
            detail = self.send("/api/chats/"+cid)
            self.assertNotIn(field,detail)
            body = dict(request_id="next"+target, chat_id=cid, text="Wait", provider="codex",
                        permission="bypass",phone_grant=detail["phone_grant"])
            with patch.object(self.chat,target+"_status",return_value=info):
                self.send("/api/messages",dict(body,machine="mac"),403)
                self.send("/api/messages",dict(body,model="different"),403)
                self.send("/api/messages",dict(body,**{field:"default"}),403)
                self.ready.clear()
                ack=self.send("/api/messages",body)
                self.assertTrue(self.ready.wait(3))
                self.assertEqual(self.calls[-1][2]["workspace"],folder)
                self.assertEqual(self.calls[-1][2]["machine"],target)
                self.send("/api/stop",{"request_id":ack["request_id"]})
                with self.chat.lock:
                    self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(),timeout=3))
                self.chat.edit(cid,{field:"default"})
                self.chat.edit(cid,{field:folder})
                self.send("/api/messages",dict(body,request_id="stale"+target),403)
                self.chat.edit(cid,{"remote_enabled":False})
                self.send("/api/chats/"+cid,status=404)

    def test_compressed_app(self):
        import gzip
        self.approve()
        raw = self.send("/app")
        self.assertNotIn(b"Start Remote Sessions",raw)
        compressed = self.send("/app",headers={"Accept-Encoding":"gzip, br"})
        self.assertEqual(gzip.decompress(compressed),raw)
        self.assertLess(len(compressed),len(raw)//2)
        self.assertEqual(raw,self.send("/app",headers={"Accept-Encoding":"gzip;q=0"}))
        self.assertEqual(mobile.MANIFEST["orientation"],"portrait")
