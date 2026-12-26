"""Desktop state replay, trusted clicks and real title delivery with synthetic CLI events."""
from pathlib import Path
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import core
import events
import providers
import test_browser


class UpdateButton(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        self.calls.append("title_hint" in options)
        title = "<chat-title>ORION Queue migration</chat-title>"
        answer = "Check that each scheduled job runs exactly once."
        if provider == "codex":
            return answer
        for part in ("<cha", title[4:], "\n", answer):
            events.progress(options, {"type": "stream_event", "event": {
                "delta": {"type": "text_delta", "text": part}}})
        if provider == "claude" and not options.get("live_input"):
            return '{"type":"result","subtype":"success","result":"Check that each scheduled job runs exactly once."}'
        return title + "\n" + answer

    def check(self, width):
        swift = (Path(__file__).parent / "macos/KestirLocal.swift").read_text(encoding="utf-8")
        script = swift.split('let updateClicks = WKUserScript(source: """', 1)[1].split('"""', 1)[0]
        self.assertNotIn("NSTitlebarAccessoryViewController", swift)
        with patch("provider_setup.subscription_login", return_value=True), patch.object(providers, "_invoke", self.invoke), self.site(self.playwright.chromium, width, 834) as (page, server):
            # Skip first-launch installation in the isolated profile. From this
            # point the real dispatcher runs up to the mocked CLI boundary.
            server.chat.provider = providers.native_provider
            q = page.locator
            if width < 760:
                q("#open-sidebar").click()
            button = q(".brand #app-update")
            expect(button).to_be_hidden()
            page.evaluate("window.clicks=[]; window.webkit={messageHandlers:{appUpdate:{postMessage:v=>clicks.push(v)}}}")
            page.evaluate(script)
            for state in ("available", "preparing", "waiting", "saving", "failed", "restart", "hidden", "available"):
                page.evaluate("s=>kestir.updateState(s)", state)
                self.assertEqual(button.is_visible(), state != "hidden")
                self.assertEqual(button.is_enabled(), state in ("available", "failed", "restart"))
                self.assertTrue(q(".brand").evaluate("el=>el.scrollWidth<=el.clientWidth+1"))
            expect(button).to_have_accessible_name(button.get_attribute('title'))
            expect(button.locator('span')).to_have_css('clip-path', 'inset(50%)')
            button.evaluate("el=>el.click()")
            self.assertEqual(page.evaluate("clicks"), [])
            button.locator("svg").click()
            self.assertEqual(page.evaluate("clicks"), [{}])
            page.evaluate("kestir.updateState('waiting')")
            expect(button).to_be_disabled()
            page.evaluate("kestir.updateState('available')")
            if width < 760:
                q("#close-sidebar").click()
            q("#message").fill("How can I move our ORION cron jobs to a queue with retries?")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            self.assertEqual(self.calls, [False])
            expected = core.initial_title("How can I move our ORION cron jobs to a queue with retries?")
            expect(q("#title")).to_have_text(expected)
            self.assertNotIn("chat-title", q("#thread").inner_text())
            if width < 760:
                q("#open-sidebar").click()
            expect(q("#chats .chat")).to_contain_text(expected)
            if folder := os.environ.get("KESTIR_UPDATE_QA"):
                page.evaluate("m=>theme(m)", "light" if width < 760 else "dark")
                page.screenshot(path=Path(folder)/f"update-{width}.png", animations="disabled")
            page.reload()
            expect(button).to_be_hidden()
            expect(q("#chats .chat")).to_contain_text(expected)

    def test_wide(self):
        self.check(1440)

    def test_compact(self):
        self.check(390)
