"""A folded folder must keep a finished main chat until that reply is opened."""
import threading
import unittest
from playwright.sync_api import expect
import test_browser


class FolderFinish(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def test_finish_while_selected(self):
        self.check_finish(imported=False)

    def test_finish_before_imported_list_refresh(self):
        self.check_finish(imported=True)

    def check_finish(self, imported):
        release = threading.Event()
        def run(*args, **kwargs):
            if not release.wait(20):
                raise TimeoutError
            return "Finished."
        self.provider = run
        with self.site(self.playwright.chromium, 1360, 870) as (page, server):
            q = page.locator
            store = server.chat
            with store.lock, store.db as db:
                db.execute("""INSERT INTO chats(id,title,provider,updated_at,group_name,sidebar_parent)
                              VALUES ('main','Review the release','codex',1,'Studio',?)""", (None if imported else '',))
            folder = q('.custom-group[data-group="Studio"] .group')
            row = q('#chats .chat[data-chat-id=main]')
            try:
                store.submit(dict(request_id="first", chat_id="main", text="Check", provider="codex"))
                page.evaluate('kestir.reload()')
                expect(row.locator('.session-dot[data-state=running]')).to_be_visible()
                if not imported:
                    folder.click()
                row.click()
                expect(q('#thread [data-status=running]')).to_be_visible()
                expect(folder).to_have_attribute('aria-expanded', 'false')
            finally:
                release.set()
            expect(q('#thread .reply')).to_have_text('Finished.')
            page.evaluate("async()=>{await kestir.reload(true); window.dispatchEvent(new Event('focus')); await kestir.readVisibleReply()}")
            self.assertEqual(store.detail('main')['unread_request_id'],'first')
            expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
            expect(row.locator('time[data-since]')).to_have_count(0)
            folder.click()
            page.evaluate("kestir.readVisibleReply()")
            folder.click()
            expect(row).to_have_attribute('data-unread','')
            page.mouse.move(700,500)
            shot = 'unread-imported.png' if imported else 'unread-finished.png'
            q('#sidebar').screenshot(path=test_browser.QA/shot, animations='disabled')
            with page.expect_response('**/api/read'):
                row.click()
            expect(row).to_have_count(0)
            expect(folder).to_have_attribute('aria-expanded', 'false')
            self.assertIsNone(store.detail('main')['unread_request_id'])
            store.submit(dict(request_id="next", chat_id="main", text="Recheck", provider="codex"))
            with store.lock:
                self.assertTrue(store.lock.wait_for(lambda:not store.busy(),5))
            page.evaluate("kestir.reload(true)")
            expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
            self.assertEqual(store.detail('main')['unread_request_id'],'next')
            page.reload()
            expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
            if folder.get_attribute('aria-expanded')=='true':
                folder.click()
            with page.expect_response('**/api/read'):
                row.click()
            expect(row).to_have_count(1 if imported else 0)
            expect(q('#chats .chat[data-chat-id=main][data-unread]')).to_have_count(0)
            self.assertIsNone(store.detail('main')['unread_request_id'])

    def test_initially_folded_and_question(self):
        with self.site(self.playwright.chromium, 1360, 870) as (page, server):
            q=page.locator
            store=server.chat
            with store.lock, store.db as db:
                db.execute('''INSERT INTO chats(id,title,provider,updated_at,group_name,unread_request_id)
                            VALUES ('main','Review','codex',1,'Studio','answer')''')
                db.execute('''INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                            VALUES ('answer','main',randomblob(32),'Check',0,1,'done','Ready?')''')
            page.evaluate("kestir.reload()")
            folder=q('.custom-group[data-group="Studio"] .group')
            expect(folder).to_have_attribute('aria-expanded','false')
            row=q('.custom-group[data-group="Studio"] + .tree-row .chat[data-chat-id=main]')
            expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
            expect(q('#chats .chat[data-chat-id=main]')).to_have_count(1)
            row.click()
            expect(row).to_have_count(0)
            expect(folder).to_have_attribute('aria-expanded','false')
            self.assertIsNone(store.detail('main')['unread_request_id'])
