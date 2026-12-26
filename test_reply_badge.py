"""An incomplete reply can be read without rewriting the outcome."""
import time
import unittest

from playwright.sync_api import expect
import test_browser


class ReplyBadge(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    setUp = test_browser.BrowserTest.setUp

    def test_desktop(self):
        self.check_badges(1320)

    def test_narrow(self):
        self.check_badges(390)

    def check_badges(self, width):
        with self.site(self.playwright.chromium, width, 812) as (page, server):
            now = int(time.time() * 1000)
            with server.chat.lock, server.chat.db as db:
                for key, state, reply in (("partial", "incomplete", "Partial answer"), ("failed", "error", None)):
                    db.execute("INSERT INTO chats(id,title,provider,updated_at,unread_request_id) VALUES (?,?,?,?,?)",
                               (key, key, "codex", now, key if reply else None))
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,error)
                                  VALUES (?,?,randomblob(32),'Check',0,?,?,?,?)""",
                               (key, key, now, state, reply, None if reply else "No reply"))
            page.reload()
            q = page.locator
            if width < 700:
                q("#open-sidebar").click()
            partial = q(".chat[data-chat-id=partial]")
            failed = q(".chat[data-chat-id=failed] .session-dot[data-state=error]")
            expect(partial.locator(".session-dot[data-state=done]")).to_be_visible()
            expect(failed).to_be_visible()
            partial.click()
            expect(q("#thread .turn .reply")).to_contain_text("Partial answer")
            expect(q(".chat[data-chat-id=partial][data-unread]")).to_have_count(0)
            self.assertIsNone(server.chat.detail("partial")["unread_request_id"])
            self.assertEqual(server.chat.db.execute("SELECT status FROM turns WHERE request_id='partial'").fetchone()[0], "incomplete")
            page.reload()
            if width < 700:
                q("#open-sidebar").click()
            expect(partial).to_be_visible()
            expect(partial.locator(".session-dot")).to_be_hidden()
            expect(failed).to_be_visible()
