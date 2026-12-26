"""Counts in the desktop chat header, using the local API and synthetic provider events."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import events
import test_browser
import test_history_view
import test_insights
import test_subagents


class AgentCounts(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def setUp(self):
        test_insights.Insights.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))

    def test_webkit(self):
        self.check_header(self.playwright.webkit)

    def test_chromium(self):
        self.check_header(self.playwright.chromium)

    def check_header(self, engine):
        with self.site(engine, 1440, 820) as (page, server):
            q = page.locator
            head = q("header #header-agents")
            totals = head.locator(".agent-total")

            def proof(name):
                if folder := os.environ.get("KESTIR_COUNTS_PROOF"):
                    page.screenshot(path=Path(folder) / f"{engine.name}-{name}.png", animations="disabled")

            def check_visible():
                if q('#session-actions').is_hidden():
                    q('#session-options').click()
                # textContent alone would pass even with one of the counts hidden by a media rule.
                for label in totals.all():
                    expect(label).to_be_visible()
                self.assertTrue(head.evaluate("""button => {
                    const box = button.getBoundingClientRect(), header = button.closest('header');
                    const title = document.querySelector('#title').getBoundingClientRect();
                    return title.width > 0 && title.bottom <= box.top && header.scrollWidth <= header.clientWidth + 1 &&
                        Array.from(button.children).every(child => {
                            const b = child.getBoundingClientRect();
                            return b.left >= box.left && b.right <= box.right && b.top >= box.top && b.bottom <= box.bottom;
                        });
                }"""), page.viewport_size)

            test_history_view.HistoryView.append_turns(server, 0, 1)
            now = test_insights.ts()
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE chats SET title='Review the interface and prepare the next release', updated_at=? WHERE id='sample'", (now,))
                db.execute("UPDATE turns SET created_at=? WHERE request_id='turn-0'", (now-30000,))
                db.execute("""INSERT INTO chats(id,title,provider,updated_at,parent_id,is_subsession)
                              VALUES ('child','Review the export','codex',?,'sample',1),
                                     ('sibling','Another branch','codex',?,'sample',0)""", (now, now))
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                              VALUES ('one','child',randomblob(32),'Export',0,?,'done','OK'),
                                     ('two','sibling',randomblob(32),'Test',0,?,'done','OK')""", (now, now))
            previous = dict(chat_id="sample", request_id="turn-0")
            for i in range(9):
                test_insights.delegate(previous, f"id-{i}", f"Review {i+1}", now-20000, "OK", now-8000)
            page.evaluate("kestir.reload()")
            page.evaluate("kestir.openChat('sample')")
            page.evaluate("document.documentElement.dataset.theme='dark'")
            expect(totals).to_have_text(["10 done"])
            expect(head.locator(".bloom path")).to_have_count(8)
            expect(head.locator(".live")).to_have_count(0)
            check_visible()
            proof("done")
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_be_visible()
            opts = self.calls[0][-1]
            try:
                events.progress(opts, test_subagents.codex("item.completed", "spawn_agent", ["agent-a"]))
                test_insights.delegate(opts, "t1", "Check navigation", now)
                test_insights.delegate(opts, "t2", "Check links", now-1000, "", now, "failed")
                test_insights.delegate(opts, "t3", "Check files", now-1000, "", now, "stopped")
                test_insights.delegate(previous, "t4", "Unconfirmed", now-5000)
                with server.chat.lock, server.chat.db as db:
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status)
                                  VALUES ('three','child',randomblob(32),'Next',0,?,'queued')""", (now,))
                page.evaluate("kestir.reload()")
                expect(totals).to_have_text(["2 running", "9 done"])
                check_visible()
                expect(head).to_have_accessible_name("Subagents · 2 running · 9 done · 1 queued · 1 failed · 1 stopped · 1 unknown")
                expect(head.locator(".live")).to_have_count(1)
                proof("both")
                head.click()
                expect(q("#panel-heading")).to_have_text("Subagents")
                expect(q("[data-group=running] .agent-card")).to_have_count(2)
                expect(q("[data-group=done] .agent-card")).to_have_count(9)
                for width in (1440, 1061, 951):
                    page.set_viewport_size(dict(width=width, height=800))
                    check_visible()
                proof("split")
                q("#close-panel").click()
                page.evaluate("document.documentElement.dataset.theme='light'")
                for width in (768, 540, 501, 480, 390, 320):
                    page.set_viewport_size(dict(width=width, height=800))
                    check_visible()
                proof("narrow")
                events.progress(opts, test_subagents.codex("item.completed", "wait", ["agent-a"], {"agent-a": "completed"}))
                expect(totals).to_have_text(["1 running", "10 done"])
                check_visible()
                page.evaluate("kestir.openChat('sibling')")
                expect(totals).to_have_count(0)
                expect(head).to_be_hidden()
                page.set_viewport_size(dict(width=1440, height=800))
                expect(head).to_have_accessible_name("Subagents")
            finally:
                server.chat.stop(dict(request_id=opts["request_id"]))
