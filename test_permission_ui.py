"""Composer permissions in an isolated browser with a fake provider."""
import unittest
from unittest.mock import patch
import providers

from playwright.sync_api import expect

import test_browser


class PermissionUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def test_effort_menu_and_current_turn(self):
        catalog = [dict(id="gpt-6.3-astra", name="GPT-6.3-Astra", efforts=list(providers.CODEX_EFFORTS))]
        self.enterContext(patch.object(providers, "codex_models", return_value=catalog))
        with self.site(self.playwright.webkit, 1220, 820) as (page, server):
            q = page.locator
            expect(q("#effort-face")).to_have_text("Agent default")
            expect(q("#model")).to_have_value("")
            q("#model").select_option(catalog[0]["id"])
            expect(q("#effort option")).to_have_count(1 + len(providers.CODEX_EFFORTS))
            q("#effort").click()
            expect(q("#effort-menu [aria-checked=true]")).to_have_text("Agent default")
            test_browser.BrowserTest.snap(page, "effort")
            q("#permission").click()
            expect(q("#effort-menu")).to_be_hidden()
            page.keyboard.press("Escape")
            q("#effort").press("Enter")
            page.keyboard.press("End")
            page.keyboard.press("Enter")
            expect(q("#effort-face")).to_have_text("Ultra")
            q("#permission").select_option("bypass")
            q("#message").fill(test_browser.PROMPT)
            q("#send").click()
            expect(q("#status")).to_contain_text("Running · Ultra")
            q("#permission").select_option("read-only")
            q("#effort").click()
            q("#effort-menu button").filter(has_text="Low").click()
            q("#message").fill(test_browser.QUESTION)
            q("#send").click()
            expect(q("#queued")).to_be_visible()
            expect(q("#status")).to_contain_text("Running · Ultra")
            expect(q("#effort-face")).to_have_text("Low")
            q("#stop").click()
            expect(q("#thread .reply")).to_have_count(1)
            self.assertEqual(["ultra", "low"], [c[4]["effort"] for c in self.calls])
            self.assertEqual(["bypass", "read-only"], [c[4]["permission"] for c in self.calls])
            page.reload()
            q("#chats .tree-row").first.click()
            expect(q("#effort-face")).to_have_text("Low")

    def test_keyboard_and_immediate_selection(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, _):
            q = page.locator
            control, menu = q("#permission"), q("#permission-menu")
            expect(q("#effort-trigger + #permission-trigger")).to_be_visible()
            expect(q("#permission-face")).to_have_text("Read-only")
            self.guard_view(page)
            control.click()
            expect(menu).to_be_visible()
            expect(menu.locator("[aria-checked=true]")).to_have_attribute("aria-label", "Read-only")
            self.assertLess(menu.bounding_box()["y"] + menu.bounding_box()["height"], control.bounding_box()["y"])
            page.keyboard.press("Escape")
            expect(menu).to_be_hidden()
            expect(control).to_be_focused()
            self.assertFalse(page.evaluate("window.kestirDismissPermission()"))
            control.press("Enter")
            page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            expect(control).to_have_value("workspace-write")
            expect(q("#permission-face")).to_have_text("Workspace write")
            control.click()
            q("#message").click(position={"x": 12, "y": 10})
            expect(menu).to_be_hidden()
            control.select_option("read-only")
            control.press("ArrowDown")
            page.keyboard.press("End")
            page.keyboard.press("Enter")
            expect(q("dialog[open]")).to_have_count(0)
            expect(control).to_have_value("bypass")
            self.assertFalse(self.calls)
            control.select_option("read-only")
            control.click()
            page.get_by_role("menuitemradio", name="Bypass permission").click()
            expect(q("dialog[open]")).to_have_count(0)
            expect(q("#permission-face")).to_have_text("Bypass permission")
            q("#message").fill(test_browser.QUESTION)
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            expect(control).to_have_value("bypass")
            expect(q("#permission-face")).to_have_text("Bypass permission")
            self.assertEqual([call[4]["permission"] for call in self.calls], ["bypass"])
            self.guard_view(page)

    def test_webkit_touch_and_fit(self):
        with self.site(self.playwright.webkit, 320, 640) as (page, _):
            q = page.locator
            control, menu = q("#permission"), q("#permission-menu")
            for width in (320, 390, 460, 760, 1061, 1280):
                page.set_viewport_size(dict(width=width, height=640))
                q("#effort").select_option("xhigh")
                self.guard_view(page)
                q("#effort").tap()
                expect(q("#effort-menu")).to_be_visible()
                if width == 320:
                    test_browser.BrowserTest.snap(page, "effort-320")
                page.evaluate("window.kestir.escape()")
                expect(q("#effort-menu")).to_be_hidden()
                self.assertLessEqual(q("#effort").bounding_box()["y"], control.bounding_box()["y"] + 1)
                self.assertAlmostEqual(q("#send").bounding_box()["y"], control.bounding_box()["y"], delta=3)
                control.tap()
                expect(menu).to_be_visible()
                box = menu.bounding_box()
                self.assertGreaterEqual(box["x"], 0)
                self.assertLessEqual(box["x"] + box["width"], width)
                self.assertGreaterEqual(box["y"], 0)
                page.evaluate("window.kestir.escape()")
                expect(menu).to_be_hidden()
            control.select_option("bypass")
            expect(q("dialog[open]")).to_have_count(0)
            expect(control).to_have_value("bypass")
            self.guard_view(page)
            self.assertFalse(self.calls)

    def test_native_fallback(self):
        with self.site(self.playwright.webkit, 1250, 770) as (page, _):
            page.locator("#permission").click()
            expect(page.locator("#permission-menu")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.locator("#permission-menu")).to_be_hidden()
            page.route("**/permission.js", lambda route: route.fulfill(content_type="text/javascript", body=""))
            page.reload()
            control = page.locator("#permission")
            expect(control).to_be_visible()
            expect(control).to_have_css("opacity", "1")
            control.select_option("bypass")
            expect(page.locator("dialog[open]")).to_have_count(0)
            expect(control).to_have_value("bypass")
            control.select_option("read-only")
            expect(control).to_have_value("read-only")
            self.assertFalse(self.calls)

    def test_persistence_and_opt_out(self):
        with self.site(self.playwright.webkit, 1220, 820) as (page, server):
            q = page.locator
            control = q("#permission")
            expect(control).to_have_value("read-only")
            control.select_option("bypass")
            for number in (1, 2):
                q("#message").fill(f"Question {number}")
                q("#send").click()
                expect(q("#thread .reply")).to_have_count(number)
                expect(control).to_have_value("bypass")
            cid = self.requests[-1]["chat_id"]
            control.select_option("read-only")
            page.evaluate("kestir.flushDrafts()")
            self.assertEqual(server.chat.detail(cid)["permission"], "read-only")
            q("#new-chat").click()
            expect(control).to_have_value("read-only")
            control.select_option("workspace-write")
            q("#message").fill("Other draft")
            page.evaluate("kestir.flushDrafts()")
            page.evaluate("sessionStorage.clear()")
            page.reload()
            expect(q("#message")).to_have_value("Other draft")
            expect(control).to_have_value("workspace-write")
            q("#chats .tree-row").first.click()
            expect(control).to_have_value("read-only")
            q("#message").fill("Restricted")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(3)
            control.select_option("bypass")
            expect(q("dialog[open]")).to_have_count(0)
            page.evaluate("kestir.flushDrafts()")
            self.assertEqual(server.chat.detail(cid)["permission"], "bypass")
            page.reload()
            q("#chats .tree-row").first.click()
            expect(control).to_have_value("bypass")
            q("#message").fill("Enabled again")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(4)
            self.assertEqual([c[4]["permission"] for c in self.calls], ["bypass", "bypass", "read-only", "bypass"])
