"""The native recorder alone decides when the microphone is active."""
import unittest
from playwright.sync_api import expect
import test_browser


class NativeRecording(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_native_mic_start_stop_error_and_retry(self):
        with self.site(self.playwright.chromium, 1240, 800) as (page, server):
            page.add_init_script("""Object.defineProperty(window,'webkit',{value:{messageHandlers:{
                dictate:{postMessage(){window.requested=true}}
            }}})""")
            page.reload()
            q = page.locator
            mic, bar = q('#dictate'), q('#native-mic')
            initial_label = mic.get_attribute('aria-label')
            q('#message').fill('Before')
            mic.click()
            self.assertTrue(page.evaluate('window.requested'))
            expect(bar).to_be_hidden()
            page.evaluate("kestirDictation({state:'recording'})")
            expect(bar).to_be_visible(timeout=2000)
            expect(mic).to_have_accessible_name('Stop dictation')
            expect(bar).to_contain_text('Recording')
            expect(q('#native-mic time')).not_to_have_text('0:00')
            page.keyboard.press('Escape')
            expect(bar).to_be_visible()
            mic.click()
            page.evaluate("kestirDictation({state:'transcribing'})")
            expect(bar).to_have_text('Transcribing…')
            expect(mic).to_have_attribute('aria-pressed', 'false')
            page.evaluate("kestirDictation({state:'done',text:'after'})")
            expect(q('#message')).to_have_value('Before after')
            expect(bar).to_be_hidden()
            expect(mic).to_have_accessible_name(initial_label)
            mic.click()
            page.evaluate("kestirDictation({state:'recording'})")
            page.evaluate("kestirDictation({state:'error',error:'Dictation stopped.'})")
            expect(bar).to_be_hidden()
            expect(q('#message')).to_have_value('Before after')
            page.set_viewport_size(dict(width=760, height=610))
            mic.click()
            page.evaluate("kestirDictation({state:'recording'})")
            expect(bar).to_be_in_viewport()
            expect(mic).to_be_in_viewport()
            page.evaluate("kestirDictation({state:'done',text:'again'})")
            expect(q('#message')).to_have_value('Before after again')
            self.assertFalse(self.calls)
