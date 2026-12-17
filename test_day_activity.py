"""Calendar grouping follows work across midnight without a reload or a new message."""
import unittest
from playwright.sync_api import expect
import test_browser


class DayActivity(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_midnight_webkit(self):
        self.check_midnight(self.playwright.webkit, 1240)

    def test_midnight_chromium_small_window(self):
        self.check_midnight(self.playwright.chromium, 390)

    def check_midnight(self, engine, width):
        with self.site(engine, width, 850) as (page, server):
            midnight = page.evaluate("new Date(2026, 11, 18).getTime()")
            page.clock.set_fixed_time((midnight - 1000) / 1000)
            rows = [('older', None, 'done'), ('root', None, 'done'),
                    ('child', 'root', 'running'), ('active', None, 'running')]
            with server.chat.lock, server.chat.db as db:
                for i, (name, parent, status) in enumerate(rows):
                    start = midnight - (i+1) * 60000
                    db.execute("""INSERT INTO chats(id,title,provider,updated_at,parent_id)
                        VALUES (?,?,'codex',?,?)""", (name, name.title(), start, parent))
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,
                        started_at,finished_at,options) VALUES (?,?,randomblob(32),'Work',0,?,?,?,?,'{"machine":"mac"}')""",
                               (name, name, start, status, start, start + 3000 if status == 'done' else None))
            page.evaluate("kestir.reload()")
            headings = page.locator('#chats .day')
            expect(headings).to_have_text(['Today'])

            def section(chat):
                return page.locator('.chat[data-chat-id=' + chat + ']').first.evaluate("""button => {
                    let row = button.closest('.tree-row');
                    while (row && !row.matches('.day')) row = row.previousElementSibling;
                    return row?.textContent;
                }""")

            page.clock.set_fixed_time((midnight + 1000) / 1000)
            # The normal background refresh must notice the calendar change on its own.
            expect(headings).to_have_text(['Today', 'Yesterday'], timeout=6000)
            self.assertEqual(section('active'), 'Today')
            self.assertEqual(section('root'), 'Today')
            self.assertEqual(section('older'), 'Yesterday')
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE turns SET status='done',finished_at=? WHERE status='running'", (midnight + 500,))
                db.execute("UPDATE chats SET updated_at=?,title='Renamed' WHERE id='older'", (midnight + 900,))
            page.evaluate("kestir.reload()")
            self.assertEqual(section('active'), 'Today')
            self.assertEqual(section('root'), 'Today')
            self.assertEqual(section('older'), 'Yesterday')
            page.clock.set_fixed_time((midnight + 86401000) / 1000)
            page.evaluate("kestir.reload()")
            expect(headings).to_have_text(['Yesterday', '2 days ago'])
