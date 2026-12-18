"""Temporary agent details in an isolated desktop shell, with synthetic turns only."""
from collections import OrderedDict
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import events
import test_browser
import test_history_view
import test_insights


class AgentPreview(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(events, "_AGENTS", OrderedDict()))
        self.enterContext(patch.object(test_browser, "QA", self.root))

    def seed(self, page, server):
        test_history_view.HistoryView.append_turns(server, 0, 68)
        now = test_insights.ts()
        with server.chat.lock, server.chat.db as db:
            db.execute("UPDATE chats SET title='Release review', updated_at=? WHERE id='sample'", (now,))
            db.execute("UPDATE turns SET created_at=?+seq WHERE chat_id='sample'", (now-240000,))
            db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('other','Design notes','codex',?)",
                       (now-5400000,))
            db.execute("""INSERT INTO chats(id,title,provider,updated_at,parent_id,is_subsession)
                          VALUES ('parallel','Review export','codex',?,'sample',1)""", (now-120000,))
            db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                          VALUES ('p','parallel',randomblob(32),'Parallel question',0,?,'done','Parallel answer')""",
                       (now-120000,))
        opts = dict(chat_id="sample", request_id="turn-1")
        test_insights.delegate(opts, "t1", "Navigation review", now-190000,
                               "Keyboard navigation passed on both layouts. The draft stayed in place "
                               "when switching between chats, and Escape returned to the original message.", now-25000)
        test_insights.delegate(opts, "t2", "Claude subagent", now-60000, "", now-10000)
        page.evaluate("kestir.reload()")
        page.evaluate("kestir.openChat('sample')")
        expect(page.locator("#title")).to_have_text("Release review")
        expect(page.locator(".sidebar-agent")).to_have_count(2)

    def proof(self, page, name):
        if folder := os.environ.get("KESTIR_AGENT_PROOF"):
            page.mouse.move(0, 0)
            page.screenshot(path=Path(folder) / (name+".png"), animations="disabled")

    def test_public_summary_arrives_while_open(self):
        with self.site(self.playwright.webkit, 1150, 770) as (page, _):
            q = page.locator
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_be_visible()
            opts = self.calls[0][-1]
            test_insights.delegate(opts, "t1", "Check navigation", test_insights.ts())
            q(".sidebar-agent").click()
            expect(q("#agent-preview")).to_contain_text("Results will appear here.")
            expect(q("#agent-preview .agent-context")).to_have_text(test_browser.PROMPT)
            expect(q(".sidebar-agent .session-dot[data-state=running]")).to_be_visible()
            clock = q(".sidebar-agent time[data-since]")
            expect(clock).to_be_visible()
            expect(clock).not_to_have_text(clock.inner_text(), timeout=3000)
            expect(q("#agent-preview")).not_to_contain_text("private delegation")
            events.progress(opts, dict(type="system", subtype="task_notification", tool_use_id="t1",
                                       status="completed", summary="Checks passed."))
            expect(q("#agent-preview")).to_contain_text("Checks passed.")
            expect(q(".sidebar-agent[aria-current=true] .session-dot[data-state=done]")).to_be_visible()
            expect(q(".sidebar-agent time[data-since]")).to_have_count(0)
            expect(q("#agent-preview time")).to_have_text(q(".sidebar-agent time").inner_text())
            page.keyboard.press("Escape")
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_be_visible()

    def test_sidebar_clock_stops_after_leaving_owner(self):
        with self.site(self.playwright.webkit, 1150, 770) as (page, _):
            q = page.locator
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_be_visible()
            opts = self.calls[0][-1]
            test_insights.delegate(opts, "t1", "Check navigation", test_insights.ts())
            expect(q(".sidebar-agent time[data-since]")).to_be_visible()
            page.evaluate("kestir.openChat(null)")
            events.progress(opts, dict(type="system", subtype="task_notification", tool_use_id="t1",
                                       status="completed", summary="Checks passed."))
            expect(q(".sidebar-agent .session-dot[data-state=done]")).to_be_visible(timeout=6500)
            expect(q(".sidebar-agent time[data-since]")).to_have_count(0)
            self.assertIsNone(page.evaluate("kestir.active"))
            q(".sidebar-agent").click()
            expect(q("#agent-preview")).to_contain_text("Checks passed.")
            page.keyboard.press("Escape")
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_be_visible()

    def test_sidebar_switch_draft_escape_and_original(self):
        with self.site(self.playwright.webkit, 1280, 790) as (page, server):
            self.seed(page, server)
            q = page.locator
            q("#message").fill("A draft in the owner chat")
            q(".sidebar-agent").first.click()
            expect(q("#agent-preview h2")).to_have_text("Navigation review")
            expect(q("#agent-preview")).to_contain_text("Keyboard navigation passed")
            expect(q("#agent-preview")).to_contain_text("Completed")
            expect(q("#agent-preview time")).to_have_text("2:45")
            expect(q(".sidebar-agent time").first).to_have_text("2:45")
            expect(q("#agent-preview")).not_to_contain_text("private delegation")
            expect(q("#agent-preview")).not_to_contain_text("Parallel answer")
            expect(q("#message")).to_be_hidden()
            self.proof(page, "agent-desktop")
            q(".agent-thread").press("Enter")
            page.evaluate("document.getElementById('composer').requestSubmit()")
            self.assertFalse(self.requests)
            q(".sidebar-agent").last.click()
            expect(q("#agent-preview h2")).to_have_text("Claude subagent 2")
            expect(q("#agent-preview")).to_contain_text("without a separate answer")
            page.keyboard.press("Escape")
            expect(q("#agent-preview")).to_have_count(0)
            expect(q("#message")).to_have_value("A draft in the owner chat")
            q(".sidebar-agent").first.click()
            q(".chat[data-chat-id=other]").click()
            expect(q("#agent-preview")).to_have_count(0)
            expect(q("#title")).to_have_text("Design notes")
            q(".sidebar-agent").first.click()
            expect(q("#agent-preview h2")).to_have_text("Navigation review")
            page.get_by_role("button", name="View original message").click()
            expect(q("#thread [data-request-id=turn-1]")).to_be_in_viewport()
            expect(q("#message")).to_have_value("A draft in the owner chat")
            q(".chat[data-chat-id=parallel]").click()
            expect(q("#thread")).to_contain_text("Parallel answer")
            self.assertFalse(self.requests)

    def test_narrow_back_and_native_escape(self):
        with self.site(self.playwright.chromium, 390, 750) as (page, server):
            self.seed(page, server)
            q = page.locator
            for native in (False, True):
                q("#open-sidebar").click()
                q(".sidebar-agent").first.click()
                expect(q("#scrim")).to_be_hidden()
                expect(q("#agent-preview")).to_be_visible()
                self.assertTrue(q(".agent-thread").evaluate("e => e.scrollWidth <= e.clientWidth"))
                if native:
                    page.evaluate("kestir.escape()")
                else:
                    self.proof(page, "agent-narrow")
                    page.get_by_role("button", name="Back to chat").click()
                expect(q("#agent-preview")).to_have_count(0)
                expect(q("#message")).to_be_visible()
            self.assertFalse(self.requests)

    def test_drag_agents_webkit(self):
        self.drag_agents(self.playwright.webkit)

    def test_codex_public_result_in_all_views(self):
        with self.site(self.playwright.webkit, 1360, 830) as (page, server):
            q=page.locator
            test_history_view.HistoryView.append_turns(server, 0, 1)
            now=test_insights.ts()
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE chats SET title='Desktop release', updated_at=?", (now,))
                db.execute("UPDATE turns SET text='Test the macOS upgrade and verify that the previous version can be restored.', created_at=?", (now-210000,))
            opts=dict(chat_id="sample", request_id="turn-0")
            from test_subagents import codex
            with patch.object(events.time,'time_ns',return_value=(now-150000)*1000000):
                events.progress(opts,codex("item.completed","spawn_agent",["child"]))
                events.progress(opts,{"type":"item.started","item":{"type":"sub_agent_activity","kind":"started",
                    "agent_thread_id":"child","agent_path":"/root/check_macos_installer"}})
            with patch.object(events.time,'time_ns',return_value=(now-30000)*1000000):
                events.progress(opts,codex("item.completed","wait_agent",["child"],
                    {"child":{"status":"completed","message":"**Upgrade verified.** The previous installation can be restored."}}))
            page.evaluate("theme('dark')")
            page.evaluate("kestir.reload()")
            page.evaluate("kestir.openChat('sample')")
            expect(q(".sidebar-agent")).to_contain_text("Check macOS installer")
            expect(q(".sidebar-agent time")).to_have_text("2:00")
            q('#show-agents').click()
            expect(q('.agent-card time')).to_have_text('2:00')
            q('.agent-card summary').click()
            page.get_by_role('button',name='View details').click()
            expect(q('.agent-answer')).to_contain_text('Upgrade verified.')
            expect(q('.agent-answer')).to_contain_text('installation can be restored')
            expect(q('.agent-times time')).to_have_text('2:00')
            self.proof(page,'agent-result')
            self.assertFalse(self.calls)

    def test_drag_agents_chromium(self):
        self.drag_agents(self.playwright.chromium)

    def drag_agents(self, engine):
        with self.site(engine, 1470, 900) as (page, server):
            self.seed(page, server)
            q = page.locator
            page.evaluate("theme('dark')")
            q('#message').fill('Main draft')
            q('#new-group').click()
            q('#group-name').fill('Reviews')
            q('#group-save').click()
            folder = q('.custom-group[data-group=Reviews]')
            expect(folder).to_be_visible()
            q('#show-agents').click()
            cards = q('.agent-card>summary')
            expect(cards).to_have_count(3)
            before = cards.evaluate_all('rows=>rows.map(r=>r.dataset.agentId)')
            cards.last.drag_to(cards.first, target_position=dict(x=40, y=4))
            expect(cards.first).to_have_attribute("data-agent-id", before[-1])
            q('#refresh-panel').click()
            expect(cards.first).to_have_attribute("data-agent-id", before[-1])
            live = cards.filter(has_text='Navigation review')
            agent = q('#chats .sidebar-agent').filter(has_text='Navigation review')
            live.drag_to(folder)
            expect(folder.locator('.group-count')).to_have_text('1')
            expect(agent).to_have_count(1)
            expect(agent).to_have_attribute('data-owner-id', 'sample')
            expect(q('#chats .custom-group + .sidebar-agent')).to_contain_text('Navigation review')
            parallel = q('.agent-card>summary[data-chat-id=parallel]')
            parallel.drag_to(folder)
            expect(folder.locator('.group-count')).to_have_text('2')
            self.assertEqual(server.chat.detail('parallel')['group'], 'Reviews')
            self.assertEqual(server.chat.detail('parallel')['parent_id'], 'sample')
            self.assertEqual(server.chat.detail('parallel')['messages'][0]['reply'], 'Parallel answer')
            chat_name = q('#chats .chat[data-chat-id=parallel] .truncate')
            self.assertAlmostEqual(agent.locator('.truncate').bounding_box()['x'],
                                   chat_name.bounding_box()['x'], delta=3)
            self.proof(page, engine.name+'-dragged')
            agent.drag_to(q('.chat[data-chat-id=other]'))
            expect(folder.locator('.group-count')).to_have_text('1')
            expect(q('.tree-row:has(.chat[data-chat-id=other]) + .sidebar-agent')).to_contain_text('Navigation review')
            agent.click()
            expect(q('#agent-preview')).to_contain_text('Keyboard navigation passed')
            page.get_by_role('button', name='Back to chat').click()
            expect(q('#message')).to_have_value('Main draft')
            self.assertEqual(page.evaluate('kestir.active'), 'sample')
            self.assertEqual(len(server.chat.list_chats()['chats']), 3)
            self.assertFalse(self.calls)

    def test_follow_live_steps_and_recover_with_parent_draft(self):
        import live_run
        from test_subagents import codex
        with self.site(self.playwright.chromium, 1350, 850) as (page, server):
            q = page.locator
            page.evaluate("theme('dark')")
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_be_visible()
            q("#message").fill("Keep this draft")
            opts = self.calls[0][-1]
            client = live_run.Codex(lambda frame: None, ("", None), dict(opts, live_input=None))
            client.thread, client.turn = "parent", "main"
            events.progress(opts, codex("item.completed", "spawn_agent", ["worker"]))
            def send(method, **params):
                client.event(dict(method=method, params=dict(threadId="worker", turnId="turn", **params)))
            send("thread/name/updated", threadName="Release notes")
            send("turn/started", turn={"id": "turn"})
            send("turn/plan/updated", plan=[dict(step="Check the release notes", status="completed"),
                                            dict(step="Test the links", status="inProgress")])
            send("item/completed", item=dict(type="agentMessage", id="a", phase="commentary",
                                             text="I found three links in the release notes. I will check each destination."))
            send("item/completed", item=dict(type="commandExecution", id="read",
                                             command="cat /work/docs/notes.md", exitCode=0, aggregatedOutput="one\ntwo\nthree"))
            q("#show-agents").click()
            expect(q(".agent-card")).to_contain_text("Read notes.md")
            q(".agent-card summary").click()
            page.get_by_role("button", name="Follow live").click()
            log = q("#agent-preview .agent-log")
            expect(log).to_contain_text("I found three links")
            expect(q("#agent-preview [data-step=in_progress]")).to_have_text("Test the links")
            send("item/started", item=dict(type="commandExecution", id="test", command="pytest test_links.py"))
            expect(log.locator("[data-state=running]")).to_contain_text("Run tests")
            self.assertTrue(page.evaluate("""() => document.querySelector('.sidebar-agent time').textContent ===
                                        document.querySelector('#agent-preview .agent-times time').textContent"""))
            self.proof(page, "agent-live")
            page.set_viewport_size(dict(width=375, height=760))
            self.assertTrue(q(".agent-thread").evaluate("e => e.scrollWidth <= e.clientWidth"))
            self.proof(page, "agent-live-narrow")
            page.set_viewport_size(dict(width=1350, height=850))
            url = "**/api/subagents/*/agent-*"
            page.route(url, lambda route: route.fulfill(status=503, json={"error":"Temporarily unavailable"}))
            expect(q("#agent-preview")).to_contain_text("Could not refresh activity.")
            expect(log).to_contain_text("Read")
            page.unroute(url)
            page.get_by_role("button", name="Retry", exact=True).click()
            expect(q("#agent-preview")).not_to_contain_text("Could not refresh activity.")
            send("item/completed", item=dict(type="commandExecution", id="test", exitCode=0, status="completed"))
            send("turn/plan/updated", plan=[dict(step=step, status="completed")
                                          for step in ("Check the release notes", "Test the links")])
            send("item/completed", item=dict(type="agentMessage", id="msg", phase="final_answer",
                                             text="**All three links work.** The release notes are ready."))
            send("turn/completed", turn={"id": "turn", "status": "completed", "items": []})
            expect(log.locator("[data-state=done]")).to_have_count(2)
            expect(q("#agent-preview .agent-answer strong")).to_have_text("All three links work.")
            expect(q("#agent-preview [data-step=completed]")).to_have_count(2)
            self.proof(page, "agent-finished")
            page.keyboard.press("Escape")
            expect(q("#message")).to_have_value("Keep this draft")
            expect(q("#thread")).not_to_contain_text("I found three links")
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_be_visible()
            events.forget_chat(opts["chat_id"], [opts["request_id"]])
            page.reload()
            page.evaluate("id=>kestir.openChat(id)", opts["chat_id"])
            q(".sidebar-agent").click()
            expect(log).to_contain_text("I found three links")
            expect(log.locator("[data-state=done]")).to_have_count(2)
            expect(q("#agent-preview .agent-answer strong")).to_have_text("All three links work.")
