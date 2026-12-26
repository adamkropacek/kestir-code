"""Exercise the actual desktop API, database and a loopback model from Chrome."""
import os
import time
from http.server import ThreadingHTTPServer
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect
import extensions
import provider_setup
import test_accounts


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "Local Chrome is unavailable")
class DesktopIntegration(unittest.TestCase):
    def test_chat_through_two_accounts(self):
        harness = test_accounts.RoutingTest()
        self.addCleanup(harness.doCleanups)
        harness.setUp()
        harness.clock.side_effect = lambda: int(time.time() * 1000)
        api = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), test_accounts.FakeAPI))
        api.calls = []
        harness.serve(api)
        self.enterContext(patch.object(provider_setup, "status", return_value={
            name: dict(state="missing", can_install=False) for name in ("codex", "claude")}))
        self.enterContext(patch.object(provider_setup, "account_probe", return_value={"state":"missing"}))
        extensions.start(harness.server)
        self.addCleanup(extensions.stop, harness.server)
        origin = f"http://127.0.0.1:{harness.server.server_port}"
        endpoint = f"http://127.0.0.1:{api.server_port}/v1"
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            ctx = browser.new_context(viewport=dict(width=1240, height=820), service_workers="block")
            ctx.add_cookies([dict(name="kestir", value="desktop", url=origin + "/", httpOnly=True)])
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            page.set_default_timeout(5000)
            page.goto(origin)
            page.evaluate("kestir.startup")
            q = page.locator
            q("#starter").get_by_role("button", name="Connect", exact=True).click()
            panel = q("#accounts")
            q("#account-type").select_option("custom")
            q("#account-url").fill(endpoint)
            q("#account-model").fill("lab/model:small")
            for num in ("one", "two"):
                if num == "two":
                    panel.get_by_role("button", name="Add key", exact=True).click()
                q("#account-name").fill("Local " + num)
                q("#account-key").fill("fixture-" + num)
                panel.get_by_role("button", name="Add account", exact=True).click()
                expect(panel).to_contain_text("Local " + num)
            panel.get_by_role("button", name="New chat", exact=True).click()
            expect(q("#provider")).to_have_value("custom")
            q("#message").fill("Hello")
            q("#message").press("Enter")
            expect(q("#thread")).to_contain_text("usage limit", timeout=8000)
            self.assertEqual([x[1] for x in api.calls], ["Bearer fixture-one"])
            page.evaluate("kestir.openAccounts()")
            panel.get_by_role("button", name="Use this account", exact=True).click()
            expect(panel.locator(".account-row").filter(has_text="Local two")).to_contain_text("Selected")
            page.keyboard.press("Escape")
            q("#message").fill("Again")
            q("#message").press("Enter")
            expect(q("#thread")).to_contain_text("API reply", timeout=8000)
            self.assertEqual([x[1] for x in api.calls], ["Bearer fixture-one", "Bearer fixture-two"])
            self.assertEqual(api.calls[1][2]["messages"], [{"role":"user","content":"Hello"},
                                                           {"role":"user","content":"Again"}])
            page.reload()
            page.evaluate("kestir.startup")
            page.evaluate("kestir.openAccounts()")
            expect(panel).to_contain_text("Local two")
            self.assertNotIn("fixture-", page.content())
            self.assertEqual(errors, [])
            browser.close()
