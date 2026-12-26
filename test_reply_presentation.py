"""Old receipts must never manufacture extra messages or suppress real errors."""
import json
import os
import time
import unittest

from playwright.sync_api import expect

import extensions
import test_browser
import test_phone_launch
import test_remote_ui


REASONS = (
    "operation_denied", "plan_open", "review_only", "pending_changes", "pending_tools",
    "late_tool_failed", "agent_open", "agent_no_result", "agent_failed", "awaiting_review",
    "promised_result", "missing_delivery", "missing_file", "server_unavailable", "check_error",
    "tools_unavailable", "open_unverified", "open_failed", "verification_failed",
    "verification_missing", "future_reason", None,
)


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "Browser unavailable")
class ReplyPresentation(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    phone = test_remote_ui.RemoteUI.phone
    paired = test_phone_launch.PhoneLaunch.paired
    guard_view = test_browser.BrowserTest.guard_view

    def exercise(self, page, chat, mobile):
        # Exercise old clients' payloads directly as well as today's history API.
        errors = page.evaluate("""reasons => {
          const problems=[];
          const base={text:'Check',created_at:Date.now(),request_id:'fixture',reply:'Answer saved.'};
          for (const status of ['incomplete','waiting']) for (const reason of reasons) {
            const m={...base,status,run_reason:reason,blocked_action:'delete'};
            if (location.protocol!=='https:') m.run_info={reason,phase:status,checks:{},controls:{checked:1,denied:1,last_denial:'delete'}};
            const turn=turnNode('codex',m);
            if (turn.querySelector('.queue-state,.past-run,.review-state,.resume-hint,.turn-error,.blocked-step') ||
                turn.querySelector('.reply')?.textContent!==base.reply || !turn.querySelector('.copy-reply'))
              problems.push([status,reason]);
          }
          for (const status of ['running','queued','stopped','interrupted']) {
            const turn=turnNode('codex',{...base,status,reply:null,error:status==='interrupted'?'Connection lost.':null});
            if (!turn.querySelector(status==='queued'?'.cancel-turn':status==='interrupted'?'.turn-error':'.queue-state'))
              problems.push([status]);
          }
          return problems;
        }""", REASONS)
        self.assertEqual(errors, [])
        now = int(time.time()*1000)
        history = [
            ("plan", "incomplete", "plan_open", "I updated the document.", None),
            ("tool", "incomplete", "pending_tools", "The export is ready.", None),
            ("blocked", "waiting", "operation_denied", "The retry worked.", None),
        ]
        with chat.lock, chat.db as db:
            db.execute("""INSERT INTO chats(id,title,provider,updated_at,remote_enabled,unread_request_id)
                          VALUES ('old','Report','codex',?,1,'blocked')""", (now,))
            for i,(rid,status,reason,reply,error) in enumerate(history):
                receipt = dict(v=1, phase=status, reason=reason, checks={})
                if reason == "operation_denied":
                    receipt["controls"] = dict(checked=1, denied=1, last_denial="delete")
                if rid == "tool":
                    receipt["checks"] = dict(late_tools=2, late_tool_failed=True)
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,error,run_record,finished_at)
                              VALUES (?,'old',randomblob(32),'Check the report',0,?,?,?,?,?,?)""",
                           (rid,now+i,status,reply,error,json.dumps(receipt),now+i))
        page.evaluate("kestir.reload()")
        q = page.locator
        if mobile:
            q("#open-sidebar").tap()
        row = q('.chat[data-chat-id=old]')
        expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
        row.tap() if mobile else row.click()
        expect(q("#thread .reply")).to_have_text([v[3] for v in history])
        expect(q("#thread .queue-state, #thread .past-run, #thread .review-state, #thread .resume-hint")).to_have_count(0)
        expect(q("#thread .copy-reply")).to_have_count(3)
        if mobile:
            q("#open-sidebar").tap()
        expect(row.locator('.session-dot')).to_be_hidden()
        if mobile:
            row.tap()
        self.guard_view(page)
        if not mobile:
            tool = q("#thread .turn").nth(1)
            expect(tool.locator(".run-checks")).to_be_hidden()
            tool.locator(".run-details").click()
            expect(tool.locator(".run-checks")).to_contain_text("A tool reported a failure after the reply.")
            tool.locator(".run-details").click()
            expect(tool.locator(".run-checks")).to_be_hidden()
            activity = extensions.activity(chat)
            self.assertEqual([e['label'] for e in activity['events'] if e.get('request_id') in {'plan','tool','blocked'}],
                             ['Reply received']*3)
        with chat.lock, chat.db as db:
            self.assertEqual([v[0] for v in db.execute("SELECT status FROM turns WHERE chat_id='old' ORDER BY seq")],
                             [v[1] for v in history])
            db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                          VALUES ('quote','old',randomblob(32),'Example',0,?,'done','Action blocked by KESTIR')""",(now+10,))
            db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,error)
                          VALUES ('failure','old',randomblob(32),'Try again',0,?,'error','Provider unavailable.')""",(now+11,))
        page.evaluate("() => {kestir.openChat(null); kestir.openChat('old')}")
        expect(q("#thread .reply").last).to_have_text("Action blocked by KESTIR")
        expect(q("#thread .turn-error")).to_contain_text("Provider unavailable.")
        q("#thread .turn-error .recover-prompt").click()
        expect(q("#message")).to_have_value("Try again")
        self.assertEqual(self.calls, [])

    def test_desktop(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            self.exercise(page, server.chat, False)

    def test_phone(self):
        with self.paired() as (page, chat):
            self.exercise(page, chat, True)
