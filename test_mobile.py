"""Loopback-only phone integration. No accounts, Tailscale commands or external network."""
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import events
import mobile
import providers

USER = "owner@example.test"
ORIGIN = "https://machine.private-qa.ts.net:9443"
OWNER = hashlib.sha256(USER.encode()).digest()


class PhoneTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(providers, "WORKSPACE", self.root / "workspace"))
        self.enterContext(patch.object(mobile, "PORT", 0))
        self.calls = []
        self.ready = threading.Event()
        self.core = self.enterContext(core.make_server(
            state_dir=self.root / "state", provider=self.fake, port=0,
            usage_provider=lambda: {"private": True}, capability="fake-desktop-only",
            extension_route=lambda *_: {"should_never_be_called": True}))
        with patch.object(mobile, "identity", return_value=(OWNER, ORIGIN)):
            self.controller = mobile.enable(self.core)
        self.addCleanup(self.controller.close)
        self.key = None
        self.code = self.controller.status()["code"]

    def fake(self, name, text, history, image, cancel, *, options):
        self.calls.append(options)
        if text == "wait":
            events.progress(options, {"type": "item.completed", "item": {"type": "agent_message", "text": "partial"}})
            events.progress(options, {"type": "turn.completed", "usage": {"input_tokens": 54321}})
            self.ready.set()
            cancel.wait(6)
        return "sample reply"

    def send(self, path, body=None, *, status=200, headers=None, raw=False):
        client = http.client.HTTPConnection("127.0.0.1", self.controller.http.server_port, timeout=4)
        request = {"Host": ORIGIN[8:], "Tailscale-User-Login": USER}
        if self.key:
            request["X-Kestir-Phone"] = self.key
        if body is not None:
            request.update({"Origin": ORIGIN, "X-Kestir": "1", "Content-Type": "application/json"})
        request.update(headers or {})
        try:
            client.request("GET" if body is None else "POST", path,
                           None if body is None else json.dumps(body), request)
            response = client.getresponse()
            data = response.read()
            self.assertEqual(status, response.status, path)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertIsNone(response.getheader("Set-Cookie"))
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            return data if raw else json.loads(data)
        finally:
            client.close()

    def pair(self):
        self.key = self.send("/api/pair", {"code":self.code})["key"]

    def test_open_only_installed_tailscale(self):
        with patch.object(mobile.subprocess, "run") as run:
            mobile.open_tailscale()
            self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "/Applications/Tailscale.app"])
            self.assertNotIn("shell", run.call_args.kwargs)

    def test_local_setup_status(self):
        with patch.object(mobile.subprocess, "check_output") as command:
            for backend, expected in (("NeedsLogin", "login"), ("Stopped", "offline"),
                                      ("NeedsMachineAuth", "approval"), ("Starting", "offline")):
                command.return_value = json.dumps({"BackendState": backend})
                with self.assertRaises(mobile.TailscaleIssue) as issue:
                    mobile.identity()
                self.assertEqual(issue.exception.state, expected)
                self.assertEqual(command.call_args.args[0], [mobile.TS, "status", "--json"])
            command.side_effect = FileNotFoundError()
            with self.assertRaises(mobile.TailscaleIssue) as issue:
                mobile.identity()
            self.assertEqual(issue.exception.state, "missing")

    def test_identity_local_only(self):
        state = {"Self": {"UserID": 3, "DNSName":"machine.private-qa.ts.net."},
                 "User":{"3":{"LoginName":USER}}, "BackendState":"Running"}
        with patch.object(mobile.subprocess, "check_output") as command:
            command.return_value = json.dumps(state)
            self.assertEqual(mobile.identity(), (OWNER, ORIGIN))
            self.assertEqual(command.call_args.args[0][1:], ["status", "--json"])
            state["BackendState"] = "Stopped"
            command.return_value = json.dumps(state)
            with self.assertRaises(RuntimeError):
                mobile.identity()
            state["BackendState"] = "Running"
            state["Self"]["DNSName"] = "invalid.test"
            command.return_value = json.dumps(state)
            with self.assertRaises(RuntimeError):
                mobile.identity()

    def test_handshake(self):
        self.assertEqual(self.controller.http.server_address[0], "127.0.0.1")
        initial = self.controller.status()
        self.assertEqual(initial["url"], ORIGIN + "/")
        self.assertTrue(initial["enabled"])
        self.assertFalse(initial["paired"])
        self.assertGreater(initial["expires_at"],core.now())
        self.assertTrue(self.code.isdigit() and len(self.code)==8)
        login = self.send("/",raw=True)
        self.assertIn(b"one-time-code",login)
        self.assertNotIn(self.code.encode(),login)
        self.send("/app",status=401)
        self.send("/?arg=bad",status=403)
        self.send("/api/chats",status=401,headers={"Cookie": "kestir=fake-desktop-only"})
        for names in ({"Host":"other.invalid"}, {"Origin":"https://other.invalid"}, {"Tailscale-User-Login":"other"},
                      {"X-Kestir":"0"}, {"Tailscale-User-Login":""}):
            self.send("/api/pair", {"code":self.code},status=403,headers=names)
        self.send("/api/pair", {"code":self.code},status=415,headers={"Content-Type":"text/plain"})
        self.send("/api/pair", {"code":"1"*300},status=413)
        self.send("/api/pair", [],status=400)
        self.pair()
        self.assertNotIn("code", self.controller.status())
        self.assertTrue(self.controller.status()["paired"])
        self.send("/api/pair", {"code":self.code},status=403)
        self.send("/api/chats",status=403, headers={"Tailscale-User-Login":"other"})
        self.send("/api/chats",status=403, headers={"Origin":"http://127.0.0.1"})
        self.send("/api/chats",status=401, headers={"X-Kestir-Phone":"wrong"})
        ui = self.send("/app",raw=True)
        self.assertIn(b"X-Kestir-Phone", ui)
        self.assertNotIn(self.key.encode(),ui)
        self.assertNotIn(b"fake-desktop-only",ui)
        for script in ("/controls.js", "/markdown.js", "/extras.js"):
            self.assertTrue(self.send(script,raw=True))
            self.assertIn(script.encode(),ui)
        self.send("/core.py",status=404)
        self.controller.http.access.until = 0
        self.send("/api/chats",status=401)
        self.assertFalse(self.controller.status()["paired"])

    def test_attempt_limit(self):
        for i in range(mobile.MAX_ATTEMPTS):
            self.send("/api/pair", {"code":"invalid"}, status=429 if i+1==mobile.MAX_ATTEMPTS else 403)
        self.send("/api/pair", {"code":self.code},status=429)
        self.assertNotIn("code",self.controller.status())

    def test_installed_app_and_repair(self):
        manifest = self.send("/manifest.webmanifest")
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/", "standalone"))
        self.assertEqual(manifest["name"], "KESTIR CODE")
        self.assertEqual(manifest["short_name"], "KESTIR CODE")
        self.assertNotIn(self.code, json.dumps(manifest))
        self.send("/api/phone-options", status=401)
        self.pair()
        self.assertGreater(self.controller.status()["expires_at"], core.now())
        self.send("/api/phone", {"action":"renew"}, status=404)
        self.controller.http.access.renew()
        self.send("/api/chats", status=401)
        self.assertFalse(self.controller.status()["paired"])
        self.code = self.controller.status()["code"]
        self.pair()
        self.send("/api/disconnect", {})
        self.send("/api/chats", status=401)
        self.assertNotIn("code", self.controller.status())
        self.assertFalse(self.controller.status()["paired"])

    def test_mac_catalog_and_machine_labels(self):
        self.pair()
        model = dict(id="codex-qa", name="QA Codex", efforts=["medium", "high"])
        self.core.chat.models = [dict(model, path="/private")]
        self.send("/api/models", status=404)
        claude = dict(id="claude-example", name="Example", efforts=["medium", "high"])
        self.core.chat.claude_models = [dict(claude, path="/private")]
        self.assertEqual(self.send("/api/phone-options"), {"models":[model], "claude":[claude]})
        body = dict(request_id="pick", text="Hello", provider="codex", model="codex-qa", effort="high")
        self.send("/api/messages", dict(body, model="other"), status=400)
        self.send("/api/messages", dict(body, effort="low"), status=400)
        self.send("/api/messages", dict(body, machine="server"), status=403)
        ack = self.send("/api/messages",body)
        detail = self.send("/api/chats/"+ack["chat_id"])
        self.assertEqual((detail["model"], detail["effort"]), ("codex-qa","high"))
        for machine in ("pc","server"):
            result = mobile.mobile_chat(dict(detail, machine=machine, server_workspace="/private"))
            self.assertEqual(result["machine"],machine)
            self.assertTrue(result["phone_locked"])
            self.assertNotIn("server_workspace",result)
            self.assertNotIn("model",result)

    def test_mobile_switch_is_explicit_and_read_only(self):
        self.pair()
        self.core.chat.models = [dict(id="gpt-example",name="GPT Test",efforts=["medium"],speeds=["standard","fast"])]
        self.core.chat.claude_models = [dict(id="claude-example",name="Claude Test",efforts=["high"])]
        first = dict(request_id="first",text="One",provider="codex",model="gpt-example",speed="fast",effort="medium")
        cid = self.send("/api/messages",first)["chat_id"]
        second = dict(request_id="second",chat_id=cid,text="Two",provider="claude",model="claude-example",
                      speed="standard",effort="high")
        self.send("/api/messages",dict(second,speed="fast"),status=400)
        self.send("/api/messages",dict(second,permission="bypass"),status=403)
        self.send("/api/messages",second)
        detail = self.send("/api/chats/"+cid)
        self.assertEqual(detail["permission"],"read-only")
        self.assertEqual([(m["provider"],m["speed"]) for m in detail["messages"]],
                         [("codex","fast"),("claude","standard")])
        self.assertFalse(any("run" in m or "options" in m for m in detail["messages"]))

    def test_expired_code_and_close(self):
        self.controller.http.access.expires_at = 0
        self.send("/api/pair", {"code":self.code}, status=403)
        self.controller.close()
        self.assertFalse(self.controller.status()["enabled"])
        self.assertFalse(self.controller.thread.is_alive())
        self.assertFalse(self.core.chat.closed)

    def test_shared_messages_drafts_progress_stop(self):
        self.pair()
        self.core.chat.save_draft({"text":"Mac draft", "provider":"codex","request_id":"m"})
        self.send("/api/drafts", {"text":"phone draft", "provider":"codex","request_id":"m"})
        self.assertEqual(self.core.chat.drafts()["drafts"][0]["text"],"Mac draft")
        body = {"text":"wait","provider":"codex","request_id":"m","workspace_id":"default","permission":"read-only"}
        ack = self.send("/api/messages",body)
        self.assertTrue(self.ready.wait(2))
        cid = ack["chat_id"]
        self.assertEqual(self.send("/api/messages",body)["chat_id"],cid)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0]["permission"],"read-only")
        self.assertEqual(self.calls[0]["workspace_id"],"default")
        self.assertEqual(self.core.chat.detail(cid)["messages"][0]["text"],"wait")
        self.assertEqual(self.send("/api/drafts")["drafts"],[])
        self.assertEqual(self.core.chat.drafts()["drafts"][0]["text"],"Mac draft")
        rid = ack["request_id"]
        self.assertNotEqual(rid,"m")
        self.assertEqual(self.send("/api/progress/"+rid),{"status":"running","text":"partial","tokens":54321})
        self.assertEqual(self.send("/api/stop",{"request_id":rid})["status"],"stopped")
        self.assertEqual(self.core.chat.detail(cid)["status"],"stopped")
        self.assertEqual(self.send("/api/progress/"+rid)["text"],"")
        self.controller.close()
        self.assertFalse(self.controller.status()["paired"])
        self.assertEqual(self.core.chat.detail(cid)["status"],"stopped")

    def test_bypass_chat_stays_view_only_on_phone(self):
        self.pair()
        ack = self.core.chat.submit(dict(request_id="mac", text="wait", provider="codex", permission="bypass"))
        self.assertTrue(self.ready.wait(2))
        cid = ack["chat_id"]
        self.assertTrue(self.send("/api/chats/"+cid)["phone_locked"])
        self.assertEqual(self.send("/api/progress/mac"), {})
        self.send("/api/messages", dict(request_id="phone", chat_id=cid, provider="codex", text="no"), status=403)
        self.core.chat.edit(cid, {"permission":"read-only"})
        self.assertEqual(self.send("/api/progress/mac"), {})
        self.core.chat.stop({"request_id":"mac"})

    def test_no_desktop_access_or_setting_changes(self):
        self.pair()
        selected = self.core.chat.register_workspace(self.root)
        ack = self.core.chat.submit({"request_id":"existing","text":"wait","provider":"codex",
                                     "workspace_id":selected["id"], "permission":"workspace-write"})
        self.assertTrue(self.ready.wait(2))
        cid = ack["chat_id"]
        self.assertEqual(self.send("/api/usage"),{})
        self.assertEqual(self.send("/api/workspaces"),{"workspaces":[{"id":"default","name":"Mac"}]})
        for path in ("/api/chats","/api/chats/"+cid,"/api/workspaces"):
            data = json.dumps(self.send(path))
            self.assertNotIn(str(self.root),data)
            self.assertNotIn(selected["id"],data)
            self.assertNotIn("workspace-write",data)
        self.assertTrue(self.send("/api/chats/"+cid)["phone_locked"])
        self.assertEqual(self.send("/api/progress/existing"),{})
        self.send("/api/stop",{"request_id":"existing"},status=403)
        for path in ("phone","mobile","workspace","activity","loops","import","preferences"):
            self.send("/api/"+path,status=404)
            self.send("/api/"+path,{},status=404)
        self.send("/api/chats/"+cid,{"permission":"read-only"},status=404)
        self.send("/api/branch",{"chat_id":cid},status=404)
        body = {"request_id":"new","provider":"codex","text":"forbidden"}
        for update in ({"permission":"workspace-write"},{"permission":"bypass"},{"workspace_id":selected["id"]},
                       {"chat_id":cid},{"chat_id":cid,"workspace_id":"default"},{"cwd":"/"},{"group":"x"}):
            self.send("/api/messages",body|update,status=403)
        self.send("/api/drafts",body|{"chat_id":cid},status=403)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.core.chat.detail(cid)["permission"],"workspace-write")
        self.assertEqual(self.core.chat.detail(cid)["workspace_id"],selected["id"])
        self.core.chat.stop({"request_id":"existing"})

    def test_phone_webkit_loopback(self):
        self.check_phone_webkit(False)

    def test_home_screen_reopen_and_disconnect(self):
        self.check_phone_webkit(True)

    def check_phone_webkit(self, remember):
        # A fresh, headless WebKit page. Every resource, including HTTPS, is
        # answered in-process via the temporary loopback handler, never DNS.
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Browser check needs Playwright")
        origin = "https://phone.localhost:9443"
        self.core.chat.models = [dict(id="codex-qa", name="QA Codex", efforts=["low","medium"]),
                                 dict(id="codex-second", name="Second", efforts=["high","ultra"])]
        self.controller.http.origin = origin
        errors = []
        paths = []
        def proxy(route):
            request = route.request
            if not request.url.startswith(origin + "/"):
                errors.append("Unexpected non-local request")
                route.abort()
                return
            path = request.url[len(origin):]
            paths.append(path)
            fields = ("content-type", "x-kestir", "x-kestir-phone", "origin")
            headers = {key: value for key, value in request.headers.items() if key in fields}
            headers.update({"Host":origin[8:], "Tailscale-User-Login": USER})
            connection = http.client.HTTPConnection("127.0.0.1", self.controller.http.server_port, timeout=3)
            try:
                connection.request(request.method, path, request.post_data_buffer, headers)
                result = connection.getresponse()
                if result.status >= 400:
                    errors.append((path, result.status, headers.get("origin"),headers.get("x-kestir")))
                route.fulfill(status=result.status, headers=dict(result.getheaders()), body=result.read())
            finally:
                connection.close()
        with sync_playwright() as pw:
            browser = pw.webkit.launch(headless=True)
            try:
                width = 320 if remember else 390
                context = browser.new_context(viewport={"width":width,"height":640},is_mobile=True,
                                              has_touch=True,service_workers="block")
                context.route("**/*",proxy)
                page = context.new_page()
                page.set_default_timeout(5000)
                page.on("pageerror", lambda _: errors.append("JavaScript error"))
                page.goto(origin+"/")
                expect(page.locator("#code")).to_be_visible()
                expect(page.locator("#message")).to_have_count(0)
                self.assertEqual(page.locator("link[rel=manifest]").get_attribute("href"),"/manifest.webmanifest")
                if remember:
                    page.locator("#remember").check()
                page.locator("#code").fill(self.code)
                page.locator("#connect").click()
                expect(page.locator("#message")).to_be_visible()
                self.assertEqual(page.locator(".brand img.mark").evaluate(
                    "async img => { await img.decode(); return img.naturalWidth }"), 128)
                expect(page.locator("#permission")).to_be_hidden()
                expect(page.locator("#branch")).to_be_hidden()
                expect(page.locator("#edit-chat")).to_be_hidden()
                self.assertEqual(page.url,origin+"/")
                self.assertEqual(context.cookies(), [])
                self.assertEqual(page.evaluate("!!localStorage.getItem('kestir.remember.v1')"), remember)
                if remember:
                    page.close()
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    page.on("pageerror", lambda _: errors.append("JavaScript error"))
                    page.goto(origin+"/")
                    expect(page.locator("#message")).to_be_visible()
                expect(page.locator("#model")).to_be_visible()
                page.locator("#model").select_option("codex-second")
                expect(page.locator("#effort option")).to_have_count(2)
                page.locator("#effort").select_option("ultra")
                self.assertTrue(page.evaluate("""() => ['model','effort','send','provider'].every(id=>{
                  const b=document.getElementById(id).getBoundingClientRect();
                  return b.left>=0 && b.right<=innerWidth+1 && b.width>24 && b.height>20;
                })"""))
                page.locator("#message").fill("Message from QA")
                page.locator("#send").click()
                page.wait_for_function("() => document.querySelector('.reply') || !document.querySelector('#notice').hidden")
                self.assertEqual(errors,[])
                expect(page.locator(".reply")).to_have_text("sample reply")
                self.assertEqual((self.calls[0]["model"],self.calls[0]["effort"]),("codex-second","ultra"))
                self.assertEqual(self.calls[0]["permission"],"read-only")
                self.assertEqual(self.core.chat.list_chats()["chats"][0]["title"], "Message from QA")
                page.locator("#quick-new").click()
                page.locator("#message").fill("Only on my phone")
                page.reload()
                expect(page.locator("#message")).to_have_value("Only on my phone")
                self.assertEqual(self.core.chat.drafts()["drafts"],[])
                link = self.core.chat.register_workspace(self.root)
                cid = self.core.chat.list_chats()["chats"][0]["id"]
                self.core.chat.edit(cid, {"workspace_id":link["id"]})
                page.evaluate("id => window.kestir.openChat(id)",cid)
                expect(page.locator("#mobile-note")).to_be_visible()
                expect(page.locator("#composer")).to_be_hidden()
                self.assertEqual(paths.count("/api/pair"),1)
                self.assertNotIn("/api/drafts", paths)
                self.assertTrue(all("?" not in path for path in paths))
                for key in ("controls.js", "markdown.js", "extras.js"):
                    self.assertIn("/"+key, paths)
                self.assertEqual(errors,[])
                self.assertEqual(len(self.calls),1)
                if remember:
                    page.locator("#open-sidebar").click()
                    page.locator("#phone-settings").click()
                    page.locator("#disconnect-phone").click()
                    expect(page.locator("#code")).to_be_visible()
                    self.assertFalse(self.controller.status()["paired"])
                    self.assertTrue(page.evaluate("""() => !localStorage.getItem('kestir.remember.v1')
                        && !sessionStorage.getItem('kestir.phone.v1')"""))
            finally:
                browser.close()

if __name__ == "__main__":
    unittest.main()
