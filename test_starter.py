"""Desktop setup in disposable profiles. Network and all installer/login calls are simulated."""
import unittest
from playwright.sync_api import expect
import test_browser


class FirstLaunch(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setup_page(self, page, initial="missing", windows=False):
        self.actions = []
        self.state = {"codex": initial, "claude": "missing"}

        def setup(route):
            if route.request.method == "POST":
                body = route.request.post_data_json
                self.actions.append(body)
                self.state[body["provider"]] = "signed_out" if body["action"] == "install" else "ready"
                return route.fulfill(json={"ok": True})
            route.fulfill(json={k: {"state": v, "can_install": v == "missing"} for k, v in self.state.items()})

        if windows:
            page.add_init_script("window.kestirWindows=true")
        page.route("**/api/models", lambda r: r.fulfill(json=dict(setup=True, models=[])))
        page.route("**/api/providers", setup)
        page.reload()
        page.evaluate("kestir.startup")
        return page.locator

    def test_new_mac(self):
        with self.site(self.playwright.webkit, 1280, 800) as (page, server):
            q = self.setup_page(page)
            codex = q('#starter [data-assistant=codex]')
            expect(codex).to_have_text("Install")
            self.assertEqual(self.actions, [])
            test_browser.BrowserTest.snap(page, "welcome")
            codex.click()
            expect(codex).to_have_text("Sign in")
            test_browser.BrowserTest.snap(page, "sign-in")
            codex.click()
            expect(codex).to_have_text("Use Codex")
            self.assertEqual(self.actions, [dict(provider="codex", action=a) for a in ("install", "login")])
            test_browser.BrowserTest.snap(page, "ready")
            codex.click()
            expect(q("#try-example")).to_have_text("Try this prompt")
            test_browser.BrowserTest.snap(page, "guide")
            q("#try-example").click()
            expect(q("#message")).to_have_value("Make a checklist for this week. Draft on Monday, review on Wednesday, publish on Friday. Reply in chat only.")
            expect(q("#permission")).to_have_value("read-only")
            expect(q("#machine")).to_have_value("mac")
            self.assertEqual(self.requests, [])
            test_browser.BrowserTest.snap(page, "example")
            q("#message").press("Enter")
            expect(q("#thread .reply")).to_have_count(1)
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0][4]["permission"], "read-only")
            page.reload()
            page.evaluate("kestir.startup")
            expect(q("#starter")).to_be_hidden()
            q("#show-more").click()
            q("#getting-started").click()
            expect(codex).to_have_text("Use Codex")
            page.keyboard.press("Escape")
            expect(q("#starter")).to_be_hidden()

    def test_unknown_status_rechecks_without_login(self):
        with self.site(self.playwright.chromium, 1100, 780) as (page, server):
            q = self.setup_page(page, "unknown")
            codex = q('#starter [data-assistant=codex]')
            expect(codex).to_have_text("Retry")
            self.state["codex"] = "ready"
            codex.click()
            expect(codex).to_have_text("Use Codex")
            self.assertEqual(self.actions, [])
            codex.click()
            page.get_by_text("Work with a project folder", exact=True).click()
            expect(q("#starter")).to_contain_text("Find the test command")
            self.assertFalse(self.calls)

    def test_project_example_is_an_unsent_private_draft(self):
        with self.site(self.playwright.chromium, 1080, 760) as (page, server):
            q = self.setup_page(page, "ready")
            codex = q('#starter [data-assistant=codex]')
            expect(codex).to_have_text("Use Codex")
            page.keyboard.press("Escape")
            q("#message").fill("Keep this draft")
            page.evaluate("""() => {
                kestir.setSidebarFolders([{id:'testsuite',name:'Example project',path:'/example'}])
                kestir.updateWorkspace('testsuite')
                kestir.openGuide()
            }""")
            expect(codex).to_have_text("Use Codex")
            codex.click()
            expect(q("#starter .g-example")).to_contain_text("Example project")
            expect(q("#starter .g-example")).to_contain_text("Find the test command")
            test_browser.BrowserTest.snap(page, "project-guide")
            q("#try-example").click()
            expect(q("#message")).to_have_value("Find the test command in this project. Show the file and command without running tests or changing files.")
            expect(q("#permission")).to_have_value("read-only")
            self.assertEqual(page.evaluate("kestir.workspace"), "testsuite")
            self.assertTrue(page.evaluate("currentSettings().remote_enabled===false"))
            self.assertTrue(page.evaluate("[...drafts.values()].some(d=>d.text==='Keep this draft')"))
            self.assertFalse(self.calls)

    def test_windows_and_skip(self):
        with self.site(self.playwright.chromium, 1080, 760) as (page, server):
            q = self.setup_page(page, "ready", windows=True)
            expect(q("#starter")).to_be_visible()
            page.get_by_role("button", name="Quick guide").click()
            expect(q("#starter")).not_to_contain_text("Connect phone")
            expect(q("#starter")).not_to_contain_text("Add computer")
            page.keyboard.press("Escape")
            page.evaluate("kestir.flushDrafts()")
            page.reload()
            page.evaluate("kestir.startup")
            expect(q("#starter")).to_be_hidden()
            self.assertEqual(self.actions, [])

    def test_protect_draft_and_recover(self):
        with self.site(self.playwright.chromium, 1000, 720) as (page, server):
            page.locator("#message").fill("Important unsent draft")
            page.evaluate("kestir.flushDrafts()")
            q = self.setup_page(page, "ready")
            expect(q("#starter")).to_be_hidden()
            expect(q("#message")).to_have_value("Important unsent draft")
            q("#show-more").click()
            q("#getting-started").click()
            page.route("**/api/providers", lambda r: r.fulfill(status=409, json={"error":"Verification failed."})
                       if r.request.method == "POST" else r.fallback())
            q('#starter [data-assistant=claude]').click()
            expect(q("#starter .g-error")).to_contain_text("Verification failed")
            expect(q("#setup-check")).to_be_enabled()
            q('#starter [data-assistant=codex]').click()
            q("#try-example").click()
            page.evaluate("kestir.flushDrafts()")
            drafts = server.chat.drafts()["drafts"]
            self.assertIn("Important unsent draft", [d["text"] for d in drafts])
            self.assertEqual(len(drafts), 2)
            self.assertEqual(self.requests, [])

    def test_compact_guide_and_phone(self):
        with self.site(self.playwright.webkit, 390, 684) as (page, server):
            q = self.setup_page(page)
            expect(q("#starter")).to_be_visible()
            self.assertTrue(q("#starter").evaluate("d=>d.scrollWidth<=d.clientWidth"))
            page.get_by_role("button", name="Quick guide").click()
            page.route("**/api/phone", lambda r: r.fulfill(json=dict(enabled=False, setup="login")))
            page.get_by_role("button", name="Connect phone", exact=True).and_(q('#starter button')).click()
            expect(q("#starter")).to_be_hidden()
            expect(q("#phone")).to_contain_text("Sign in to Tailscale")
            self.assertIsNone(server.phone)
