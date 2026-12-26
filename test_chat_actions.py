"""Desktop conversation actions. The provider and storage belong to each test."""
import os
from pathlib import Path
import time
import unittest

from playwright.sync_api import expect

import test_browser


class ChatActions(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def snapshot(self, page, name):
        if output := os.environ.get('KESTIR_ACTIONS_QA'):
            page.screenshot(path=Path(output) / (name+'.png'), animations='disabled')

    def test_actions_webkit(self):
        self.check_actions(self.playwright.webkit)

    def test_actions_chromium(self):
        self.check_actions(self.playwright.chromium)

    def test_title_webkit(self):
        self.check_title(self.playwright.webkit)

    def test_title_chromium(self):
        self.check_title(self.playwright.chromium)

    def check_title(self, engine):
        with self.site(engine, 1280, 800) as (page, server):
            q = page.locator
            now = int(time.time()*1000)
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,provider,updated_at,parent_id,is_subsession)
                                  VALUES (?,?,'codex',?,?,?)""",
                               [('project','Sample app - updates',now-60000,None,0),
                                ('review','Review titles',now-120000,'project',1)])
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                              VALUES ('question','project',randomblob(32),?,0,?,'done',?)""",
                           ('How do I rename the current chat?',now-60000,
                            'Click the **chat title** at the top or the pencil next to it. '
                            'Enter a new title and press Enter.'))
            page.evaluate("kestir.reload()")
            page.evaluate("theme('dark')")
            parent = q('.chat[data-chat-id="project"]')
            child = q('.chat[data-chat-id="review"]')
            parent.click()
            field = q('#title-input')
            expect(q('#rename-title')).to_be_enabled()
            expect(q('#session-options svg')).to_be_visible()
            page.mouse.move(640, 380)
            self.snapshot(page, engine.name+'-title')
            q('#message').fill('Keep this draft')
            q('#title').click()
            q('#rename-title').click()
            expect(field).to_be_focused()
            self.assertTrue(field.evaluate('el=>el.selectionStart===0 && el.selectionEnd===el.value.length'))
            self.assertFalse(page.evaluate('kestir.readyForUpdate()'))
            field.fill('   ')
            field.press('Enter')
            expect(q('#title-error')).to_be_visible()
            field.fill('Sample app - renaming chats')
            expect(q('#title-error')).to_be_hidden()
            page.evaluate('loadChat()')
            expect(field).to_have_value('Sample app - renaming chats')
            self.snapshot(page, engine.name+'-editing')
            field.press('Enter')
            expect(q('#title')).to_have_text('Sample app - renaming chats')
            expect(parent).to_contain_text('Sample app - renaming chats')
            expect(q('#relatives [aria-current=true]')).to_contain_text('Sample app - renaming chats')
            expect(q('#message')).to_have_value('Keep this draft')
            expect(q('#session-options')).to_be_focused()
            q('#session-options').click()
            q('#rename-title').press('Enter')
            field.fill('Do not save')
            field.press('Escape')
            expect(q('#title')).to_be_visible()
            q('#session-options').click()
            q('#rename-title svg').click()
            field.fill('Do not copy to another chat')
            child.click()
            expect(field).to_be_hidden()
            expect(q('#title')).to_have_text('Review titles')
            page.set_viewport_size(dict(width=460,height=660))
            page.evaluate("theme('light')")
            q('#title').click()
            q('#rename-title').click()
            field.fill('Check a narrow screen')
            self.assertGreater(field.bounding_box()['width'], 180)
            self.snapshot(page, engine.name+'-editing-narrow')
            q('#title-cancel').click()
            q('#title').click()
            q('#rename-title').click()
            expect(field).to_have_value('Review titles')
            field.fill('  Check on Mac  ')
            page.route('**/api/chats/review/page/*', lambda route: route.fulfill(
                status=409, json={'error':'Please retry'}), times=1)
            q('#title-save').click()
            expect(q('#title-error')).to_have_text('Please retry')
            expect(field).to_have_value('  Check on Mac  ')
            q('#title-save').click()
            expect(q('#title')).to_have_text('Check on Mac')
            page.set_viewport_size(dict(width=1280,height=800))
            page.reload()
            expect(child).to_contain_text('Check on Mac')
            parent.click()
            expect(q('#title')).to_have_text('Sample app - renaming chats')
            expect(q('#message')).to_have_value('Keep this draft')
            self.assertEqual(self.calls, [])

    def check_actions(self, engine):
        with self.site(engine, 1400, 900) as (page, server):
            q = page.locator
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,provider,updated_at,parent_id,is_subsession)
                                  VALUES (?,?,'codex',?,?,?)""",
                               [(key,title,int(time.time()*1000)-i*60000,parent,int(bool(parent)))
                                for i,(key,title,parent) in enumerate([
                                    ('plan','Release planning',None), ('report','Review the signed build','plan'),
                                    ('notes','Prepare the release notes',None)])])
            page.reload()
            expect(q('#chats .chat')).to_have_count(3)

            def chat(cid):
                return q(f'.chat[data-chat-id="{cid}"]')

            def row(cid):
                return q(f'.tree-row:has(.chat[data-chat-id="{cid}"])')

            def menu(cid):
                chat(cid).hover()
                more=row(cid).locator('.row-more')
                expect(more).to_be_visible()
                expect(row(cid).locator('.row-pin')).to_be_visible()
                more.click()
                expect(q('#chat-row-menu')).to_be_visible()

            chat('plan').click()
            expect(q('#title')).to_have_text('Release planning')
            page.evaluate("theme('light')")
            self.assertNotEqual(chat('plan').evaluate('el=>getComputedStyle(el).backgroundColor'),
                                q('#sidebar').evaluate('el=>getComputedStyle(el).backgroundColor'))
            q('#message').fill('Keep the parent draft')
            menu('report')
            expect(q('#chat-rename')).to_be_focused()
            self.snapshot(page,engine.name+'-menu-light')
            page.keyboard.press('Escape')
            expect(q('#chat-row-menu')).to_be_hidden()
            expect(row('report').locator('.row-more')).to_be_focused()
            page.keyboard.press('Enter')
            q('#chat-rename').click()
            q('#chat-action-title').fill('   ')
            q('#chat-action-confirm').click()
            expect(q('#chat-action-title')).to_be_focused()
            expect(q('#chat-action-error')).to_contain_text('Spaces')
            q('#chat-action-title').fill('QA - Review the signature')
            q('#chat-action-title').press('Enter')
            expect(chat('report')).to_contain_text('QA - Review the signature')
            expect(q('#title')).to_have_text('Release planning')
            expect(q('#message')).to_have_value('Keep the parent draft')
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q('#edit-chat').click()
            q('#edit-title').fill('  ')
            q('#edit-save').click()
            expect(q('#edit-title')).to_be_focused()
            expect(q('#edit-error')).to_contain_text('Spaces')
            q('#edit-cancel').click()
            page.evaluate("theme('dark')")
            menu('notes')
            self.snapshot(page,engine.name+'-menu-dark')
            q('#chat-archive').click()
            expect(chat('notes')).to_have_count(0)
            expect(q('#archive-filter')).to_have_text('Archived (1)')
            q('#archive-filter').click()
            menu('notes')
            expect(q('#chat-archive')).to_have_text('Restore')
            q('#chat-archive').click()
            expect(q('#archive-filter')).to_be_hidden()
            expect(chat('notes')).to_have_count(1)
            expect(q('#title')).to_have_text('Release planning')
            chat('report').click()
            expect(q('#title')).to_have_text('QA - Review the signature')
            q('#message').fill('Discard only this draft')
            menu('report')
            q('#chat-delete').click()
            expect(q('#chat-action-caption')).to_contain_text('QA - Review the signature')
            expect(q('#chat-action-cancel')).to_be_focused()
            self.snapshot(page,engine.name+'-delete')
            q('#chat-action-cancel').click()
            expect(q('#message')).to_have_value('Discard only this draft')
            menu('report')
            q('#chat-delete').click()
            q('#chat-action-confirm').click()
            expect(q('#chat-action-dialog')).to_be_hidden()
            expect(q('#title')).to_have_text('Release planning')
            expect(q('#message')).to_have_value('Keep the parent draft')
            expect(chat('report')).to_have_count(0)
            self.assertTrue(page.evaluate("!drafts.has('report') && !sessionStorage.getItem('kestir.draft.report')"))
            menu('notes')
            q('#chat-delete').click()
            q('#chat-action-confirm').click()
            expect(chat('notes')).to_have_count(0)
            expect(q('#title')).to_have_text('Release planning')
            page.evaluate('kestir.flushDrafts()')
            page.reload()
            expect(q('#chats .chat')).to_have_count(1)
            chat('plan').click()
            expect(q('#message')).to_have_value('Keep the parent draft')
            menu('plan')
            q('#chat-delete').click()
            q('#chat-action-confirm').click()
            expect(q('#chats .chat')).to_have_count(0)
            expect(q('#message')).to_have_value('')
            self.assertIsNone(page.evaluate('kestir.active'))
            self.assertEqual(self.calls, [])

    def test_running_chat_narrow_and_keyboard(self):
        with self.site(self.playwright.webkit, 1120, 740) as (page, _):
            q=page.locator
            page.evaluate("document.documentElement.style.setProperty('--side-width','240px')")
            q('#message').fill(test_browser.PROMPT)
            q('#message').press('Enter')
            expect(q('#thread [data-status=running]')).to_be_visible()
            row=q('#chats .chat')
            q('#title').click()
            q('#rename-title').click()
            q('#title-input').fill('Review in progress')
            q('#title-input').press('Enter')
            expect(row).to_contain_text('Review in progress')
            expect(q('#thread [data-status=running]')).to_be_visible()
            self.assertEqual(len(self.calls), 1)
            row.focus()
            page.keyboard.press('Tab')
            expect(q('.row-pin')).to_be_focused()
            page.keyboard.press('Tab')
            expect(q('.row-more')).to_be_focused()
            page.keyboard.press('Enter')
            expect(q('#chat-delete')).to_be_disabled()
            expect(q('#chat-action-info')).to_contain_text('Stop')
            self.assertTrue(q('.tree-row').evaluate("""el=>{
                const rect=sel=>el.querySelector(sel).getBoundingClientRect();
                return rect('time').right<=rect('.row-pin').left &&
                       rect('.row-pin').right<=rect('.row-more').left &&
                       rect('.row-more').right<=el.getBoundingClientRect().right;
            }"""))
            self.snapshot(page,'webkit-busy-narrow')
            q('#message').click()
            expect(q('#chat-row-menu')).to_be_hidden()
            q('#stop').click()
            expect(q('#thread [data-status=stopped]')).to_be_visible()

    def open_delete_with_draft(self, page, server):
        from test_history_view import HistoryView
        q=page.locator
        HistoryView.append_turns(server, 0, 1)
        page.reload()
        q('#chats .chat').click()
        expect(q('#thread')).to_contain_text('Question 0')
        q('#message').fill('Do not lose this draft')
        q('#chats .chat').hover()
        q('.row-more').click()
        q('#chat-delete').click()

    def test_lost_delete_confirmation(self):
        for lose_check in (False, True):
            with self.subTest(lose_check=lose_check), self.site(self.playwright.chromium, 1280, 800) as (page, server):
                q=page.locator
                self.open_delete_with_draft(page, server)
                writes=[]
                def drop_confirmation(route):
                    response=route.fetch()
                    writes.append(response.status)
                    response.dispose()
                    route.abort('failed')
                page.route('**/api/sidebar',drop_confirmation)
                if lose_check:
                    page.route('**/api/chats/sample/page/*',lambda route:route.fulfill(
                        status=500,json={'error':'Check unavailable'}),times=1)
                q('#chat-action-confirm').click()
                if lose_check:
                    expect(q('#chat-action-error')).to_contain_text('Could not confirm deletion')
                    expect(q('#message')).to_have_value('Do not lose this draft')
                    self.assertTrue(page.evaluate("drafts.has('sample') && !!sessionStorage.getItem('kestir.draft.sample')"))
                    page.evaluate('kestir.reload()')
                    expect(q('#chats .chat')).to_have_count(0)
                    q('#chat-action-confirm').click()
                expect(q('#chat-action-dialog')).to_be_hidden()
                self.assertEqual(writes,[200])
                self.assertEqual(server.chat.list_chats()['chats'],[])
                self.assertIsNone(page.evaluate('kestir.active'))
                expect(q('#thread')).to_be_empty()
                expect(q('#message')).to_have_value('')
                self.assertTrue(page.evaluate("!drafts.has('sample') && !sessionStorage.getItem('kestir.draft.sample')"))

    def test_refused_delete_preserves_draft_and_selection(self):
        with self.site(self.playwright.chromium, 1280, 800) as (page, server):
            q=page.locator
            self.open_delete_with_draft(page, server)
            page.route('**/api/sidebar',lambda route:route.abort('failed'),times=1)
            q('#chat-action-confirm').click()
            expect(q('#chat-action-error')).to_contain_text('Could not confirm deletion')
            expect(q('#message')).to_have_value('Do not lose this draft')
            page.route('**/api/sidebar',lambda route:route.fulfill(status=409,json={
                'error':'A task has just started. Stop it first.'}),times=1)
            q('#chat-action-confirm').click()
            expect(q('#chat-action-error')).to_contain_text('Stop it first.')
            expect(q('#chat-action-confirm')).to_be_enabled()
            q('#chat-action-cancel').click()
            expect(q('#message')).to_have_value('Do not lose this draft')
            expect(q('#chats .chat')).to_have_attribute('aria-current','true')
            self.assertEqual(len(server.chat.detail('sample')['messages']),1)
