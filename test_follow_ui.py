"""The conversation follows the answer after sending until the reader scrolls up."""
import threading
import unittest

from playwright.sync_api import expect

import events
import test_browser

# Observers run in creation order after layout, so this reads what is about to be painted.
WATCH = """() => {
  const feed=document.getElementById('messages');
  window.gaps=[];
  const watch=new ResizeObserver(()=>gaps.push(Math.round(feed.scrollHeight-feed.clientHeight-feed.scrollTop)));
  for (const el of [feed,document.getElementById('thread')]) watch.observe(el);
}"""
GAP = "Math.round(messages.scrollHeight-messages.clientHeight-messages.scrollTop)"
AT_END = f"() => {GAP} <= 1"


class FollowUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append((model, text, history, image, dict(options)))
        if text.startswith('Seed'):
            return '\n\n'.join(f'Paragraph {n} of the saved answer.' for n in range(60))
        if not self.release.wait(40):
            raise TimeoutError("test run took too long")
        return '\n\n'.join(f'Final line {n}.' for n in range(50))

    provider.live_input = True

    def settle(self, page):
        page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(1))))")

    def wheel(self, page, amount):
        box = page.locator('#messages').bounding_box()
        page.mouse.move(box['x']+box['width']/2, box['y']+box['height']/2)
        page.mouse.wheel(0, amount)
        page.wait_for_timeout(250)

    def test_follow_after_send(self):
        self.release = threading.Event()
        with self.site(self.playwright.webkit, 1200, 800) as (p, server):
            q = p.locator
            try:
                q('#message').fill('Seed')
                q('#message').press('Enter')
                expect(q('#thread .reply-actions')).to_have_count(1)
                p.wait_for_function(AT_END)

                self.wheel(p, -900)
                self.assertGreater(p.evaluate(GAP), 400)
                # A multi-line draft makes the composer shrink on send.
                q('#message').fill('\n'.join(f'Line {n}' for n in range(9)))
                self.assertGreater(p.evaluate(GAP), 400)
                q('#message').press('Enter')
                self.settle(p)
                self.assertLessEqual(p.evaluate(GAP), 1, 'sending returns to the latest message')
                expect(q('#thread [data-status=running]')).to_be_visible()
                options = self.calls[-1][-1]

                def emit(kind, **kwargs):
                    events.progress(options, dict(type=kind, **kwargs))
                p.evaluate(WATCH)
                plan = [dict(text=f'Step {n}', status='pending') for n in range(8)]
                emit('item.updated', item=dict(type='todo_list', items=plan))
                for n in range(12):
                    emit('commentary', text=f'Update {n}. ' + 'More detail about this step. '*(1 if n % 2 else 14), complete=True)
                    emit('item.started', item=dict(type='command_execution', id=f'c{n}', command=f'npm run {n}'))
                    emit('item.completed', item=dict(type='command_execution', id=f'c{n}', command=f'npm run {n}',
                                                     aggregated_output='x\n'*9, exit_code=n % 3 == 0, status='completed'))
                    p.wait_for_timeout(230)
                text = ''
                for n in range(16):
                    text += f'Streamed paragraph {n} with several words in it.\n\n'
                    emit('reply', text=text)
                    p.wait_for_timeout(210)
                p.wait_for_function(AT_END)
                gaps = p.evaluate('gaps')
                self.assertLessEqual(max(gaps), 1, f'left the end in {sum(g > 1 for g in gaps)} of {len(gaps)} layouts')
                self.assertGreater(len(gaps), 20)

                # Scrolling up holds the page still while the answer keeps growing.
                self.wheel(p, -160)
                top = p.evaluate('messages.scrollTop')
                for n in range(16, 24):
                    text += f'Streamed paragraph {n} with several words in it.\n\n'
                    emit('reply', text=text)
                    p.wait_for_timeout(210)
                self.assertEqual(p.evaluate('messages.scrollTop'), top)
                self.assertGreater(p.evaluate(GAP), 100)
                # Returning to the end resumes following.
                self.wheel(p, 4000)
                for n in range(24, 30):
                    text += f'Streamed paragraph {n} with several words in it.\n\n'
                    emit('reply', text=text)
                    p.wait_for_timeout(210)
                p.wait_for_function(AT_END)

                # Adding a message to a running answer also returns to the end.
                self.wheel(p, -700)
                q('#message').fill('One more thing')
                q('#message').press('Enter')
                p.wait_for_function(AT_END, timeout=2500)
                # Where a running answer accepts messages, the provider has to confirm this one.
                inbox = options.get('live_input')
                for _ in range(40):
                    message = inbox and inbox.take()
                    if message or not inbox:
                        break
                    p.wait_for_timeout(50)
                if inbox:
                    self.assertEqual(message.text, 'One more thing')
                    inbox.resolve(True)
                self.release.set()
                expect(q('#thread')).to_contain_text('Final line 49.', timeout=9000)
                self.settle(p)
                p.wait_for_function(AT_END)
            finally:
                self.release.set()


if __name__ == '__main__':
    unittest.main()
