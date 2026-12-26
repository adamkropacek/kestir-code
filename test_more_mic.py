"""Loopback Chrome tests. Fake microphone and transcriber, no real device."""
import os
import unittest
from unittest.mock import patch
from playwright.sync_api import expect
import mobile
import test_phone_mic as mic
import test_remote_sessions as remote


@unittest.skipIf(os.getenv('CODEX_SANDBOX')=='seatbelt','No local browser')
class DictationRecovery(unittest.TestCase):
    setUpClass = classmethod(mic.MicrophoneUI.setUpClass.__func__)
    setUp = mic.MicrophoneUI.setUp
    provider = mic.MicrophoneUI.provider
    site = mic.MicrophoneUI.site
    phone = mic.MicrophoneUI.phone
    paired = mic.MicrophoneUI.paired
    source = mic.MicrophoneUI.source

    def test_phone_recovery(self):
        class Chrome:
            def launch(_, **kw):
                return self.playwright.chromium.launch(channel='chrome', **kw)
        with remote.isolated(), self.site(Chrome(), 1280, 850) as (mac, server), \
                patch.object(mobile, 'transcribe', return_value={'text': 'Test.'}) as worker:
            cid = server.chat.submit(dict(provider='codex', text='Meeting', request_id='meeting'))['chat_id']
            with server.chat.lock:
                self.assertTrue(server.chat.lock.wait_for(lambda: not server.chat.busy(), 5))
            phone = self.paired(mac, server)
            try:
                self.source(phone)
                p = phone.locator
                mic_button, box, bar = p('#dictate'), p('#message'), p('#voice-bar')
                phone.evaluate('id=>window.kestir.openChat(id)',cid)
                expect(box).to_be_editable()
                box.fill('Draft.')
                with self.subTest(case='same active chat'):
                    mic_button.tap()
                    expect(mic_button).to_have_attribute('aria-pressed','true')
                    expect(p('#voice-bar time')).to_contain_text('0:01')
                    p('#open-sidebar').tap()
                    p('#chats .chat[aria-current=true]').first.tap()
                    self.assertEqual(phone.evaluate('track.readyState'),'live')
                    mic_button.tap()
                    expect(box).to_have_value('Draft. Test.')
                with self.subTest(case='lost body after receipt'):
                    worker.reset_mock()
                    box.fill('Text.')
                    phone.evaluate("""() => {
                        const send=window.fetch;
                        let first=true;
                        window.fetch=async (path,options)=>{
                            const response=await send(path,options);
                            if (path==='/api/dictate' && first) {
                                first=false;
                                response.json=async()=>{throw new TypeError('Connection lost')};
                            }
                            return response;
                        }
                    }""")
                    mic_button.tap()
                    expect(mic_button).to_have_attribute('aria-pressed','true')
                    expect(p('#voice-bar time')).to_contain_text('0:01')
                    mic_button.tap()
                    expect(bar).to_be_hidden(timeout=9000)
                    self.assertEqual(box.input_value(),'Text. Test.')
                    self.assertEqual(worker.call_count,2)
                    self.assertEqual(worker.call_args_list[0],worker.call_args_list[1])
                with self.subTest(case='switch to a different chat'):
                    worker.reset_mock()
                    mic_button.tap()
                    expect(mic_button).to_have_attribute('aria-pressed', 'true')
                    expect(p('#voice-bar time')).to_contain_text('0:01')
                    phone.evaluate('window.kestir.openChat(null)')
                    expect(bar).to_be_hidden()
                    self.assertEqual(phone.evaluate('track.readyState'), 'ended')
                    expect(box).to_have_value('')
                    worker.assert_not_called()
                self.assertEqual(len(self.calls),1)
            finally:
                phone.context.close()
