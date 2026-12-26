"""Desktop update feedback follows the live queue and unsent drafts."""
import unittest
from playwright.sync_api import expect
import test_browser as b

class WaitNote(unittest.TestCase):
    setUpClass = classmethod(b.BrowserTest.setUpClass.__func__)
    setUp = b.BrowserTest.setUp
    site = b.BrowserTest.site
    provider = b.BrowserTest.provider

    def check_wait(self, width):
        with self.site(self.playwright.chromium, width, 834) as (page, server):
            q = page.locator
            if width < 760:
                q("#open-sidebar").click()
            note = q("#update-wait")
            expect(note).to_be_hidden()
            page.evaluate("kestir.updateState('waiting')")
            expect(note).to_be_visible()
            key = server.chat.submit(dict(request_id="wait_test", provider="codex", text=b.PROMPT))["chat_id"]
            page.evaluate("kestir.reload()")
            title = page.evaluate("id=>kestir.chats.find(c=>c.id===id).title", key)
            expect(note).to_contain_text(title)  # Windows still exposes its queue state.
            page.evaluate("kestir.updateState('available')")
            self.assertTrue(page.evaluate("kestir.readyForUpdate(true)"))
            page.evaluate("kestir.updateState('saving')")
            self.assertTrue(page.evaluate("kestir.readyForUpdate()"))
            expect(note).to_be_hidden()
            self.assertTrue(server.chat.busy())
            expect(q("#app-update")).to_be_disabled()
            self.assertTrue(note.evaluate("el=>el.scrollWidth<=el.clientWidth+1"))
            q("#sidebar").screenshot(path=b.QA / f"wait-{width}.png", animations="disabled")
            page.evaluate("id=>kestir.openChat(id)",key)
            q("#stop").click()
            self.assertTrue(self.cancelled.wait(3))
            page.evaluate("kestir.reload()")
            expect(note).not_to_contain_text(title)
            q("#file").set_input_files(dict(name="image.png", mimeType="image/png", buffer=b.PNG))
            expect(q(".shot")).to_have_count(1)
            page.evaluate("kestir.updateState('available')")
            if width < 760:
                q("#open-sidebar").click()
            self.assertFalse(page.evaluate("kestir.readyForUpdate(true)"))
            page.evaluate("kestir.reload()")
            expect(note).to_be_visible()
            if width < 760:
                q("#close-sidebar").click()
            page.evaluate("kestir.updateState('saving')")
            self.assertFalse(page.evaluate("kestir.readyForUpdate()"))
            self.assertTrue(note.text_content().strip())
            q(".shot button").first.click()
            self.assertTrue(page.evaluate("kestir.readyForUpdate()"))
            expect(note).to_be_hidden()
            page.evaluate("kestir.updateState('waiting');kestir.updateState('failed')")
            expect(note).to_be_hidden()
            expect(q("#app-update")).to_be_enabled()

    def test_compact(self):
        self.check_wait(390)

    def test_wide(self):
        self.check_wait(1440)
