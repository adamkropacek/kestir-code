"""Large conversation trees in isolated desktop and paired-phone sessions."""

import time
import unittest

from playwright.sync_api import expect

import test_browser
import test_phone_launch


class SidebarWindow(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    phone = test_phone_launch.PhoneLaunch.phone
    paired = test_phone_launch.PhoneLaunch.paired

    def seed(self, store, count):
        now = int(time.time() * 1000)
        with store.lock, store.db as db:
            db.executemany("""INSERT INTO chats(id,title,updated_at,remote_enabled,provider,archived)
                VALUES (?,?,?,1,'codex',?)""",
                [(f"c{i}", f"Long project description · Sample conversation {i:04d}", now - 1000*i,
                  i == count) for i in range(count + 1)])

    def test_long_tree(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            self.seed(server.chat, 2000)
            q = page.locator
            page.evaluate("kestir.reload()")
            rows = q("#chats button.chat")
            expect(q("#chats .chat-gap")).to_be_attached()
            self.assertLess(rows.count(), 60)
            q(".chat[data-chat-id=c1]").drag_to(q(".chat[data-chat-id=c0]"))
            expect(q(".tree-row[data-child] .chat[data-chat-id=c1]")).to_be_attached()
            toggle = q(".tree-row:has(.chat[data-chat-id=c0]) .toggle")
            toggle.click()
            expect(q(".chat[data-chat-id=c1]")).to_have_count(0)
            toggle.click()
            expect(q(".chat[data-chat-id=c1]")).to_be_attached()
            q(".chat[data-chat-id=c0]").focus()
            q("#chats").evaluate("el=>el.scrollTop=el.scrollHeight")
            expect(q(".chat[data-chat-id=c1999]")).to_be_in_viewport()
            expect(q(".chat[data-chat-id=c0]")).to_be_focused()
            self.assertLess(rows.count(), 60)
            q("#archive-filter").press("Shift+Tab")
            expect(q(".chat[data-chat-id=c1999]")).to_be_focused()
            q(".chat[data-chat-id=c1999]").press("Shift+F10")
            expect(q("#group-dialog")).to_be_visible()
            page.keyboard.press("Escape")
            q("#archive-filter").click()
            expect(rows).to_have_count(1)
            q("#active-filter").click()
            expect(q(".chat[data-chat-id=c1999]")).to_be_in_viewport()
            q("#chats").evaluate("el=>el.scrollTop=0")
            expect(q(".chat[data-chat-id=c0]")).to_be_in_viewport()
            q("#archive-filter").press("Shift+Tab")
            expect(q(".chat[data-chat-id=c1999]")).to_be_focused()
            expect(q(".chat[data-chat-id=c1999]")).to_be_in_viewport()
            page.evaluate("chatList.scrollTop=0")
            q("#toggle-search").click()
            q("#search").fill("no such sample")
            expect(rows).to_have_count(0)
            q("#search").fill("conversation 1732")
            expect(rows).to_have_count(1)
            rows.first.click()
            expect(q("#title")).to_contain_text("1732")
            q("#toggle-search").click()
            page.evaluate("revealChatRow('c1732')")
            expect(q(".chat[data-chat-id=c1732]")).to_have_attribute("aria-current", "true")
            expect(q(".chat[data-chat-id=c1732]")).to_be_in_viewport()
            self.assertFalse(self.calls)

    def test_large_phone_drawer(self):
        with self.paired() as (phone, store):
            self.seed(store, 300)
            q = phone.locator
            phone.evaluate("kestir.reload()")
            q("#open-sidebar").tap()
            expect(q(".chat[data-chat-id=c0]")).to_be_in_viewport()
            self.assertLess(q("#chats .chat").count(), 60)
            for width, height in ((320, 568), (430, 932)):
                phone.set_viewport_size(dict(width=width, height=height))
                q("#chats").evaluate("el=>el.scrollTop=el.scrollHeight")
                expect(q(".chat[data-chat-id=c299]")).to_be_in_viewport()
                q("#chats").evaluate("el=>el.scrollTop=0")
                expect(q(".chat[data-chat-id=c0]")).to_be_in_viewport()
            q("#toggle-search").tap()
            q("#search").fill("conversation")
            q("#chats").evaluate("el=>el.scrollTop=el.scrollHeight")
            expect(q(".chat[data-chat-id=c300]")).to_be_in_viewport()
            self.assertLess(q("#chats .chat").count(), 60)
            q("#search").fill("conversation 0244")
            match = q(".chat[data-chat-id=c244]")
            expect(match).to_be_in_viewport()
            match.tap()
            expect(q("#sidebar")).to_be_hidden()
            q("#open-sidebar").tap()
            expect(match).to_have_attribute("aria-current", "true")
            self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()
