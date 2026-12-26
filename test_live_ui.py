"""Headless end-to-end rendering and follow-up delivery, with public synthetic events."""
import threading
import time
import unittest

from playwright.sync_api import expect

import events
import test_browser


class LiveUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append((model, text, history, image, dict(options)))
        if not self.release.wait(24):
            raise TimeoutError("test run took too long")
        return ("**Sign-in is limited to five attempts per minute.** On the sixth attempt the server returns "
                "HTTP 429 with a `Retry-After` header indicating how many seconds to wait.\n\n"
                "All 12 tests passed, including restored access after a minute.")

    provider.live_input = True

    def test_followups_and_visual_progress(self):
        directory = test_browser.QA / 'local-119'
        directory.mkdir(exist_ok=True, parents=True)
        self.release = threading.Event()
        with self.site(self.playwright.webkit, 1340, 864) as (p,server):
            q = p.locator
            try:
                now = int(time.time()*1000)
                with server.chat.lock, server.chat.db as db:
                    db.executemany("""INSERT INTO chats(id,title,provider,updated_at,pinned,pin_rank,source_seen,source_machine)
                                    VALUES (?,?, 'codex',?,?,?,?,?)""",
                        [(f'demo{n}', title, now-3000*(n+1), n<2, n, now-3000*(n+1), device) for n,(title,device) in enumerate(
                        [('Deployment overview', 'cloud'), ('Task list', 'mac'), ('Mobile tests', 'pc'),
                         ('Fix search', 'mac'), ('Export results', 'mac')])])
                p.evaluate("document.documentElement.dataset.theme='dark';kestir.reload()")
                expect(q('.chat').first).to_have_attribute('data-chat-id','demo0')
                q('#permission').select_option('bypass')
                q('#message').fill('Limit sign-in to five attempts per minute and add a test.')
                q('#message').press('Enter')
                expect(q('#thread [data-status=running]')).to_be_visible()
                options = self.calls[0][-1]
                inbox = options['live_input']
                def emit(kind, **kwargs):
                    events.progress(options, dict(type=kind, **kwargs))
                def step(item, finish=True):
                    emit('item.started', item=item)
                    if finish:
                        emit('item.completed', item=item)
                emit('commentary',text='The sign-in limit is in place. I am testing whether access returns after a minute.', complete=True)
                step(dict(type='command_execution', id='read', command='cat src/login.ts',
                          aggregated_output='line\n'*142, exit_code=0, status='completed'))
                step(dict(type='file_change', id='write', changes=[dict(path='src/rateLimit.ts', kind='update',
                          diff='@@ -1,2 +1,34 @@\n-a\n-b\n'+'+item\n'*34)]))
                step(dict(type='command_execution', id='check', command='npm test', status='in_progress'), False)
                plan = [dict(text=text, status=status) for text,status in [
                    ('Inspect sign-in','completed'), ('Limit attempts','completed'),
                    ('Verify lockout and recovery','in_progress'), ('Summarize changes','pending')]]
                emit('item.updated', item=dict(type='todo_list', items=plan))
                expect(q('.tool-recent .tool-line:visible')).to_have_count(3)
                expect(q('.tool-steps')).to_be_hidden()
                expect(q('.tool-line .tool-name').first).to_have_text('Read')
                expect(q('.tool-line .tool-target').first).to_contain_text('login.ts')
                expect(q('.tool-line .added')).to_have_text('+34')
                expect(q('.tool-line .removed')).to_have_text('-2')
                expect(q('.work-plan [data-step=completed]')).to_have_count(2)
                expect(q('.work-plan [data-step=in_progress]')).to_be_visible()
                expect(q('.run-notes > p')).to_be_visible()
                expect(q('.run-notes summary')).to_have_count(0)
                emit('commentary',text='Checking the header `Retry-After`.', complete=True)
                expect(q('.run-notes > p code')).to_have_text('Retry-After')
                expect(q('.run-notes summary')).to_be_visible()
                q('.run-notes summary').click()
                expect(q('.run-notes details p')).to_be_visible()
                q('.run-notes summary').click()
                self.guard_view(p)
                p.screenshot(path=directory/'running.png')
                q('.tool-detail summary').first.click()
                expect(q('.tool-detail pre').first).to_contain_text('login.ts')
                q('.tool-detail summary').first.click()
                p.set_viewport_size(dict(width=390, height=800))
                # WebKit delivers the matchMedia change after set_viewport_size returns.
                expect(q('#sidebar')).to_be_hidden()
                expect(q('#status')).to_have_text('Running')
                self.guard_view(p)
                p.screenshot(path=directory/'narrow.png')
                q('#message').fill('Review the result.')
                expect(q('#send-hint')).to_be_visible()
                expect(q('#send-hint')).to_have_text('Enter · Add to run')
                self.guard_view(p)
                p.screenshot(path=directory/'enter-narrow.png')
                p.set_viewport_size(dict(width=1340, height=864))
                expect(q('#send-hint')).to_be_hidden()
                expect(q('#send')).to_have_attribute('data-action','Add to run')
                expect(q('#sidebar')).to_be_visible()
                p.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
                self.guard_view(p)
                p.screenshot(path=directory/'enter-wide.png', animations='disabled')
                q('#message').fill('')
                expect(q('#sidebar')).to_be_visible()
                p.evaluate("document.documentElement.dataset.theme='light'")
                for text in ['Add a Retry-After header.', 'Include the test count.']:
                    q('#message').fill(text)
                    q('#message').press('Enter')
                    expect(q('#queued')).to_be_visible()
                    msg = inbox.take()
                    self.assertEqual(msg.text,text)
                    inbox.resolve(True)
                    p.evaluate("kestir.reload()")
                    expect(q('#queued')).to_be_hidden()
                    expect(q('#thread .user').filter(has_text=text)).to_have_count(1)
                self.assertEqual(len(self.calls),1)
                p.screenshot(path=directory/'followups.png')
                emit('item.completed', item=dict(type='command_execution', id='check', command='npm test',
                                                aggregated_output='ok\n'*12, exit_code=0, status='completed'))
                for item in plan:
                    item['status']='completed'
                emit('item.updated', item=dict(type='todo_list',items=plan))
                emit('reply', text='**Sign-in is limited to five attempts per minute.** On the sixth attempt the server returns HTTP 429.')
                expect(q('.live strong')).to_be_visible()
                expect(q('.tool-steps[data-result] > summary')).to_be_visible()
                expect(q('.run-notes')).to_be_hidden()
                start=q('.live').evaluate("e => e.offsetTop")
                self.release.set()
                expect(q('#thread .reply-actions').last).to_be_visible()
                expect(q('.reply-actions .byline')).to_be_visible()
                self.assertEqual(start,q('#thread .reply').last.evaluate("e => e.offsetTop"))
                expect(q('.tool-steps[data-result] > summary')).to_contain_text('3 actions')
                expect(q('#thread .tool-steps[open]')).to_have_count(0)
                expect(q('#thread .user')).to_have_count(3)
                expect(q('#thread')).to_contain_text('All 12 tests passed')
                self.guard_view(p)
                p.screenshot(path=directory/'answer.png')
                q('#thread .tool-steps > summary').click()
                expect(q('.tool-steps > summary .summary-text')).to_have_text('Hide actions')
                expect(q('#thread .tool-steps .tool-line')).to_have_count(3)
                expect(q('.work-plan [data-step=completed]')).to_have_count(4)
                p.screenshot(path=directory/'details.png')
            finally:
                self.release.set()

    def test_enter_burst_before_first_ack_keeps_order_and_unsent_draft(self):
        self.release = threading.Event()
        with self.site(self.playwright.chromium, 1240, 850) as (p,server):
            q=p.locator
            try:
                q('#permission').select_option('bypass')
                # A new chat doesn't have a server ID until after this synchronous burst.
                p.evaluate("""() => {
                  const input=document.querySelector('#message');
                  for(const value of ['First','Second','Third','Draft']) {
                    input.value=value;
                    input.dispatchEvent(new Event('input',{bubbles:true}));
                    if (value!=='Draft') input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
                  }
                }""")
                expect(q('#thread .user')).to_have_count(3)
                expect(q('#message')).to_have_value('Draft')
                self.assertEqual([r['text'] for r in self.requests],['First','Second','Third'])
                self.assertEqual(len({r['request_id'] for r in self.requests}),3)
                options=self.calls[0][-1]
                for r in self.requests[1:]:
                    self.assertEqual(r['chat_id'],options['chat_id'])
                    self.assertNotIn('draft_id',r)
                    self.assertNotIn('image',r)
                    self.assertEqual(options['live_input'].take().text,r['text'])
                    options['live_input'].resolve(True)
                q('#message').fill('Held')
                q('#message').press('Alt+Enter')
                expect(q('#queued')).to_contain_text('Held')
                self.assertEqual(self.requests[-1].get("delivery"),"queue")
                self.assertIsNone(options['live_input'].take())
                self.release.set()
                expect(q('#thread .reply-actions')).to_have_count(2)
                self.assertEqual([c[1] for c in self.calls],['First','Held'])
            finally:
                self.release.set()

    def test_failed_burst_is_recoverable_and_not_automatically_replayed(self):
        self.release = threading.Event()
        self.release.set()
        with self.site(self.playwright.webkit, 1150,770) as (p,server):
            p.evaluate("""() => {
              const real=window.fetch;
              window.fetch=async (url, opts)=>url==='/api/messages' && JSON.parse(opts.body).text==='Second' ?
                new Response('{"error":"Not sent"}',{status:400}) : real(url,opts);
              const input=document.querySelector('#message');
              for(const value of ['First','Second','Third','Draft']) {
                input.value=value;
                input.dispatchEvent(new Event('input',{bubbles:true}));
                if(value!=='Draft') document.getElementById('composer').requestSubmit();
              }
            }""")
            expect(p.locator('#notice')).to_contain_text('Not sent')
            expect(p.locator('#message')).to_have_value('Second')
            p.evaluate('kestir.flushDrafts()')
            pending=server.chat.drafts()['drafts']
            self.assertEqual(len(pending),1)
            self.assertEqual(pending[0]['held'],'Third\nDraft')
            self.assertEqual([c[1] for c in self.calls],['First'])
