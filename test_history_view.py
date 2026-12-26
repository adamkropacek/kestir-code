"""History paging and archive navigation against synthetic conversations only."""

import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect

import test_browser
from import_history import import_history


class HistoryView(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_paged_history(self):
        with patch.object(test_browser, "QA", self.root), self.site(self.playwright.chromium, 1100, 730) as (page, server):
            messages = [{"text": f"Question {i}", "reply": f"**Answer {i}**", "created_at": 1700000000000 + i}
                        for i in range(123)]
            with server.chat.lock:
                import_history(server.chat.db, {"version": 1, "chats": [
                    {"id": "sample", "title": "Sample", "provider": "codex", "messages": messages}]})
            page.evaluate("kestir.reload()")
            q = page.locator
            requests = []
            page.on("request", lambda r: requests.append((r.method, urlsplit(r.url).path)))
            q("#chats .chat").click()
            turns = q("#thread .turn")
            expect(turns).to_have_count(40)
            expect(turns.first.locator(".prompt")).to_have_text("Question 83")
            expect(turns.last.locator(".reply")).to_have_text("Answer 122")
            expect(turns.last).to_be_in_viewport()
            self.assertEqual(page.evaluate("kestir.chat.messages.length"), 40)
            path = "/api/chats/" + page.evaluate("kestir.active")
            self.assertIn(("GET", path + "/page/40"), requests)
            self.assertEqual(page.evaluate("kestir.chat.earlier_count"), 83)
            for size in (80, 120, 123):
                q("#messages").evaluate("el => el.scrollTop = 0")
                anchor = turns.first.element_handle()
                before = anchor.bounding_box()["y"]
                q("#load-earlier").click()
                expect(turns).to_have_count(size)
                self.assertAlmostEqual(anchor.bounding_box()["y"], before, delta=1)
                if size == 80:
                    if q('#session-actions').is_hidden(): q('#session-options').click()
                    q("#edit-chat").click()
                    q("#edit-title").fill("Updated sample")
                    q("#edit-save").click()
                    expect(q("#title")).to_have_text("Updated sample")
                    self.assertIn(("POST", path + "/page/40"), requests)
                    expect(turns).to_have_count(size)
                    self.assertAlmostEqual(turns.nth(40).bounding_box()["y"], before, delta=1)
            expect(q("#load-earlier")).to_be_hidden()
            expect(turns.first.locator(".prompt")).to_have_text("Question 0")
            turns.nth(2).locator(".branch-here").click()
            expect(turns).to_have_count(3)
            expect(turns.last.locator(".reply")).to_have_text("Answer 2")
            self.assertIn(("POST", "/api/branch/page/40"), requests)
            self.assertNotIn(path, [url for _, url in requests])
            expect(q("#message")).to_be_focused()
            q("#chats [aria-current=false].chat").filter(has_text="Updated sample").first.click()
            expect(turns).to_have_count(40)

    @staticmethod
    def append_turns(server, start, end):
        with server.chat.lock, server.chat.db as db:
            db.execute("INSERT OR IGNORE INTO chats(id,title,provider,updated_at) VALUES ('sample','Sample','codex',1)")
            db.executemany("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                              VALUES (?,'sample',randomblob(32),?,0,?,'done',?)""",
                           [(f"turn-{i}", f"Question {i}", 1700000000000 + i, f"Answer {i}") for i in range(start, end)])
            db.execute("UPDATE chats SET updated_at=? WHERE id='sample'", (1700000000000+end,))

    def test_refresh_while_reading(self):
        with patch.object(test_browser, "QA", self.root), self.site(self.playwright.webkit, 1150, 770) as (page, server):
            self.append_turns(server, 0, 126)
            page.evaluate("kestir.reload()")
            q = page.locator
            row = q("#chats .chat").element_handle()
            row.click()
            turns = q("#thread .turn")
            expect(turns).to_have_count(40)
            q("#load-earlier").click()
            expect(turns).to_have_count(80)
            q("#messages").evaluate("el => el.scrollTop = 1000")
            anchor = turns.nth(6).element_handle()
            before = anchor.bounding_box()["y"]
            page.evaluate("kestir.reload()")
            self.assertTrue(row.evaluate("el=>el===document.querySelector('#chats .chat')"))
            self.append_turns(server, 126, 221)
            page.evaluate("kestir.reload()")
            expect(turns).to_have_count(175)
            ids = [f"turn-{i}" for i in range(46, 221)]
            self.assertEqual(turns.evaluate_all("els=>els.map(el=>el.dataset.requestId)"), ids)
            self.assertEqual(page.evaluate("kestir.chat.messages.map(m=>m.request_id)"), ids)
            self.assertEqual(page.evaluate("kestir.chat.earlier_count"), 46)
            self.assertAlmostEqual(anchor.bounding_box()["y"], before, delta=1)
            self.assertTrue(row.evaluate("el=>el===document.querySelector('#chats .chat')"))
            q("#load-earlier").click()
            expect(turns).to_have_count(215)
            expect(turns.first.locator(".prompt")).to_have_text("Question 6")

    def test_long_queue_and_unpaired_imports(self):
        with patch.object(test_browser, "QA", self.root), self.site(self.playwright.chromium, 1100, 730) as (page, server):
            self.append_turns(server, 0, 50)
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE turns SET status='imported',reply=NULL WHERE request_id='turn-0'")
                db.execute("UPDATE turns SET text='' WHERE request_id='turn-1'")
                db.execute("UPDATE turns SET status='queued',reply=NULL WHERE seq>2")
                db.execute("UPDATE turns SET status='running' WHERE request_id='turn-2'")
            page.evaluate("kestir.reload()")
            q = page.locator
            q("#chats .chat").click()
            expect(q("#thread .turn")).to_have_count(50)
            expect(q("#queue-count")).to_have_text("47 queued")
            expect(q("[data-request-id=turn-0]")).to_have_text("Question 0")
            expect(q("[data-request-id=turn-0] .byline, [data-request-id=turn-0] .queue-state")).to_have_count(0)
            expect(q("[data-request-id=turn-1] .user")).to_have_count(0)
            expect(q("[data-request-id=turn-1] .reply")).to_have_text("Answer 1")
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE turns SET status='done',reply='Completed' WHERE seq>2")
                db.execute("UPDATE chats SET updated_at=updated_at+1")
            page.evaluate("kestir.reload()")
            expect(q("[data-request-id=turn-2] .reply")).to_have_text("Completed")
            expect(q("#thread .queue-state")).to_have_count(0)
            expect(q("#queued")).to_be_hidden()
            self.assertEqual(self.calls, [])

    def test_archive_search_and_branches(self):
        with patch.object(test_browser, "QA", self.root), self.site(self.playwright.webkit, 390, 844) as (page, _):
            def row(cid, parent=None, archived=False):
                return dict(id=cid, title="Atlas "+cid, group="Test", parent_id=parent, archived=archived,
                            provider="codex", updated_at=1700000000000, status="done")

            rows = [row("root", archived=True), row("old", "root", True), row("current", "root"), row("new", "current")]
            page.route("**/api/chats", lambda route: route.fulfill(json={"chats": rows}))
            page.evaluate("kestir.reload()")
            q = page.locator
            q("#open-sidebar").click()
            expect(q("#archive-filter")).to_have_text("Archived (2)")
            expect(q("#chats .chat")).to_have_count(2)
            expect(q("[data-child] .chat")).to_contain_text("Atlas new")
            q("#toggle-search").click()
            q("#search").fill("atlas")
            expect(q("#chats .chat")).to_have_count(4)
            expect(q("[data-chat-id=old]")).to_contain_text("Archived")
            q("#archive-filter").click()
            expect(q("#chats .chat")).to_have_count(2)
            q("#search").fill("current")
            expect(q("#chats .empty")).to_have_text("No matches")
            q("#search").fill("")
            expect(q("[data-child] .chat")).to_contain_text("Atlas old")
            q("#chats .toggle").click()
            expect(q("#chats .chat")).to_have_count(1)
            q("#active-filter").click()
            expect(q("#chats .chat")).to_have_count(2)
            expect(q("[data-child] .chat")).to_contain_text("Atlas new")
            page.set_viewport_size({"width": 1080, "height": 720})
            page.evaluate("document.documentElement.style.setProperty('--side-width','240px')")
            self.assertTrue(q(".section").evaluate("el => el.scrollWidth <= el.clientWidth"))
