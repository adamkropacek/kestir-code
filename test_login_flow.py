"""Desktop sign-in and focus regression tests. No real CLI, network sign-in or model call."""
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import core
import extensions
import provider_setup
import providers
import test_accounts


class ProfileChecks(unittest.TestCase):
    setUp = test_accounts.RoutingTest.setUp
    serve = test_accounts.RoutingTest.serve
    api = test_accounts.RoutingTest.api

    def test_access_denial_does_not_request_a_new_login(self):
        for status, reason in [(403,"access"),(401,"auth"),(429,"limit")]:
            refusal = providers.TurnStatus({})
            refusal.observe(dict(type="assistant", error="oauth_org_not_allowed",
                                 message={"model":"<synthetic>", "content":[{"type":"text","text":"private"}]}))
            self.assertEqual(refusal.reason, "access")
            with self.assertRaises(providers.ProviderError) as caught:
                refusal.observe(dict(type="result", is_error=True, api_error_status=status))
            self.assertEqual(caught.exception.reason, reason)
            self.assertNotIn("private", str(caught.exception))
        self.assertIsNone(providers._failure_reason({"type":"assistant", "message":{"content":"payment is past due"}}))

    def test_guide_recovers_after_signed_out_sync(self):
        with patch.object(provider_setup, "account_probe", return_value={"state":"signed_out"}):
            self.api(body=dict(action="verify", id="claude"))
        self.assertFalse(self.manager.snapshot()["accounts"][1]["ready"])
        self.manager.setup_status()
        row = self.manager.snapshot()["accounts"][1]
        self.assertEqual(row["access"]["state"], "local")
        self.assertTrue(row["ready"])
        with patch.object(providers, "claude_models", return_value=providers.claude_aliases()):
            self.assertTrue(self.manager.catalogs()[1])

    def test_guide_rejects_an_api_only_profile(self):
        def status(name, **kwargs):
            kwargs["details"]["subscription"] = name=="codex"
            return "ready"
        self.check.side_effect = status
        with patch.object(provider_setup, "account_probe", return_value={"state":"api"}):
            self.assertEqual(self.manager.setup_status()["claude"]["state"], "api")
        self.assertFalse(self.manager.snapshot()["accounts"][1]["ready"])

    def test_scoped_verification_and_guide_use_current_profile(self):
        aid = self.api(body=dict(action="add", provider="claude", name="Studio"))["accounts"][-1]["id"]
        env = {"CLAUDE_CONFIG_DIR": str(self.root / "Profiles" / aid)}
        with patch.object(provider_setup, "account_probe") as probe:
            for state in ("signed_out", "inactive", "api", "unknown", "local"):
                probe.return_value = dict(state=state, identity="private" if state=="local" else None)
                result = self.api(body=dict(action="verify", id=aid))
                probe.assert_called_once_with("claude", env, identity_only=True)
                probe.reset_mock()
                extra = result["accounts"][-1]
                self.assertEqual(extra["ready"], state=="local")
                self.assertEqual(extra["access"]["state"], state)
                self.assertNotIn("private", repr(result))
                self.assertFalse(extra["selected"])
            self.api(body=dict(action="verify", id="unregistered"), status=409)
            self.api(body=dict(action="verify", id=aid, account_env={}), status=409)
            probe.assert_not_called()
        self.api(body=dict(action="select", id=aid))
        self.manager.setup_status()
        self.assertIn(env, [c.kwargs["account_env"] for c in self.check.call_args_list])
        self.manager.start_login("claude")
        self.login.assert_called_with("claude", "login", account_env=env)
        self.assertFalse(self.manager.rows()[-1]["ready"])
        self.assertTrue(self.manager.rows()[1]["ready"])
        self.api(body=dict(action="enable", id=aid, enabled=False))
        self.api(body=dict(action="verify", id=aid), status=409)
        self.assertEqual(self.manager.setup_status()["claude"]["state"], "disabled")
        self.assertEqual(self.manager.selection("claude", None), aid)

    def test_usage_does_not_follow_the_default_profile(self):
        aid = self.api(body=dict(action="add", provider="claude", name="Second"))["accounts"][-1]["id"]
        with patch.object(provider_setup, "account_probe", return_value=dict(state="local", identity="second")):
            self.api(body=dict(action="verify", id=aid))
        self.api(body=dict(action="select", id=aid))
        self.meter["claude"] = dict(observedAtMs=self.clock(), weekly=dict(usedPct=88,resetAtMs=self.clock()+3000))
        self.assertNotIn("weekly", self.api("usage")["claude"])
        self.manager.report(aid, dict(weekly=dict(usedPct=12,resetAtMs=self.clock()+3000)))
        self.assertEqual(self.api("usage")["claude"]["weekly"]["usedPct"], 12)
        self.api(body=dict(action="remove", id=aid))
        self.assertEqual(self.api("usage")["claude"], {"access":"disabled"})


