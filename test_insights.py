"""Desktop-only Analytics and Subagents against a private, synthetic loopback server."""
from collections import OrderedDict, deque
from datetime import datetime, timedelta
import json
import threading
import time
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import core
import events
import extensions
import live_run
import test_browser
import test_history_view


def ts(days=0):
    return int((datetime.now() - timedelta(days=days)).timestamp()*1000)


def seed(server, full=False):
    titles = ["Review the app interface", "Prepare the next release", "Update the sign-in form",
              "Export the campaign report", "Test mobile navigation", "Compare results"]
    rows = []
    for day in range(30 if full else 2):
        for i in range(([16,10,12,7,0,9,13,16,4,0,5,8,2,11,14,0,3,6,9,12,16,10,4,8,0,9,10,5,6,3][day]
                        if full else 3)):
            c=(i*3+day%5+i//2)%len(titles) if full else i%2
            provider='codex' if (day+i*3)%7 < 4 else 'claude'
            status='error' if (day+i)%13==0 else 'stopped' if (day+i)%19==0 else 'done'
            rows.append((f'row-{day}-{i}',f'chat{c}',ts(day)-i,provider,status))
    with server.chat.lock, server.chat.db as db:
        db.executemany("INSERT INTO chats(id,title,provider,updated_at) VALUES (?,?,'codex',?)",
                       [(f'chat{i}',title,ts(i)) for i,title in enumerate(titles)])
        db.executemany("""INSERT INTO turns(request_id,chat_id,created_at,turn_provider,status,has_image,digest,text,reply)
                       VALUES (?,?,?,?,?,0,randomblob(32),'private prompt','private response')""", list(reversed(rows)))
    return rows


def delegate(options, tid, name, start, summary=None, end=None, status='completed'):
    def send(at, record):
        with patch.object(events.time,'time_ns',return_value=at*1_000_000):
            events.progress(options,record)
    send(start,dict(type="assistant",message={"content":[dict(type="tool_use",name="Agent",id=tid,
         input=dict(name=name,prompt="private delegation",run_in_background=True))]}))
    if end:
        send(end,dict(type="system",subtype="task_notification",tool_use_id=tid,status=status,summary=summary))


class Insights(unittest.TestCase):
    setUpClass=classmethod(test_browser.BrowserTest.setUpClass.__func__)
    site=test_browser.BrowserTest.site
    provider=test_browser.BrowserTest.provider
    append_turns=staticmethod(test_history_view.HistoryView.append_turns)

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(events, '_AGENTS', OrderedDict()))
        self.enterContext(patch.object(events, '_ACTIONS', deque(maxlen=150)))

    def test_analytics_excludes_branch_history_including_nested_branches(self):
        with self.site(self.playwright.chromium,1360,820) as (p,server):
            self.append_turns(server,0,3)
            chat=server.chat
            first=chat.branch(dict(chat_id="sample",request_id="turn-1"))["id"]
            with chat.lock,chat.db as db:
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,turn_provider)
                           VALUES('real',?,randomblob(32),'Question 1',0,1700000000001,'done','Answer 1','claude')""",(first,))
            chat.branch(dict(chat_id=first,request_id="real"))
            view=extensions.activity(chat)
            self.assertEqual(view["stats"],dict(total=4,completed=4,errors=0,codex=3,claude=1))
            self.assertCountEqual([e["request_id"] for e in view["events"]],['real','turn-0','turn-1','turn-2'])
            report=p.evaluate("kestir.api('analytics')")
            self.assertEqual(sum(r["total"] for r in report["days"]),4)
            self.assertNotIn("Question 1",json.dumps(report))
            self.assertNotIn("Answer 1",json.dumps(report))
            self.assertEqual(self.calls,[])

    def test_graph_filters_live_updates_and_draft(self):
        with self.site(self.playwright.webkit,1440,840) as (p,server):
            q=p.locator
            q('#message').fill('Unfinished draft')
            q('#footer-analytics').click()
            expect(q('#main')).to_be_hidden()
            expect(q('#panel-content')).to_contain_text('No messages yet')
            seed(server)
            p.evaluate('kestir.reload()')
            expect(q('.metric-meta strong')).to_have_text('6')
            expect(q('.bucket')).to_have_count(30)
            p.evaluate("document.documentElement.dataset.theme='light'")
            q('[data-metric="range-7"]').click()
            bg='el=>getComputedStyle(el).backgroundColor'
            self.assertNotEqual(q('.metric-range').evaluate(bg),q('.metric-range [aria-pressed=true]').evaluate(bg))
            expect(q('.bucket')).to_have_count(7)
            q('.bucket').last.click()
            expect(q('.metric-chat')).to_have_count(2)
            expect(q('.metric-chat small')).to_have_text(['2 messages','1 message'])
            q('.bucket').first.click()
            expect(q('.metric-chat')).to_have_count(0)
            q('.metric-selection button').click()
            expect(q('.metric-chat')).to_have_count(2)
            q('#close-panel').click()
            expect(q('#message')).to_have_value('Unfinished draft')
            q('#show-more').click()
            q('#panel-content').get_by_role('button',name='Analytics',exact=True).click()
            expect(q('.metric-meta strong')).to_have_text('6')
            q('.metric-chat').first.click()
            expect(q('#title')).to_have_text('Review the app interface')
            expect(q('#extra-panel')).to_be_hidden()
            self.assertFalse(self.calls)

    def test_subagents_live_selection_and_no_leaks(self):
        with self.site(self.playwright.webkit,1440,840) as (p,server):
            q=p.locator
            q('#message').fill(test_browser.PROMPT)
            q('#message').press('Enter')
            expect(q('#thread [data-status=running]')).to_be_visible()
            opts=self.calls[0][-1]
            q('#show-agents').click()
            expect(q('#panel-content')).to_contain_text('No subagents')
            t=ts()
            delegate(opts,'t1','Inspect',t-20000)
            delegate(opts,'t2','Package',t-19000,'The package is ready.',t-5000)
            expect(q('[data-group=running] h3')).to_have_text('Active · 1')
            expect(q('[data-group=done] h3')).to_have_text('Done · 1')
            expect(q('#header-agents .agent-total')).to_have_text(['1 running','1 done'])
            expect(q('#panel-content')).not_to_contain_text('private delegation')
            q('[data-group=running] summary').click()
            expect(q('details.agent-card[open]')).to_have_count(1)
            events.progress(opts,dict(type="system",subtype="task_notification",tool_use_id="t1",
                                      status="failed",summary="The check failed."))
            expect(q('[data-group=error] details[open]')).to_have_count(1)
            expect(q('#show-agents')).not_to_have_attribute('data-active','1')
            q('#close-sidebar').click()
            q('#expand-agents').click()
            expect(q('#main')).to_be_hidden()
            self.assertEqual(q('#extra-panel').bounding_box()['width'],1440)
            q('#expand-agents').click()
            expect(q('#main')).to_be_visible()
            q('#open-sidebar').click()
            q('#agent-branches').click()
            expect(q('#panel-content')).to_contain_text('No conversation branches')
            q('#agent-branches').click()
            self.append_turns(server,0,1)
            p.evaluate("kestir.reload()")
            q('[data-chat-id=sample]').click()
            expect(q('#panel-content')).to_contain_text('No subagents')
            expect(q('.agent-card')).to_have_count(0)
            self.assertNotIn("Inspect",json.dumps(p.evaluate("kestir.api('activity')")))
            q('#close-panel').click()
            p.evaluate("id=>kestir.openChat(id)",opts["chat_id"])
            q('#stop').click()
            expect(q('#thread [data-status=stopped]')).to_be_visible()

    def test_activity_opens_the_exact_turn_and_releases_overlay(self):
        with self.site(self.playwright.chromium,1120,790) as (p,server):
            q=p.locator
            self.append_turns(server,0,45)
            p.evaluate('kestir.reload()')
            q('#footer-settings').click()
            q('#show-activity').click()
            q('[data-kind=done]').last.click()
            expect(q('[data-request-id=turn-0]')).to_be_in_viewport()
            expect(q('#extra-panel')).to_be_hidden()
            q('#message').fill('Draft')
            q('#send').click(trial=True)
            p.set_viewport_size(dict(width=460,height=800))
            q('#open-sidebar').click()
            q('#footer-settings').click()
            q('#show-activity').click()
            q('#open-sidebar').click()
            expect(q('#extra-panel')).to_be_hidden()
            q('#footer-analytics').click()
            q('[data-metric="range-0"]').click()
            expect(q('.metric-meta strong')).to_have_text('45')
            p.keyboard.press('Escape')
            expect(q('#message')).to_have_value('Draft')
            self.assertFalse(self.calls)

    def test_agent_header_and_graph_on_narrow_windows(self):
        with self.site(self.playwright.webkit,390,844) as (p,server):
            q=p.locator
            seed(server,True)
            p.evaluate('kestir.reload()')
            delegate(dict(chat_id='chat0',request_id='row-0-0'),'t1','Review',ts()-60000,'Done.',ts()-1000)
            p.evaluate("kestir.openChat('chat0')")
            q('#session-options').click()
            expect(q('#header-agents.has-agents')).to_be_visible()
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q('#header-agents').click()
            expect(q('.agent-card')).to_have_count(1)
            expect(q('#extra-panel')).to_have_css('width','390px')
            q('#close-panel').click()
            q('#open-sidebar').click()
            q('#footer-analytics').click()
            expect(q('.metric-plot')).to_be_visible()
            for width in (320,390,768,1061,1250,1440):
                p.set_viewport_size(dict(width=width,height=820))
                self.assertLessEqual(q('#panel-content').evaluate('e=>e.scrollWidth-e.clientWidth'),1)
            q('#close-panel').click()
            self.assertFalse(self.calls)


class Parallel(unittest.TestCase):
    setUpClass=classmethod(test_browser.BrowserTest.setUpClass.__func__)
    site=test_browser.BrowserTest.site
    setUp=Insights.setUp

    def provider(self,model,text,history,image,cancel,*,options):
        self.calls.append([text,history,options])
        if text in ('Parent task','Independent task'):
            cancel.wait(25)
        return 'Independent reply'

    def test_explicit_delivery_preserves_parent_and_normal_enter(self):
        with self.site(self.playwright.webkit,1380,830) as (p,server):
            q=p.locator
            q('#message').fill('Parent task')
            q('#message').press('Enter')
            expect(q('#thread [data-status=running]')).to_be_visible()
            parent=p.evaluate('kestir.active')
            try:
                q('#message').fill('Independent task')
                q('#send-parallel').click()
                expect(q('header #header-agents')).to_contain_text('1 running')
                self.assertEqual(p.evaluate('kestir.active'),parent)
                self.assertEqual([x[0] for x in self.calls],['Parent task','Independent task'])
                child=self.calls[1][2]['chat_id']
                self.assertNotEqual(parent,child)
                self.assertEqual(self.calls[1][1],[])
                for key in ('workspace_id','permission','model','effort','machine'):
                    self.assertEqual(self.calls[0][2].get(key),self.calls[1][2].get(key))
                resend=self.requests[1]
                self.assertEqual(resend['delivery'],'parallel')
                self.assertEqual(server.chat.submit(resend)['chat_id'],child)
                with self.assertRaises(core.Problem):
                    server.chat.submit(dict(resend,delivery='queue'))
                self.assertEqual(len(server.chat.list_chats()['chats']),2)
                self.assertEqual(len(server.chat.executing),2)
                if q('#session-actions').is_hidden(): q('#session-options').click()
                q('#header-agents').click()
                expect(q('[data-group="running"] summary')).to_contain_text('Independent task')
                q('[data-group="running"] summary').click()
                q('#panel-content').get_by_role('button',name='Open sub-session').click()
                expect(q('#title')).to_contain_text('Independent task')
                expect(q('#thread')).not_to_contain_text('Parent task')
                q('#stop').click()
                expect(q('#thread [data-status=stopped]')).to_be_visible()
                p.evaluate("id=>kestir.openChat(id)",parent)
                expect(q('#thread [data-status=running]')).to_be_visible()
                expect(q('#header-agents')).to_contain_text('stopped')
                q('#message').fill('Added to parent')
                q('#message').press('Enter')
                expect(q('#queue-count')).to_have_text('1 queued')
                self.assertEqual(self.requests[-1]['chat_id'],parent)
                self.assertNotIn('delivery',self.requests[-1])
            finally:
                for _,_,opts in list(self.calls):
                    server.chat.stop(dict(request_id=opts['request_id']))

    def test_plus_cancel_then_start_from_idle_chat(self):
        with self.site(self.playwright.chromium,1360,820) as (p,server):
            q=p.locator
            test_history_view.HistoryView.append_turns(server,0,1)
            p.evaluate('kestir.reload()')
            p.evaluate("kestir.openChat('sample')")
            q('#message').fill('Check the release')
            q('#show-agents').click()
            q('#new-subsession').click()
            expect(q('#parallel-mode')).to_be_visible()
            expect(q('#message')).to_have_value('Check the release')
            q('#parallel-cancel').click()
            expect(q('#parallel-mode')).to_be_hidden()
            self.assertFalse(self.calls)
            q('#show-agents').click()
            q('#new-subsession').click()
            q('#message').press('Enter')
            expect(q('#header-agents')).to_contain_text('1 done')
            self.assertEqual(p.evaluate('kestir.active'),'sample')
            self.assertEqual(self.calls[0][1],[])
            self.assertEqual(len(server.chat.detail('sample')['messages']),1)
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q('#header-agents').click()
            expect(q('.agent-card')).to_contain_text('Independent reply')
            self.assertEqual(len(self.calls),1)
            server.chat.sidebar(dict(action='delete',chat_id=self.calls[0][2]['chat_id']))
            p.evaluate('kestir.reload()')
            expect(q('#header-agents .agent-total')).to_have_count(0)
            expect(q('.agent-card')).to_have_count(0)

    def test_enter_while_parallel_receipt_is_in_flight_targets_parent(self):
        with self.site(self.playwright.webkit,1360,820) as (p,server):
            q=p.locator
            q('#message').fill('Parent task')
            q('#message').press('Enter')
            expect(q('#thread [data-status=running]')).to_be_visible()
            parent=p.evaluate('kestir.active')
            # Keep the child acknowledgement in flight while sending the next prompt.
            p.evaluate("""() => {
                const original=window.fetch;
                const gate=new Promise(resolve=>window.releaseChild=resolve);
                window.fetch=async (...args)=>{
                    const response=await original(...args);
                    if (response.url.endsWith('/api/messages') &&
                        JSON.parse(args[1].body).delivery==='parallel') {
                        document.body.dataset.receivedChild='true';
                        await gate;
                    }
                    return response;
                };
            }""")
            try:
                q('#message').fill('Independent task')
                q('#send-parallel').click()
                expect(q('body')).to_have_attribute('data-received-child','true',timeout=4000)
                q('#message').fill('More instructions')
                q('#message').press('Enter')
                self.assertEqual(len(self.requests),2)
                p.evaluate('window.releaseChild()')
                expect(q('#queue-count')).to_have_text('1 queued')
                self.assertEqual([r['text'] for r in self.requests],
                                 ['Parent task','Independent task','More instructions'])
                self.assertEqual(self.requests[-1]['chat_id'],parent)
                self.assertNotIn('delivery',self.requests[-1])
                self.assertEqual(len(server.chat.list_chats()['chats']),2)
                self.assertEqual(p.evaluate('kestir.active'),parent)
            finally:
                for _,_,opts in list(self.calls):
                    server.chat.stop(dict(request_id=opts['request_id']))
