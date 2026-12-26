"""Old failed attempts must not litter the latest batch or lose their saved activity."""
import json
import time
import unittest

from playwright.sync_api import expect

import test_browser
import test_phone_launch
import test_remote_ui


class PriorRuns(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    paired = test_phone_launch.PhoneLaunch.paired
    phone = test_remote_ui.RemoteUI.phone

    def seed(self, chat):
        now = int(time.time()*1000)
        with chat.lock, chat.db as db:
            db.execute("""INSERT INTO chats(id,title,provider,updated_at,unread_request_id,remote_enabled)
                          VALUES ('sample','Website redesign','claude',?,'try3',1)""", (now,))
            for i in range(1,4):
                stamp = now - (4-i)*1200000
                rid = 'try'+str(i)
                receipt = dict(v=1, phase="incomplete", checks={}, reason="agent_open", agent_results=5)
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,
                              run_record,options,started_at,finished_at) VALUES (?,'sample',randomblob(32),'Review',0,?,
                              'incomplete','Five agents started.',?,'{"permission":"read-only"}',?,?)""",
                           (rid,stamp,json.dumps(receipt),stamp,stamp+3000))
                for j,name in enumerate(('Dawn','Morning','Connections','Proof','Changes')):
                    aid = f'agent-{i:08d}{j:08d}'
                    db.execute("""INSERT INTO agent_results VALUES (?,?,?,'unknown',?,NULL,'','')""",
                               (aid, rid, name if i==3 else 'Previous '+name, stamp+j))
                    db.execute("INSERT INTO agent_activity VALUES (?,?)",
                               (aid, json.dumps(dict(entries=[dict(note="Saved step "+str(i))]))))

    def verify_rows(self, page):
        q = page.locator
        expect(q('.sidebar-agent')).to_have_count(3)
        expect(q('.sidebar-agent time')).to_have_text(['Unknown']*3)
        expect(q('.sidebar-agent .session-dot:visible')).to_have_count(0)
        expect(q('.sidebar-agent-more')).to_have_text('Show 2 more agents')
        q('.sidebar-agent-more').click()
        expect(q('.sidebar-agent')).to_have_count(5)
        expect(q('#chats')).not_to_contain_text('Previous')
        self.assertTrue(q('.sidebar-agent').evaluate_all('rows=>rows.every(r=>r.scrollWidth<=r.clientWidth+1)'))

    def test_sidebar_and_saved_reports(self):
        with self.site(self.playwright.chromium, 1320, 850) as (page, server):
            self.seed(server.chat)
            page.emulate_media(color_scheme="dark")
            page.reload()
            q=page.locator
            row=q('.chat[data-chat-id=sample]')
            expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
            row.click()
            expect(row.locator('.session-dot')).to_be_hidden()
            expect(q('.turn').last.locator('.queue-state')).to_have_count(0)
            self.verify_rows(page)
            q('#sidebar').screenshot(path=test_browser.QA/'agent-list.png')
            q('.sidebar-agent').first.click()
            expect(q('#agent-preview')).to_contain_text('No separate answer was saved')
            expect(q('#agent-preview')).to_contain_text('Saved step 3')
            page.keyboard.press('Escape')
            q('#header-agents').click()
            expect(q('.agent-card[data-state=unknown]')).to_have_count(15)
            old=q('.agent-card').filter(has_text='Previous Dawn').first
            old.locator('summary').click()
            old.get_by_role('button',name='View details').click()
            expect(q('#agent-preview')).to_contain_text('Saved step 2')
            self.assertFalse(self.calls)
            self.assertEqual(server.chat.db.execute("SELECT status FROM turns WHERE request_id='try3'").fetchone()[0],'incomplete')

    def test_phone_history(self):
        with self.paired() as (page, chat):
            self.seed(chat)
            page.evaluate("kestir.reload()")
            page.locator('#open-sidebar').tap()
            self.verify_rows(page)
            rows=page.evaluate("async()=> (await kestir.api('phone-agents')).agents")
            self.assertEqual(len(rows),5)
            self.assertTrue(all(set(r)=={'id','name','status','created_at','finished_at','chat_id'} for r in rows))
            page.locator('#sidebar').screenshot(path=test_browser.QA/'agent-phone.png')
            page.locator('.sidebar-agent').first.tap()
            expect(page.locator('.turn').last.locator('.queue-state')).to_have_count(0)
            page.locator('#open-sidebar').tap()
            expect(page.locator('.chat[data-chat-id=sample] .session-dot')).to_be_hidden()
            self.assertEqual(chat.detail('sample')['unread_request_id'], 'try3')
            self.assertFalse(self.calls)
