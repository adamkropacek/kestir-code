"""Drag real sidebar rows in isolated WebKit and Chromium sessions."""
import os
import re
import time
import unittest
from pathlib import Path

from playwright.sync_api import expect

import test_browser


class GroupUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_closed_folder_shows_running_chats_only(self):
        with self.site(self.playwright.chromium, 1440, 900) as (page, server):
            q = page.locator
            now = int(time.time()*1000)
            rows = [('studio', 'Build the desktop app', None, ''),
                    ('branch', 'Review the sidebar', 'studio', None),
                    ('peer', 'Update the guide', None, ''),
                    ('child', 'Check the package', 'branch', None)]
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,parent_id,sidebar_parent,provider,updated_at,group_name)
                    VALUES (?,?,?,?,'codex',?,'Studio')""", [(*row, now-i) for i,row in enumerate(rows)])
                db.executemany("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,started_at)
                    VALUES (?,?,randomblob(32),'Check the release',0,?,?,?)""",
                    [(cid, cid, now-572000, state, now-570000 if state=='running' else None)
                     for cid,state in [('studio','running'), ('peer','queued'), ('branch','done')]])
            page.reload()
            folder = q('.custom-group[data-group="Studio"] .group')
            main = q('.chat[data-chat-id=studio]')
            branch = q('.chat[data-chat-id=branch]')
            expect(folder).to_have_attribute("aria-expanded", "true")
            expect(q("#chats .chat")).to_have_count(4)
            page.evaluate("""() => {
                theme('dark');
                kestir.setSidebarAgents('studio',[{id:'one',name:'Files',status:'running'},
                                                {id:'two',name:'Windows',status:'done'}]);
            }""")
            expect(q(".sidebar-agent")).to_have_count(2)
            folder.click()
            expect(folder).to_have_attribute("aria-expanded", "false")
            expect(q("#chats .chat")).to_have_count(1)
            expect(main.locator(".session-dot[data-state=running]")).to_be_visible()
            expect(main.locator("time[data-since]")).to_be_visible()
            expect(q(".sidebar-agent,.tree-row .toggle,.tree-row .child-count")).to_have_count(0)
            main.click()
            expect(q("#title")).to_have_text("Build the desktop app")
            expect(folder).to_have_attribute("aria-expanded", "false")
            page.mouse.move(800, 600)
            q('#sidebar').screenshot(path=test_browser.QA/'running-folder.png', animations='disabled')
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE turns SET status='running',started_at=? WHERE chat_id='branch'", (now,))
                db.execute("UPDATE chats SET updated_at=updated_at+1")
            page.evaluate("kestir.reload()")
            expect(q("#chats .chat")).to_have_count(2)
            expect(branch).to_be_visible()
            with server.chat.lock, server.chat.db as db:
                db.execute("UPDATE turns SET status='done',reply='Complete' WHERE status='running'")
                db.execute("UPDATE chats SET updated_at=updated_at+1")
            page.evaluate("kestir.reload()")
            expect(q("#chats .chat")).to_have_count(0)
            folder.click()
            expect(q("#chats .chat")).to_have_count(4)
            expect(branch).to_be_visible()

    def test_sidebar_webkit(self):
        self.check_sidebar(self.playwright.webkit)

    def test_sidebar_chromium(self):
        self.check_sidebar(self.playwright.chromium)

    def check_sidebar(self, engine):
        with self.site(engine, 1360, 960) as (page, server):
            q = page.locator
            now = int(time.time() * 1000)
            rows = [('plan', 'Plan the release', None, 0, 0),
                    ('copy', 'Draft the release notes', 'plan', 0, 0),
                    ('checks', 'Check the signed build', None, 1, 0),
                    ('docs', 'Update the documentation', None, 0, 0),
                    ('old', 'Previous release', None, 0, 1)]
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,parent_id,pinned,archived,provider,updated_at)
                    VALUES (?,?,?,?,?,'codex',?)""", [(*row, now-i*60000) for i, row in enumerate(rows)])
            page.reload()
            expect(q("#chats .chat")).to_have_count(4)
            page.evaluate("theme('dark')")
            plan = q('.chat[data-chat-id=plan]')
            copy = q('.chat[data-chat-id=copy]')
            checks = q('.chat[data-chat-id=checks]')
            docs = q('.chat[data-chat-id=docs]')
            group = q('.custom-group[data-group="Release"]')
            plan.click()
            expect(q('#title')).to_have_text('Plan the release')
            q('#new-group').click()
            q('#group-name').fill('Release')
            q('#group-name').press('Enter')
            expect(group.locator('.group-count')).to_have_text('0')
            q('#new-group').click()
            q('#group-name').fill('Archive review')
            q('#group-save').click()
            expect(q('.custom-group')).to_have_count(2)
            plan.drag_to(group)
            expect(group.locator('.group-count')).to_have_text('2')
            expect(q('#chats .chat')).to_have_count(4)
            q('#edit-chat').click()
            expect(q('#edit-group')).to_have_value('Release')
            expect(q('#known-groups option')).to_have_count(2)
            q('#edit-cancel').click()
            q('.tree-row:has(.chat[data-chat-id=plan]) .toggle').click()
            expect(copy).to_have_count(0)
            checks.drag_to(plan)
            expect(group.locator('.group-count')).to_have_text('3')
            expect(copy).to_have_count(1)
            expect(q('#chats .list-heading')).to_have_count(0)
            docs.drag_to(checks)
            expect(group.locator('.group-count')).to_have_text('4')
            expect(q('#chats .tree-row[data-child]')).to_have_count(4)
            self.assertEqual(plan.evaluate("el=>el.parentElement.style.getPropertyValue('--indent')"), "15px")
            self.assertEqual(docs.evaluate("el=>el.parentElement.style.getPropertyValue('--indent')"), "45px")
            page.mouse.move(900, 600)
            if output := os.environ.get('KESTIR_GROUP_QA'):
                page.screenshot(path=Path(output)/f'{engine.name}-groups.png', animations='disabled')
            plan.drag_to(docs)
            expect(q('#chats .chat')).to_have_count(4)
            self.assertIsNone(server.chat.detail('plan')['parent_id'])
            self.assertEqual(server.chat.detail('plan')['sidebar_parent'], '')
            group.locator('button.group').click()
            expect(q('#chats .chat')).to_have_count(0)
            q('#toggle-search').click()
            q('#search').fill('check the signed')
            expect(q('#chats .chat')).to_have_count(1)
            expect(checks).not_to_have_attribute('draggable', 'true')
            q('#toggle-search').click()
            group.locator('button.group').click()
            expect(q('#chats .chat')).to_have_count(4)
            copy.drag_to(q('#conversation-heading'))
            expect(group.locator('.group-count')).to_have_text('3')
            self.assertEqual(server.chat.detail('copy')['parent_id'], 'plan')
            self.assertEqual(server.chat.detail('copy')['sidebar_parent'], '')
            self.assertEqual(server.chat.detail('copy')['group'], '')
            copy.press('Shift+F10')
            expect(q('#group-dialog')).to_be_visible()
            q('#group-destination').select_option('c:checks')
            q('#group-save').click()
            expect(group.locator('.group-count')).to_have_text('4')
            group.locator('.icon').click()
            q('#group-name').fill('Launch')
            q('#group-save').click()
            launch = q('.custom-group[data-group="Launch"]')
            expect(launch.locator('.group-count')).to_have_text('4')
            page.reload()
            expect(launch.locator('.group-count')).to_have_text('4')
            expect(q('#chats .chat')).to_have_count(4)
            launch.locator('.icon').click()
            q('#group-remove').click()
            expect(launch).to_have_count(0)
            expect(q('#chats .chat')).to_have_count(4)
            expect(q('#chats .tree-row[data-child]')).to_have_count(3)
            self.assertEqual(server.chat.detail('docs')['sidebar_parent'], 'checks')
            self.assertEqual(server.chat.detail('copy')['parent_id'], 'plan')
            self.assertEqual(server.chat.detail('copy')['sidebar_parent'], 'checks')
            expect(q('.custom-group .group-count')).to_have_text('0')
            q('#archive-filter').click()
            expect(q('#chats .chat')).to_have_count(1)
            expect(q('#chats .chat[draggable=true], #chats .custom-group')).to_have_count(0)
            expect(q('#new-group')).to_be_hidden()
            self.assertEqual(self.calls, [])

    def test_move_running_chat_without_restarting_it(self):
        with self.site(self.playwright.webkit, 1320, 900) as (page, server):
            q = page.locator
            q('#message').fill(test_browser.PROMPT)
            q('#message').press('Enter')
            expect(q('#thread [data-status=running]')).to_have_count(1)
            row = q('#chats .chat')
            expect(row).to_have_count(1)
            cid = row.get_attribute('data-chat-id')
            before = server.chat.detail(cid)
            q('#new-group').click()
            q('#group-name').fill('  Release   review  ')
            q('#group-save').click()
            folder = q('.custom-group[data-group="Release review"]')
            expect(folder).to_be_visible()
            row.drag_to(q(".group-empty"))
            expect(folder.locator('.group-count')).to_have_text('1')
            after = server.chat.detail(cid)
            self.assertEqual(after['group'], 'Release review')
            for field in ('active_request_id', 'status', 'permission', 'workspace_id', 'machine', 'parent_id', 'messages'):
                self.assertEqual(before[field], after[field], field)
            self.assertEqual(len(self.calls), 1)
            self.assertFalse(self.cancelled.is_set())
            q('#stop').click()
            expect(q('#thread [data-status=stopped]')).to_have_count(1)

    def test_paired_phone_has_no_desktop_group_actions(self):
        from test_remote_sessions import isolated
        from test_remote_ui import RemoteUI

        with isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server):
            with server.chat.lock, server.chat.db as db:
                db.execute("""INSERT INTO chats(id,title,provider,updated_at,remote_enabled)
                              VALUES ('sample','Shared chat','codex',?,1)""", (int(time.time() * 1000),))
            mac.reload()
            mac.locator('#show-more').click()
            mac.on('dialog', lambda dialog: dialog.accept())
            mac.get_by_role('button', name='Start Remote Sessions').click()
            expect(mac.locator('#phone-code')).to_be_visible()
            phone = RemoteUI.phone(self, mac, server)
            try:
                phone.locator('#code').fill(mac.locator('#phone-code').inner_text())
                phone.locator('#connect').click()
                expect(phone.locator('#match')).to_be_visible()
                mac.get_by_role('button', name='Approve phone').click()
                expect(phone.locator('#message')).to_be_visible()
                phone.locator('#open-sidebar').click()
                expect(phone.locator('#chats .chat')).to_have_count(1)
                expect(phone.locator('#chats .chat[draggable=true]')).to_have_count(0)
                expect(phone.locator('#new-group')).to_be_hidden()
            finally:
                phone.context.close()

    def test_parallel_from_closed_group_webkit(self):
        self.check_parallel(self.playwright.webkit, pinned=False)

    def test_parallel_from_closed_pins_chromium(self):
        self.check_parallel(self.playwright.chromium, pinned=True)

    def check_parallel(self, engine, *, pinned):
        from test_history_view import HistoryView
        with self.site(engine, 1400, 900) as (page, server):
            q = page.locator
            HistoryView.append_turns(server, 0, 1)
            server.chat.edit('sample', {'title': 'Plan the release', 'group': 'Release', 'pinned': pinned})
            server.chat.branch({'chat_id': 'sample'})
            page.reload()
            page.evaluate("theme('dark')")
            parent = q('#chats .chat[data-chat-id=sample]')
            parent.click()
            expect(q('#thread')).to_contain_text('Question 0')
            q('.tree-row:has(.chat[data-chat-id=sample]) .toggle').click()
            header = q('.list-heading .group' if pinned else '.custom-group .group')
            header.click()
            expect(parent).to_have_count(0)
            q('#show-agents').click()
            q('#new-subsession').click()
            q('#message').fill('Review the signed build')
            q('#message').press('Enter')
            child = q('#chats .chat[data-subsession]')
            expect(child).to_be_visible()
            expect(header).to_have_attribute('aria-expanded', 'true')
            expect(parent).to_have_attribute('aria-current', 'true')
            expect(child).to_have_attribute('draggable', 'true')
            expect(q('#chats .tree-row:has(.chat[data-chat-id=sample]) + [data-child] .chat')).to_contain_text('Review the signed build')
            cid = child.get_attribute('data-chat-id')
            q('#message').fill('Keep this parent draft')
            child.click()
            expect(q('#thread .reply')).to_contain_text('Check the essentials')
            expect(q('#thread')).not_to_contain_text('Question 0')
            expect(q('#message')).to_have_value('')
            q('#message').fill('Separate child draft')
            if output := os.environ.get('KESTIR_GROUP_QA'):
                page.screenshot(path=Path(output)/f'{engine.name}-parallel.png', animations='disabled')
            q('#relatives [data-relation=parent]').click()
            expect(q('#message')).to_have_value('Keep this parent draft')
            expect(q('#thread')).to_contain_text('Question 0')
            q('#relatives [data-relation=parallel]').click()
            expect(q('#message')).to_have_value('Separate child draft')
            # Draft text is restored before the selected chat finishes loading.
            expect(q('#send')).to_be_enabled()
            q('#message').press('Enter')
            expect(q('#thread .reply')).to_have_count(2)
            self.assertEqual(self.requests[-1]['chat_id'], cid)
            self.assertEqual(len(server.chat.detail('sample')['messages']), 1)
            child.drag_to(q('#conversation-heading'))
            expect(q('#chats [data-child] .chat[data-subsession]')).to_have_count(0)
            self.assertEqual(server.chat.detail(cid)['sidebar_parent'], '')
            self.assertEqual(server.chat.detail(cid)['parent_id'], 'sample')
            q('#relatives [data-relation=parent]').click()
            expect(q('#message')).to_have_value('Keep this parent draft')

    def test_temporary_agent_rows_are_scoped_and_draggable(self):
        from collections import OrderedDict
        from unittest.mock import patch
        import events
        from test_insights import delegate, ts
        with patch.object(events, '_AGENTS', OrderedDict()), self.site(self.playwright.webkit, 1360, 900) as (page, server):
            q = page.locator
            q('#message').fill(test_browser.PROMPT)
            with patch('core.now', return_value=ts()-23000):
                q('#message').press('Enter')
                expect(q('#thread [data-status=running]')).to_be_visible()
            owner = page.evaluate('kestir.active')
            with server.chat.lock:
                # The worker reports elapsed monotonic time alongside the DB clock.
                server.chat.executing[owner].started -= 23
            options = self.calls[0][-1]
            delegate(options, 'audit', 'Review navigation', ts()-10000)
            delegate(options, 'package', 'Check the package', ts()-9000, 'Package verified.', ts()-1000)
            expect(q('#chats .sidebar-agent')).to_have_count(2)
            page.evaluate("""async id => {
              const rows=(await kestir.api('subagents/'+id)).agents;
              kestir.setSidebarAgents(id,rows.concat(rows,[{id:'ignore',chat_id:'another',name:'Duplicate'}]));
              document.addEventListener('kestir:inspectagent',e=>window.inspected=e.detail,{once:true});
            }""", owner)
            agents=q('#chats .sidebar-agent')
            expect(agents).to_have_count(2)
            expect(agents.first).to_have_attribute('data-owner-id',owner)
            expect(agents.first).to_have_attribute('draggable','true')
            expect(q('#chats')).not_to_contain_text('private delegation')
            expect(q('#chats .chat')).to_have_count(1)
            if output := os.environ.get('KESTIR_GROUP_QA'):
                page.evaluate("theme('dark')")
                expect(q('#header-agents')).to_contain_text('1 running')
                expect(q('#header-agents')).to_contain_text('1 done')
                expect(q('#thread')).to_contain_text('Subagents')
                expect(q('.run-clock')).to_have_text(re.compile(r'0:[23][0-9]'))
                page.screenshot(path=Path(output)/'webkit-delegated.png', animations='disabled')
            q('#toggle-search').click()
            q('#search').fill('release')
            expect(agents).to_have_count(0)
            q('#toggle-search').click()
            expect(agents).to_have_count(2)
            agent_id=agents.first.get_attribute('data-agent-id')
            agents.first.click()
            self.assertEqual(page.evaluate('window.inspected'), {'chatId':owner,'agentId':agent_id})
            expect(q('#agent-preview')).to_contain_text('Review navigation')
            page.evaluate('kestir.escape()')
            expect(q('#agent-preview')).to_have_count(0)
            agents.last.click()
            expect(q('#agent-preview')).to_contain_text('Package verified.')
            expect(q('#agent-preview')).not_to_contain_text('private delegation')
            page.get_by_role('button', name='Back to chat').click()
            expect(q('#thread [data-status=running]')).to_be_visible()
            server.chat.stop({'request_id':options['request_id']})
