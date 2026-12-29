"""Account UI with a fresh headless Chrome context and fully intercepted HTTP."""
import os
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

HERE = Path(__file__).resolve().parent
ORIGIN = "http://127.0.0.1:19876"
KIMI = "kimi-k3.1-pro"
MOONSHOT = "https://api.moonshot.ai/v1"


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "No browser in the macOS sandbox")
class AccountUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(channel="chrome", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.errors = []
        self.requests = []
        self.context = self.browser.new_context(viewport={"width": 1240, "height": 850},
                                                service_workers="block", locale="en-US")
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(4000)
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        self.context.set_offline(True)
        self.page.expose_function("offlineFixture", self.fixture)
        self.context.route("**/*", self.serve)
        self.q = self.page.locator
        self.manager = self.q("#accounts")
        self.profiles = [
            dict(id="codex", name="Default Codex", provider="codex", default=True, enabled=True,
                 ready=True, selected=False, weekly=self.window(100, 4), session=self.window(23, 1)),
            dict(id="claude", name="Default Claude", provider="claude", default=True, enabled=True,
                 ready=True, selected=True, weekly=self.window(None, 72), session=self.window(48, 3)),
            dict(id="second", name="Work", provider="codex", default=False, enabled=True,
                 ready=True, selected=True, weekly=self.window(47, 54), session=self.window(8, 2)),
        ]
        self.enabled = True
        self.first = False
        self.reject = False
        self.models = []

    def tearDown(self):
        self.assertEqual(self.errors, [])

    @staticmethod
    def window(used, hours):
        return dict(usedPct=used, resetAtMs=int((time.time() + hours * 3600) * 1000))

    def open(self, origin=ORIGIN):
        self.page.goto(origin + "/")
        self.page.evaluate("kestir.startup")

    def snapshot(self, name):
        destination = os.environ.get("KESTIR_ACCOUNTS_QA")
        if destination:
            target = Path(destination)
            target.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=target / (name + ".png"))

    def add_api(self, name, model, url=MOONSHOT, protocol="chat"):
        mid = next((p["model_id"] for p in self.profiles
                    if (p.get("model"), p.get("url"), p.get("protocol")) == (model, url, protocol)), None)
        first = mid is None
        if first:
            mid = "api-" + name.lower()
            target = urlsplit(url)
            self.models.append(dict(id=mid, name=f"{model} ({target.netloc}{target.path}, {protocol})", efforts=[]))
        self.profiles.append(dict(id=name.lower(), name=name, provider="custom", protocol=protocol, url=url,
                                  model=model, model_id=mid, default=False, enabled=True, ready=True, selected=first))

    def serve(self, route):
        """One synthetic document, with all code loaded as text from the QA copy."""
        request = urlsplit(route.request.url)
        if request.netloc == urlsplit(ORIGIN).netloc and request.path in ("/brand.png", "/brand@2x.png", "/favicon.ico"):
            return route.fulfill(path=HERE / request.path[1:])
        if request.netloc != urlsplit(ORIGIN).netloc or request.path != "/":
            return route.abort()
        html = (HERE / "index.html").read_text(encoding="utf-8")
        for name in ("accounts", "controls", "markdown", "viewer", "queue", "permission", "schedules",
                     "machines", "insights", "overview", "extras", "starter"):
            source = (HERE / (name + ".js")).read_text(encoding="utf-8")
            html = html.replace(f'<script src="/{name}.js"></script>',
                                "<script>" + source.replace("</script", r"<\/script") + "</script>")
        begin = html.index("async function requestOnce(path, body) {")
        end = html.index("\n}", begin) + 2
        api = """async function requestOnce(path,body) {
          const result=await window.offlineFixture(path,body || null);
          if (result.error) throw Object.assign(new Error(result.error),{status:400});
          return result;
        }
        """
        route.fulfill(content_type="text/html", body=html[:begin] + api + html[end:])

    def button(self, label):
        return self.manager.get_by_role("button", name=label, exact=True)

    def account_button(self, account, label):
        section = self.q(f'#accounts [data-account="{account}"]')
        return section.get_by_role("button", name=label, exact=True)

    def via_accounts(self):
        self.q("#usage .usage-row").first.click()
        self.q("#account-manage").click()
        expect(self.q("#accounts [data-account=codex]")).to_be_visible()

    def via_picker(self):
        self.q("#provider").click()
        self.q("#provider-menu [role=menuitem]").click()
        expect(self.q("#accounts [data-account=codex]")).to_be_visible()

    def fixture(self, path, body):
        """Use only the in-memory responses prepared by each test. Never retain a credential."""
        if body and "key" in body:
            if path != "accounts" or body.get("action") != "add":
                self.errors.append("API key present outside account setup")
            body.pop("key")
        self.requests.append((path, body))
        if path == "accounts":
            if body and self.reject:
                return {"error": "Choose a different account name."}
            if body and body.get("action")=="select":
                target = next(a for a in self.profiles if a["id"]==body["id"])
                for a in self.profiles:
                    if a["provider"]==target["provider"]:
                        a["selected"] = a is target
            return dict(accounts=self.profiles, custom=self.models)
        if path == "messages":
            return {"error": "Synthetic delivery failure"}
        return {
            "models": dict(accounts_enabled=self.enabled, custom=self.models, models=[], claude=[], setup=True),
            "providers": {key: {"state": "missing", "can_install": True} for key in ("codex", "claude")},
            "preferences": dict(welcomeSeen=not self.first),
            "usage": getattr(self, "usage", {}),
            "drafts": dict(drafts=[]),
            "chats": dict(chats=[]),
            "loops": dict(loops=[]),
            "workspaces": dict(workspaces=[dict(id="default", name="Workspace", path="Workspace")]),
            "phone-options": dict(accounts_enabled=True, custom=self.models, models=[]),
        }.get(path, {})

    def test_onboarding_kimi_and_safe_delivery(self):
        self.first = True
        self.open()
        expect(self.q("#starter")).to_contain_text("Kimi or another API")
        self.snapshot("first-launch")
        self.q("#starter").get_by_role("button", name="Connect", exact=True).click()
        expect(self.q("#account-model")).to_have_value(KIMI)
        expect(self.q("#account-url")).to_have_value(MOONSHOT)
        expect(self.q("#account-protocol")).to_have_value("chat")
        self.q("#account-name").fill("Personal")
        self.snapshot("connect-kimi")
        self.reject = True
        sample = "synthetic-only"
        self.q("#account-key").fill(sample)
        self.button("Add account").click()
        expect(self.manager.locator('[role="alert"]')).to_be_visible()
        expect(self.q("#account-key")).to_have_value("")
        self.reject = False
        self.add_api("Personal", KIMI)
        self.q("#account-key").fill(sample)
        self.button("Add account").click()
        expect(self.account_button("personal", "New chat")).to_be_visible()
        self.snapshot("added-kimi")
        self.account_button("personal", "New chat").click()
        expect(self.q("#provider")).to_have_value("custom")
        expect(self.q("#api-notice")).to_contain_text("api.moonshot.ai")
        expect(self.q("#api-notice")).to_contain_text("history and attachments")
        self.q("#message").fill("Show the summary")
        expect(self.q("#model-face")).to_contain_text(KIMI)
        expect(self.q("#machine")).to_be_disabled()
        expect(self.q("#permission")).to_be_disabled()
        expect(self.q("#permission-trigger")).to_be_hidden()
        expect(self.q("#permission")).to_have_value("read-only")
        for selector in ("#plan-actions", "#chat-phone", "#speed-trigger", "#effort-trigger", "#send-parallel"):
            expect(self.q(selector)).to_be_hidden()
        self.snapshot("api-chat")
        self.q("#message").press("Enter")
        expect(self.q("#notice")).to_contain_text("Synthetic delivery failure")
        expect(self.q("#message")).to_have_value("Show the summary")
        data = next(body for path, body in self.requests if path == "messages")
        self.assertEqual({k: data[k] for k in ("model", "machine", "permission", "provider", "speed", "effort")},
                         dict(model="api-personal", machine="mac", permission="read-only",
                              provider="custom", speed="standard", effort="auto"))
        self.assertFalse(data["remote_enabled"])
        self.assertFalse({"workflow", "delivery", "url"} & data.keys())
        self.assertNotIn(sample, self.page.evaluate("JSON.stringify([localStorage,sessionStorage])"))
        self.assertNotIn(sample, self.page.content())
        self.assertFalse(any(body for path, body in self.requests if path == "providers"))

    def test_profiles_limits_and_native_login(self):
        self.open()
        self.via_accounts()
        expect(self.account_button("codex", "Remove")).to_have_count(0)
        expect(self.q("#accounts [data-account=codex]")).to_contain_text("100% used")
        expect(self.q("#accounts [data-account=claude]")).to_contain_text("Usage unknown")
        expect(self.q("#accounts [data-account=second] .account-state")).to_have_text("Selected")
        expect(self.account_button("codex", "Use this account")).to_be_visible()
        expect(self.q("#accounts time")).to_have_count(6)
        self.assertEqual(self.manager.locator(".account-row").evaluate_all(
            "rows=>rows.map(r=>r.dataset.account)"), ["codex", "second", "claude"])
        self.snapshot("native-accounts")
        self.profiles[0]["enabled"] = False
        self.account_button("codex", "Disable").click()
        expect(self.account_button("codex", "Enable")).to_be_visible()
        self.profiles[0]["enabled"] = True
        self.account_button("codex", "Enable").click()
        self.button("Add account").click()
        self.q("#account-type").select_option("claude")
        self.q("#account-name").fill("Studio")
        self.profiles.append(dict(id="extra", name="Studio", provider="claude", default=False,
                                  ready=False, enabled=True, selected=False))
        self.button("Sign in and use").click()
        expect(self.q(".login-status")).to_contain_text("Waiting for sign-in")
        self.profiles[-1].update(ready=True,access={"state":"local"})
        self.button("Check now").click()
        expect(self.q("#accounts [data-account=extra] .account-state")).to_have_text("Selected")
        self.account_button("extra", "Remove").click()
        expect(self.manager).to_contain_text("files stay on this computer")
        self.button("Cancel").click()
        expect(self.q("#accounts [data-account=extra]")).to_be_visible()
        self.account_button("extra", "Remove").click()
        self.profiles = self.profiles[:-1]
        self.button("Remove account").click()
        expect(self.button("Add account")).to_be_visible()
        expect(self.q("#accounts [data-account=extra]")).to_have_count(0)
        actions = [body for path, body in self.requests if path == "accounts" and body]
        self.assertIn({"action":"catalog"},actions)
        self.assertEqual([body for body in actions if body not in ({"action":"catalog"},{"action":"sync"})],
                         [dict(action="enable", id="codex", enabled=False),
                          dict(action="enable", id="codex", enabled=True),
                          dict(action="add", provider="claude", name="Studio"),
                          dict(action="verify", id="extra"), dict(action="select", id="extra"),
                          dict(action="remove", id="extra")])
        self.assertFalse(any(path == "messages" for path, _ in self.requests))

    def test_removed_api_cannot_fall_back_to_another_destination(self):
        self.add_api("First", KIMI)
        self.add_api("Backup", "example-name", "https://api.example.org/v1", "responses")
        self.open()
        self.q("#message").fill("Keep this draft")
        self.q("#provider").click()
        self.q('#provider-menu [aria-label="API"]').click()
        expect(self.q("#model")).to_have_value("api-first")
        expect(self.q("#send")).to_be_enabled()
        self.via_picker()
        self.account_button("first", "Remove").click()
        self.models = self.models[1:]
        self.profiles = [p for p in self.profiles if p["id"] != "first"]
        self.button("Remove account").click()
        expect(self.button("Add account")).to_be_visible()
        self.button("Close accounts").click()
        expect(self.q("#model")).to_have_value("api-first")
        expect(self.q("#model-face")).to_contain_text("Unavailable")
        expect(self.q("#send")).to_be_disabled()
        expect(self.q("#message")).to_have_value("Keep this draft")
        self.q("#message").press("Enter")
        self.assertFalse(any(path == "messages" for path, _ in self.requests))
        self.q("#model").select_option("api-backup")
        expect(self.q("#send")).to_be_enabled()
        expect(self.q("#api-notice")).to_contain_text("api.example.org")
        self.q("#provider").select_option("claude")
        expect(self.q("#api-notice")).to_be_hidden()
        expect(self.q("#machine")).to_be_enabled()
        expect(self.q("#permission")).to_be_enabled()
        expect(self.q("#permission")).to_have_value("read-only")

    def test_local_api_and_another_key_in_compact_window(self):
        self.open()
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.evaluate("theme('light')")
        self.via_picker()
        self.button("Add account").click()
        self.q("#account-type").select_option("custom")
        self.q("#account-name").fill("Local")
        self.q("#account-protocol").select_option("messages")
        self.q("#account-url").fill("http://127.0.0.1:8080/v1")
        self.q("#account-model").fill("test-model")
        self.add_api("Local", "test-model", "http://127.0.0.1:8080/v1", "messages")
        self.button("Add account").click()
        expect(self.account_button("local", "Add key")).to_be_visible()
        expect(self.account_button("local", "New chat")).to_be_in_viewport()
        self.snapshot("compact-accounts")
        self.assertTrue(self.manager.evaluate("d => d.scrollWidth <= d.clientWidth"))
        self.account_button("local", "Add key").click()
        expect(self.q("#account-model")).to_have_value("test-model")
        expect(self.q("#account-url")).to_have_value("http://127.0.0.1:8080/v1")
        expect(self.q("#account-protocol")).to_have_value("messages")
        expect(self.q("#account-key")).to_have_value("")
        self.q("#account-name").fill("Backup")
        self.q("#account-key").fill("synthetic-local")
        self.add_api("Backup", "test-model", "http://127.0.0.1:8080/v1", "messages")
        self.button("Add account").click()
        self.account_button("local", "New chat").click()
        expect(self.q("#model option")).to_have_count(1)
        self.assertTrue(self.q("#composer").evaluate("d => d.scrollWidth <= d.clientWidth"))
        self.snapshot("compact-composer")

    def test_account_management_is_desktop_only(self):
        self.enabled = False
        self.add_api("Example", KIMI)
        self.open()
        expect(self.q("#provider option")).to_have_count(2)
        expect(self.q("#account-manage")).to_be_hidden()
        self.enabled = True
        self.open(ORIGIN.replace("http:", "https:"))
        expect(self.q("#provider option")).to_have_count(2)
        expect(self.manager).to_have_count(0)
        expect(self.q("#account-manage")).to_have_count(0)
        self.assertFalse(any(path == "accounts" for path, _ in self.requests))

    def test_access_reason_and_recovery(self):
        self.open()
        row=self.q('#usage [data-provider=claude]')
        for state, label in (("signed_out","Signed out"), ("free","CLI reports Free"),
                             ("unknown","Check unavailable"), ("local","Signed in locally")):
            sample=dict(access=state)
            if state=="local":
                sample.update(observedAtMs=int(time.time()*1000), weekly=self.window(60, 2))
            self.usage = {"claude":sample}
            self.page.wait_for_function("!loadingUsage")
            self.page.evaluate("loadUsage(true)")
            expect(row).to_contain_text(label)
            if state=="local":
                expect(row.locator(".weekly")).to_have_text("60%")
            else:
                expect(row.locator(".quota-track")).to_have_count(0)
        self.assertFalse(any(path=="messages" for path,_ in self.requests))

    def test_unverified_claude_and_fable(self):
        self.page.set_viewport_size(dict(width=390,height=844))
        account=self.profiles[1]
        account["access"]=dict(state="local",plan="max")
        account["model:claude-fable-new"]=dict(self.window(93,3),observedAtMs=int((time.time()-7200)*1000))
        self.open()
        self.via_picker()
        row=self.q('#accounts [data-account=claude]')
        expect(row).not_to_contain_text("max")
        for text in ("Signed in locally","Selected","claude-fable-new","7% left","in 3h","Measured "):
            expect(row).to_contain_text(text)
        self.assertTrue(self.manager.evaluate("d=>d.scrollWidth<=d.clientWidth+1"))
        self.assertFalse(any(path=="messages" for path,_ in self.requests))
