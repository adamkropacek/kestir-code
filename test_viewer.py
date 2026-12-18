"""Rendered output in the desktop app. Local files, no external browser or provider."""
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import test_browser


class Viewer(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site

    def provider(self, *args, **kwargs):
        return self.answer

    def test_webkit(self):
        self.check(self.playwright.webkit)

    def test_chromium(self):
        self.check(self.playwright.chromium)

    def test_backdrop_and_escape_while_dictating(self):
        for engine in (self.playwright.webkit, self.playwright.chromium):
            with self.subTest(engine=engine.name), self.site(engine, 1280, 800) as (page, server):
                page.add_init_script("""Object.defineProperty(window,'webkit',{value:{messageHandlers:{
                    dictate:{postMessage(){
                        window.micClicks=(window.micClicks || 0)+1;
                        kestirDictation({state:'recording'});
                    }}
                }}})""")
                page.reload()
                q = page.locator
                q('#file').set_input_files(str(test_browser.HERE / 'brand@2x.png'))
                thumbnail = q('.shot img')
                expect(thumbnail).to_be_visible()
                q('#message').fill('Before')
                q('#dictate').click()
                expect(q('#dictate')).to_have_attribute('aria-pressed', 'true')
                q('#show-files').click()
                panel = q('#extra-panel')
                expect(panel).to_be_visible()
                thumbnail.click()
                dialog = q('#image-viewer')
                stage = q('.viewer-stage')
                expect(dialog).to_be_visible()
                q('.viewer-stage img').click()
                q('[aria-label="Zoom in"]').click()
                expect(q('.viewer-scale')).to_have_text('125%')
                x, y = stage.bounding_box()['x']+32, stage.bounding_box()['y']+40
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x+55, y, steps=4)
                page.mouse.move(x, y, steps=4)
                page.mouse.up()
                expect(dialog).to_be_visible()
                page.mouse.click(x, y)
                expect(dialog).to_have_count(0)
                expect(panel).to_be_visible()
                expect(thumbnail).to_be_focused()
                thumbnail.click()
                self.assertIs(page.evaluate('kestir.escape()'), True)
                expect(dialog).to_have_count(0)
                expect(panel).to_be_visible()
                q('#message').focus()
                thumbnail.click()
                q('.viewer-name').click()
                expect(dialog).to_have_count(0)
                expect(q('#message')).to_be_focused()
                thumbnail.click()
                q('.viewer-full').click()
                expect(q('.viewer-full')).to_have_accessible_name('Exit full screen')
                page.keyboard.down('Escape')
                page.keyboard.down('Escape')
                page.keyboard.up('Escape')
                expect(dialog).to_have_count(0)
                expect(panel).to_be_visible()
                expect(q('#dictate')).to_have_attribute('aria-pressed', 'true')
                expect(q('#message')).to_be_focused()
                q('#usage [data-provider=codex]').click()
                expect(q('#account-details')).to_be_visible()
                page.keyboard.press('Escape')
                expect(q('#account-details')).to_be_hidden()
                expect(panel).to_be_visible()
                self.assertIs(page.evaluate('kestir.escape()'), True)
                expect(panel).to_be_hidden()
                q('#message').focus()
                self.assertIs(page.evaluate('kestir.escape()'), False)
                page.keyboard.press('Escape')
                expect(q('#message')).to_be_focused()
                expect(q('#dictate')).to_have_attribute('aria-pressed', 'true')
                self.assertEqual(page.evaluate('window.micClicks'), 1)
                page.evaluate("kestirDictation({state:'done',text:'after'})")
                expect(q('#message')).to_have_value('Before after')
                expect(thumbnail).to_be_visible()
                self.assertFalse(self.calls)

    def check(self, engine):
        with self.site(engine, 1280, 800, previews=True) as (page, server):
            self.enterContext(patch.dict(os.environ, HOME=str(self.root.resolve())))
            self.enterContext(patch.object(test_browser.providers, 'WORKSPACE', self.workspace.resolve()))
            q = page.locator
            opened = []
            page.expose_function("recordLink", lambda target: opened.append(target))
            page.add_init_script("""Object.defineProperty(window,'webkit',{value:{messageHandlers:{
                openLink:{postMessage:body=>recordLink(body.target)}
            }}})""")
            page.reload()
            data = (test_browser.HERE / 'brand@2x.png').read_bytes()
            folder = self.root.resolve() / 'historical files'
            folder.mkdir()
            image = folder / 'Overview (2).png'
            image.write_bytes(data)
            (self.workspace / 'next.png').write_bytes(data)
            (self.workspace / 'report.html').write_text('<h1>Overview</h1><script>alert(1)</script>')
            self.answer = f"""### New design

![Updated interface]({image})

![Figures](next.png)

[Download](<{image}>) · [Web](https://example.com/a)

![Missing](missing.png)

![External](https://example.com/tracking.png)

~~~md
![Not an image](next.png)
~~~
"""
            requests = []
            page.on('request', lambda r: requests.append(r.post_data_json) if r.url.endswith('/api/reply-image') else None)
            q('#message').fill('Show me the designs')
            q('#message').press('Enter')
            reply = q('#thread .turn > .reply:not(.live)')
            photos = reply.locator('img')
            expect(photos).to_have_count(2)
            expect(reply.locator('.md-unavailable')).to_have_count(1)
            expect(reply.locator('.md-file')).to_have_text('Download')
            expect(reply.locator('.md-web')).to_have_text(['Web', 'External'])
            self.assertNotIn(str(image), reply.inner_text())
            self.assertEqual(reply.inner_text().count('!['), 1)
            self.assertEqual(len(requests), 3)
            self.assertTrue(all('https:' not in item['source'] for item in requests))
            self.assertEqual(opened, [])
            self.assertEqual(page.evaluate('kestir.workspace'), 'default')
            reply.locator('.md-picture a').first.click()
            reply.locator('.md-web').first.click()
            page.wait_for_timeout(80)
            self.assertEqual(opened, [str(image), 'https://example.com/a'])
            expect(photos.first).to_have_attribute('alt','Updated interface')
            photos.first.scroll_into_view_if_needed()
            saved = q('#messages').evaluate('el=>el.scrollTop')
            photos.first.focus()
            photos.first.click()
            dialog = q('#image-viewer')
            expect(dialog).to_be_visible()
            expect(q('.viewer-position')).to_have_text('1 / 2')
            expect(q('.viewer-name')).to_have_text('Updated interface')
            page.keyboard.press('ArrowRight')
            expect(q('.viewer-name')).to_have_text('Figures')
            q('[aria-label="Previous image"]').click()
            expect(q('.viewer-scale')).to_have_text('100%')
            page.keyboard.press('+')
            expect(q('.viewer-scale')).to_have_text('125%')
            page.keyboard.press('-')
            expect(q('.viewer-scale')).to_have_text('100%')
            zoom = q('[aria-label="Zoom in"]')
            for _ in range(10):
                if zoom.is_enabled():
                    zoom.click()
            expect(zoom).to_be_disabled()
            expect(q('.viewer-scale')).to_have_text('800%')
            area = q('.viewer-stage')
            self.assertTrue(area.evaluate('el=>el.scrollHeight>el.clientHeight'))
            before = area.evaluate('el=>el.scrollTop')
            page.mouse.move(640, 380)
            page.mouse.down()
            page.mouse.move(640, 330, steps=4)
            page.mouse.up()
            self.assertGreater(area.evaluate('el=>el.scrollTop'), before)
            q('[aria-label="Fit to window"]').click()
            expect(q('.viewer-scale')).to_have_text('100%')
            q('.viewer-full').click()
            page.wait_for_function('() => document.fullscreenElement === document.querySelector(".viewer-shell")', timeout=3000)
            expect(q('.viewer-full')).to_have_accessible_name('Exit full screen')
            q('.viewer-full').click()
            page.wait_for_function('() => !document.fullscreenElement')
            expect(dialog).to_be_visible()
            q('.viewer-full').click()
            expect(q('.viewer-full')).to_have_accessible_name('Exit full screen')
            page.evaluate('kestir.escape()')  # Also used by the macOS Escape handler.
            page.wait_for_function('() => !document.fullscreenElement')
            expect(dialog).to_have_count(0)
            expect(photos.first).to_be_focused()
            self.assertAlmostEqual(q('#messages').evaluate('el=>el.scrollTop'), saved, delta=2)
            photos.first.press('Enter')
            q('[aria-label="Close preview"]').click()
            expect(dialog).to_have_count(0)
            q('#show-files').click()
            q('[data-entry="next.png"]').click()
            q('.x-image').click()
            expect(dialog).to_be_visible()
            expect(q('.viewer-position')).to_be_hidden()
            page.keyboard.press('Escape')
            expect(q('.x-image')).to_be_visible()
            expect(q('#extra-panel')).to_be_visible()
            q('#panel-content').click(position={'x':10,'y':85})
            expect(q('.x-image')).to_have_count(0)
            expect(q('[data-entry="next.png"]')).to_be_visible()
            q('[data-entry="report.html"]').click()
            q('.file-heading [aria-label="Expand preview"]').click()
            expect(q('.viewer-stage iframe')).to_have_attribute('sandbox', '')
            expect(page.frame_locator('.viewer-stage iframe').locator('h1')).to_have_text('Overview')
            zoom.click()
            expect(q('.viewer-scale')).to_have_text('125%')
            expect(q('.viewer-stage iframe')).to_have_css('transform', 'matrix(1.25, 0, 0, 1.25, 0, 0)')
            page.evaluate("kestir.escape()")
            expect(dialog).to_have_count(0)
            expect(q('.x-frame')).to_be_visible()
            q('#close-panel').click()
            q('#file').set_input_files([str(image), str(self.workspace / 'next.png')])
            expect(q('.shot img')).to_have_count(2)
            q('.shot img').first.click()
            expect(q('.viewer-position')).to_have_text('1 / 2')
            page.keyboard.press('Escape')
            expect(q('.shot img')).to_have_count(2)
            self.assertEqual(len(requests), 3)