@unittest.skipIf(os.environ.get("CODEX_SANDBOX")=="seatbelt", "No local browser")
class DesktopLogin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(channel="chrome", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        # These checks count the calls that answer a message, not the request that names the chat.
        self.enterContext(patch.object(core.Chat, "_name_later"))
        from playwright.sync_api import expect
        self.expect = expect
        self.access = "signed_out"
        self.calls = []
        self.errors = []
        self.harness = test_accounts.RoutingTest()
        self.addCleanup(self.harness.doCleanups)
        self.harness.setUp()
        self.harness.clock.side_effect = lambda: int(time.time()*1000)
        self.manager = self.harness.manager

        def probe(name, env, *args, **kwargs):
            if name=="codex":
                return dict(state="live", identity="codex")
            if not env:
                return dict(state="local", identity="original")
            return dict(state=self.access, identity="extra" if self.access=="local" else None)

        def invoke(*args, **kwargs):
            env = args[4]["account_env"]
            self.calls.append(env)
            if not env:
                raise providers.ProviderError("access")
            return "Reply from Studio"

        self.enterContext(patch.object(provider_setup, "account_probe", side_effect=probe))
        self.enterContext(patch.object(provider_setup, "subscription_login", return_value=True))
        self.enterContext(patch.object(providers, "_command", side_effect=lambda n:[n]))
        self.enterContext(patch.object(providers, "_invoke", side_effect=invoke))
        self.enterContext(patch.object(providers, "claude_models", return_value=providers.claude_aliases()))
        self.enterContext(patch.object(providers, "codex_models", return_value=[
            dict(id="gpt-6.3-astra", name="GPT-6.3-Astra", efforts=["low","medium","high"])]))
        server = self.harness.server
        extensions.start(server)
        self.addCleanup(extensions.stop, server)
        origin = f"http://127.0.0.1:{server.server_port}"
        ctx = self.browser.new_context(viewport=dict(width=1240,height=820),service_workers="block",has_touch=True)
        self.addCleanup(ctx.close)
        ctx.add_cookies([dict(name="kestir",value="desktop",url=origin+"/",httpOnly=True)])
        page = self.page = ctx.new_page()
        page.on("pageerror", lambda exc:self.errors.append(str(exc)))
        page.route("**/*", lambda r:r.continue_() if r.request.url.startswith(origin+"/") else r.abort())
        page.set_default_timeout(6500)
        page.goto(origin)
        page.evaluate("kestir.startup")
        self.q = page.locator
        self.panel = self.q("#accounts")
        self.q("#starter .g-close").click()
        page.evaluate("document.documentElement.dataset.theme='dark'")

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def shot(self, name, selector="#accounts"):
        if folder := os.environ.get("KESTIR_LOGIN_QA"):
            frame = self.q(selector)
            self.assertTrue(frame.evaluate("e=>e.scrollWidth<=e.clientWidth+1"))
            frame.screenshot(path=Path(folder)/(name+".png"),animations="disabled")

    def button(self, name):
        return self.panel.get_by_role("button", name=name, exact=True)

    def add(self):
        self.button("Add account").click()
        self.q("#account-type").select_option("claude")
        self.q("#account-name").fill("Studio")
        self.shot("add")
        self.button("Sign in and use").click()
        self.expect(self.q(".login-status")).to_contain_text("Waiting")
        self.shot("pending")
        self.harness.login.assert_called_once()
        return self.manager.rows()[-1]["id"]

    def test_rejection_then_sign_in_and_send_from_new_profile(self):
        q = self.q
        q("#provider").click()
        q('#provider-menu [aria-label="Claude"]').click()
        q("#message").fill("Synthetic request")
        q("#send").click()
        self.expect(q(".turn-error")).to_contain_text("provider denied access")
        self.assertEqual(self.calls, [{}])
        self.shot("recovery", "#thread")
        q(".turn-error").get_by_role("button", name="Manage accounts").click()
        self.expect(self.panel).to_contain_text("Default Claude")
        aid = self.add()
        self.assertEqual(self.manager.selection("claude", None), "claude")
        self.access = "unknown"
        self.button("Check now").click()
        self.expect(q(".login-status")).to_contain_text("verify")
        self.assertEqual(self.manager.selection("claude", None), "claude")
        self.access = "local"
        self.expect(self.panel).to_contain_text("Studio is selected", timeout=8000)
        self.expect(q(f'[data-account="{aid}"] .selected')).to_have_text("Selected")
        self.expect(q('[data-account="claude"] .selected')).to_have_count(0)
        self.assertEqual(self.manager.selection("claude", None), aid)
        self.shot("selected")
        for width in (320,390,575,740,1240):
            self.page.set_viewport_size(dict(width=width,height=820))
            self.assertTrue(self.panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1"))
            if width==390:
                self.page.evaluate("document.documentElement.dataset.theme='light'")
                self.shot("compact")
        self.button("Close accounts").click()
        self.assertEqual(self.calls, [{}])
        q("#provider").click()
        self.expect(q('#provider-menu [aria-label="Claude"]')).to_contain_text('Studio')
        self.page.keyboard.press("Escape")
        q("#message").fill("Next message")
        q("#send").click()
        self.expect(q("#thread")).to_contain_text("Reply from Studio")
        self.assertEqual(self.calls, [{},{"CLAUDE_CONFIG_DIR":str(self.harness.root/"Profiles"/aid)}])
        self.page.reload()
        self.page.evaluate("kestir.startup")
        self.page.evaluate("kestir.openAccounts()")
        self.expect(q(f'[data-account="{aid}"] .selected')).to_have_text("Selected")

    def test_cancel_does_not_redirect_or_send(self):
        self.q("#message").fill("Keep this draft")
        self.page.evaluate("kestir.openAccounts()")
        self.expect(self.panel).to_contain_text("Default Claude")
        aid = self.add()
        self.access = "inactive"
        self.button("Check now").click()
        self.expect(self.q(".login-status")).to_contain_text("subscription")
        self.button("Back to accounts").click()
        self.access = "local"
        self.button("Refresh").click()
        self.page.evaluate("window.dispatchEvent(new Event('focus'))")
        self.assertEqual(self.manager.selection("claude", None), "claude")
        self.button("Close accounts").click()
        self.expect(self.q("#message")).to_have_value("Keep this draft")
        self.assertFalse(self.calls)
        self.assertNotEqual(aid, "claude")

    def test_checkboxes_use_neutral_ink(self):
        colors = self.page.evaluate("""() => {
            const panel = document.getElementById('extra-panel');
            const row = document.createElement('label');
            row.className = 'x-loop';
            const check = document.createElement('input');
            check.type = 'checkbox';
            row.append(check);
            panel.append(row);
            const colors = [check, document.getElementById('edit-pin')].map(
                item => getComputedStyle(item).accentColor);
            row.remove();
            return colors;
        }""")
        for color in colors:
            self.assertRegex(color, r"^rgb\((\d+), \1, \1\)$")

    def test_pointer_and_keyboard_focus_are_distinct(self):
        q = self.q
        q("#message").fill("Draft")
        for method in ("click","tap"):
            for name in ("provider","model","effort","permission"):
                target, face = q("#"+name), q("#"+name+"-face")
                getattr(target,method)()
                getattr(q("#"+name+"-menu [aria-checked=true]"),method)()
                self.expect(face).to_have_css("outline-style","none")
                self.expect(target).to_be_focused()
        self.shot("composer", "#composer")
        q("#effort").press("Enter")
        self.page.keyboard.press("Home")
        self.page.keyboard.press("Enter")
        self.expect(q("#effort")).to_be_focused()
        self.expect(q("#effort-face")).to_have_css("outline-style","solid")
        color = q("#effort-face").evaluate("el=>getComputedStyle(el).outlineColor")
        self.assertEqual(len(set(color[4:-1].split(", "))), 1)
        q("#effort").click()
        q("#effort-menu [aria-label=High]").click()
        self.expect(q("#effort-face")).to_have_css("outline-style","none")
        self.assertFalse(self.calls)
