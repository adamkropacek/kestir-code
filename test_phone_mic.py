"""Loopback dictation. No microphone permission, live account, model request or public listener."""
import http.client
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import mobile
import phone_parakeet
import test_browser
import test_remote_sessions as remote
import test_remote_ui

QA = test_browser.QA / "phone-mic"


class DictationAPI(unittest.TestCase):
    def setUp(self):
        self.pair = remote.RemoteSessions()
        self.addCleanup(self.pair.doCleanups)
        self.pair.setUp()
        self.worker = self.enterContext(patch.object(mobile, 'transcribe', return_value={'text': 'Tomorrow.'}))

    def post(self, audio=bytes(32000), status=200, **extra):
        headers = {'Host': remote.ORIGIN[8:], 'X-Kestir': '1', 'Origin': remote.ORIGIN,
                   'Content-Type': 'application/octet-stream'}
        if self.pair.key:
            headers['X-Kestir-Phone'] = self.pair.key
        headers.update(extra)
        conn = http.client.HTTPConnection('127.0.0.1', self.pair.port, timeout=5)
        try:
            conn.request('POST', '/api/dictate', audio, headers)
            res = conn.getresponse()
            self.assertEqual(res.status, status)
            self.assertEqual(res.getheader('Cache-Control'), 'no-store')
            return json.loads(res.read())
        finally:
            conn.close()

    def test_only_approved_phone_may_post_pcm(self):
        self.post(status=401)
        verify = self.pair.request_pair()
        self.post(status=403)
        self.pair.desktop(dict(action='approve', verify=verify))
        self.post(status=403, Origin="https://wrong.example")
        self.post(status=403, **{'X-Kestir': '0'})
        self.post(status=415, **{'Content-Type': 'audio/mp4'})
        self.post(b'1234', 400)
        self.post(bytes(32001), 400)
        self.post(b'', 413, **{'Content-Length': str(phone_parakeet.MAX_BYTES + 2)})
        with mobile.DICTATION:
            self.post(status=429)
        self.worker.assert_not_called()
        self.assertEqual(self.post(), {'text': 'Tomorrow.'})
        self.worker.assert_called_once_with(bytes(32000))
        self.assertEqual(self.pair.calls, [])
        self.assertEqual(self.pair.chat.drafts(), {'drafts': []})

    def test_no_result_after_disconnect_or_renewal(self):
        self.pair.approve()
        def revoke(pcm):
            self.pair.desktop({'action':'renew'})
            return {'text':'private'}
        self.worker.side_effect = revoke
        self.assertNotIn('private', str(self.post(status=401)))
        self.assertFalse(mobile.DICTATION.locked())

    def test_login_never_records(self):
        self.assertNotIn(b'getUserMedia', self.pair.send('/'))
        self.pair.send('/phone_mic.js', status=401)
        self.pair.approve()
        self.pair.send('/phone_mic.js', status=404)
        self.assertEqual(self.pair.send('/app').count(b'navigator.mediaDevices.getUserMedia('), 1)


class Worker(unittest.TestCase):
    def test_worker_rejects_malformed_pcm_before_model_load(self):
        for raw in (b'', bytes(phone_parakeet.MIN_BYTES + 1), bytes(phone_parakeet.MAX_BYTES + 2)):
            result = subprocess.run([sys.executable, '-I', '-B', phone_parakeet.__file__],
                                    input=raw, capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b'', b''))

    def test_timeout_unavailable_and_silence(self):
        for value, code in ((subprocess.TimeoutExpired('worker', 10), 504),
                            (OSError('private'), 503), (ValueError(), 503)):
            with patch('mobile.subprocess.run', side_effect=value), self.assertRaises(mobile.core.Problem) as e:
                mobile.transcribe(b'')
            self.assertEqual(e.exception.status, code)
            self.assertNotIn('private', str(e.exception))
        with patch('mobile.subprocess.run') as child, self.assertRaises(mobile.core.Problem) as e:
            child.return_value.stdout = b'{"text":""}'
            mobile.transcribe(bytes(16000))
        self.assertEqual(e.exception.status, 422)


class MicrophoneUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    phone = test_remote_ui.RemoteUI.phone

    def paired(self, mac, server):
        mac.on('dialog', lambda d: d.accept())
        mac.locator('#show-more').click()
        mac.get_by_role('button', name='Start Remote Sessions').click()
        expect(mac.locator('#phone-code')).to_be_visible()
        phone = self.phone(mac, server)
        phone.locator('#code').fill(mac.locator('#phone-code').inner_text())
        phone.locator('#connect').click()
        mac.get_by_role('button', name='Approve phone').click()
        expect(phone.locator('#dictate')).to_be_visible()
        QA.mkdir(exist_ok=True, parents=True)
        return phone

    # Only the source is synthetic. WebKit creates real MediaStream tracks, audio nodes and PCM.
    def source(self, phone, samples=None):
        phone.evaluate("""samples => {
          window.starts = 0;
          const sample = samples && new Float32Array(samples);
          Object.defineProperty(navigator, 'mediaDevices', {configurable:true, value:{
            async getUserMedia(options) {
              starts++;
              if (!options.audio || options.video) throw Error();
              const ctx = window.fakeCtx = new AudioContext();
              const out = ctx.createMediaStreamDestination();
              const sound = sample ? ctx.createBufferSource() : ctx.createOscillator();
              if (sample) {
                sound.buffer = ctx.createBuffer(1, sample.length, 16000);
                sound.buffer.getChannelData(0).set(sample);
              }
              sound.connect(out);
              await ctx.resume();
              sound.start(sample ? ctx.currentTime + 0.35 : 0);
              window.track = out.stream.getAudioTracks()[0];
              return out.stream;
            }
          }});
        }""", samples)

    def test_tap_hold_cancel_switch_and_denial(self):
        with remote.isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server), \
                patch.object(mobile, 'transcribe', return_value={'text':'Please review the project.'}) as worker:
            phone = self.paired(mac, server)
            try:
                self.source(phone)
                p = phone.locator
                mic = p('#dictate')
                self.assertEqual(phone.evaluate('starts'), 0)
                p('#message').fill('Hello.')
                phone.screenshot(path=QA/'idle.png')
                mic.tap()
                expect(mic).to_have_attribute('aria-pressed', 'true')
                expect(p('#send')).to_be_disabled()
                phone.wait_for_timeout(950)
                phone.screenshot(path=QA/'recording.png')
                mic.tap()
                expect(p('#message')).to_have_value('Hello. Please review the project.')
                expect(p('#send')).to_be_enabled()
                self.assertEqual(phone.evaluate('track.readyState'), 'ended')
                self.assertEqual(self.calls, [])
                self.assertTrue(any(worker.call_args.args[0]))
                phone.screenshot(path=QA/'draft.png')
                mic.click(delay=950)
                expect(p('#message')).to_have_value('Hello. Please review the project. Please review the project.')
                mic.tap()
                expect(mic).to_have_attribute('aria-pressed', 'true')
                p('#voice-bar button').tap()
                expect(p('#voice-bar')).to_be_hidden()
                self.assertEqual(phone.evaluate('track.readyState'), 'ended')
                mic.tap()
                expect(mic).to_have_attribute('aria-pressed', 'true')
                phone.evaluate('window.kestir.openChat(null)')
                expect(p('#voice-bar')).to_be_hidden()
                self.assertEqual(phone.evaluate('track.readyState'), 'ended')
                phone.evaluate("""navigator.mediaDevices.getUserMedia=async () => { throw new DOMException('Denied','NotAllowedError') }; void 0""")
                mic.tap()
                expect(p('#notice')).to_contain_text('Allow microphone access')
                self.assertEqual(worker.call_count, 2)
                self.assertEqual(self.calls, [])
                self.assertNotIn('undefined', p('#message').input_value())
                for width in (320, 390, 430):
                    phone.set_viewport_size(dict(width=width, height=754))
                    self.assertTrue(mic.evaluate('(m) => m.getBoundingClientRect().right <= innerWidth && document.documentElement.scrollWidth <= innerWidth + 1'))
            finally:
                phone.context.close()

    def test_transcribing_preserves_edits_and_explicit_cancel(self):
        with remote.isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server), \
                patch.object(mobile, 'transcribe', return_value={'text':'Tomorrow.'}):
            phone = self.paired(mac, server)
            try:
                self.source(phone)
                # Delay delivery in the browser so a slow request can be cancelled deterministically.
                phone.evaluate("""() => {
                    const send = window.fetch;
                    window.fetch = async (path, opts) => {
                        const reply = await send(path, opts);
                        if (path === '/api/dictate') await new Promise(resolve => {
                            document.body.dataset.pendingVoice = 'true';
                            window.deliver = () => {delete document.body.dataset.pendingVoice; resolve();};
                        });
                        return reply;
                    };
                }""")
                mic, box = phone.locator('#dictate'), phone.locator('#message')
                box.fill('Hello.')
                for cancel in (False, True):
                    mic.tap()
                    expect(mic).to_have_attribute('aria-pressed', 'true')
                    expect(phone.locator('#voice-bar time')).to_contain_text('0:01')
                    mic.tap()
                    expect(phone.locator('body')).to_have_attribute('data-pending-voice', 'true')
                    expect(phone.locator('#voice-bar')).to_contain_text('Transcribing on Mac')
                    expect(mic).to_be_disabled()
                    expect(phone.locator('#send')).to_be_disabled()
                    self.assertEqual(phone.evaluate('track.readyState'), 'ended')
                    mic.evaluate('m => m.click()')
                    expect(phone.locator('#voice-bar')).to_be_visible()
                    if cancel:
                        phone.locator('#voice-bar button').tap()
                    else:
                        phone.screenshot(path=QA/'transcribing.png')
                        box.fill('Deadline\n')
                    phone.evaluate('window.deliver(); window.deliver = null')
                    expect(phone.locator('#voice-bar')).to_be_hidden()
                    expect(box).to_have_value('Deadline\nTomorrow.')
                    expect(mic).to_be_enabled()
                    self.assertEqual(self.calls, [])
            finally:
                phone.context.close()

    @unittest.skipUnless(os.getenv('KESTIR_TEST_CZECH_PCM'), 'Optional local synthetic speech check')
    def test_real_czech(self):
        import array
        sample = array.array('h', Path(os.environ['KESTIR_TEST_CZECH_PCM']).read_bytes())
        with remote.isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server):
            phone = self.paired(mac, server)
            try:
                self.source(phone, [x/32768 for x in sample])
                mic = phone.locator('#dictate')
                mic.tap()
                expect(mic).to_have_attribute('aria-pressed', 'true')
                phone.wait_for_timeout(1000 * len(sample)/16000 + 900)
                mic.tap()
                expect(phone.locator('#message')).to_have_value(re.compile('projekt', re.I), timeout=30000)
                self.assertEqual(self.calls, [])
                phone.screenshot(path=QA/'czech.png')
            finally:
                phone.context.close()
