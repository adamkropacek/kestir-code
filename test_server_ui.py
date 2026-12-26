"""Desktop routing with synthetic API responses. All browser requests are intercepted."""
from pathlib import Path
import time
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


HERE = Path(__file__).resolve().parent
QA = HERE / '.build' / 'browser-checks' / 'server'
MAC = dict(id='gpt-6.3-astra', name='GPT-6.3-Astra', efforts=['medium','high','ultra'])
SERVER = dict(id='gpt-6-luna', name='GPT-6-Luna', efforts=['low','medium','high'])
PC_FOLDER = r'C:\Projects\Release'
ONLINE = dict(online=True, machine_label='linux.example.invalid', providers=['codex','claude'], models=[SERVER, MAC], folders=['/srv/site'])


class ServerUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QA.mkdir(exist_ok=True, parents=True)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)

    def setUp(self):
        self.errors, self.calls, self.messages, self.chats = [], [], [], []
        self.remote = ONLINE.copy()
        self.drafts = []

    def route(self, route):
        url = urlsplit(route.request.url)
        path = url.path
        if url.hostname != '127.0.0.1':
            self.errors.append('Unexpected host')
            return route.abort()
        if path == '/' or path in ('/controls.js', '/starter.js', '/accounts.js', '/extras.js', '/insights.js', '/machines.js', '/overview.js', '/permission.js', '/queue.js',
                                   '/schedules.js', '/markdown.js', '/viewer.js', '/favicon.ico', '/brand.png', '/brand@2x.png'):
            return route.fulfill(path=HERE / (path.lstrip('/') or 'index.html'))
        name = path.removeprefix('/api/')
        body = route.request.post_data_json if route.request.method == 'POST' else None
        self.calls.append((name, body))
        now = int(time.time() * 1000)
        data = {
            'preferences': {'theme':'dark'}, 'models': {'models':[MAC]},
            'workspaces': {'machine_label':'MacBook-Pro', 'workspaces':[
                dict(id='default',name='Workspace',path='/example/Workspace'),
                dict(id='local',name='Project',path='/example/Project')]},
            'loops': {'loops':[dict(enabled=True)]*4}, 'activity': {'chats':self.chats},
            'usage': {key:dict(observedAtMs=now,session=dict(usedPct=12,resetAtMs=now+360000),
                               weekly=dict(usedPct=31,resetAtMs=now+360000)) for key in ('codex','claude')},
            'chats': {'chats':self.chats}, 'drafts': {'drafts':self.drafts},
            'pc': dict(ONLINE,machine_label='TEST-PC',models=[MAC], folders=[PC_FOLDER]), 'server':self.remote
        }.get(name, {})
        if name == 'server-folder':
            data = dict(path=body['path'])
        elif name == 'drafts' and body:
            self.drafts = [dict(body,updated_at=now)] if body['text'] and not body.get('chat_id') else []
        elif name == 'messages':
            self.messages.append(body)
            record = dict(body, id='sent', status='done', title='Release notes', updated_at=now,
                          last_sent_at=now, messages=[])
            self.chats[:] = [record]
            data = dict(chat_id='sent',request_id=body['request_id'])
        elif name.startswith('chats/'):
            data = next(c for c in self.chats if c['id']==name.split('/')[1])
            if body:
                data.update(body,updated_at=now,source_machine=None)
        return route.fulfill(json=data)

    def page(self, engine, width=1380):
        browser = engine.launch(headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page(viewport=dict(width=width,height=840), color_scheme='dark', service_workers='block')
        page.on('pageerror', lambda error: self.errors.append(str(error)))
        page.route('**/*', self.route)
        page.add_init_script("""window.webkit={messageHandlers:{
          chooseFolder:{postMessage(){}}, dictate:{postMessage(){kestirDictation({state:'recording'})}}
        }}""")
        page.set_default_timeout(4000)
        page.goto('http://127.0.0.1/')
        expect(page.locator('#model-face')).to_have_text(MAC['name'])
        expect(page.locator('#workspace option[value=local]')).to_have_count(1)
        return page

    def snap(self, page, name):
        self.assertFalse(self.errors)
        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        for el in page.locator('#machine-menu:visible,#machine-trigger:visible,#pc-state:visible,#server-identity:visible').all():
            rect = el.bounding_box()
            self.assertGreaterEqual(rect['x'],0)
            self.assertLessEqual(rect['x']+rect['width'],page.viewport_size['width']+1)
            self.assertLessEqual(rect['y']+rect['height'],page.viewport_size['height']+1)
        page.screenshot(path=QA / (name+'.png'), animations='disabled')

    def test_select_and_send(self):
        page = self.page(self.playwright.webkit)
        q = page.locator
        q('#workspace').select_option('local')
        q('#effort').select_option('ultra')
        q('#machine').click()
        expect(q('#machine-menu [aria-label=Server] small')).to_have_text('Linux server')
        colors=q('#machine-menu .choice-mark').evaluate_all("els=>els.map(el=>getComputedStyle(el).color)")
        self.assertEqual(len(set(colors)),1)
        self.snap(page,'machine')
        q('#machine-menu [aria-label=Server]').click()
        expect(q('#pc-state')).to_have_text('Online')
        expect(q('#server-identity')).to_have_text('linux.example.invalid · SSH')
        self.assertEqual(q('#machine-face .choice-mark').evaluate('el=>getComputedStyle(el).color'),'rgb(145, 181, 216)')
        expect(q('#model')).to_have_value(MAC['id'])
        expect(q('#effort')).to_have_value('ultra')
        q('#message').fill('Review the release notes.')
        page.evaluate('kestir.flushDrafts()')
        self.assertEqual(self.drafts[0]['model'],MAC['id'])
        page.evaluate('sessionStorage.clear()')
        page.reload()
        expect(q('#pc-state')).to_have_text('Online')
        expect(q('#model')).to_have_value(MAC['id'])
        expect(q('#effort')).to_have_value('ultra')
        q('#workspace').select_option('/srv/site')
        self.snap(page,'online')
        q('#machine').select_option('pc')
        expect(q('#pc-state')).to_have_text('Online')
        q('#choose-folder').click()
        expect(q('#path-label')).to_have_text('Full path on Windows')
        q('#pc-folder-cancel').click()
        q('#workspace').select_option(PC_FOLDER)
        q('#machine').select_option('mac')
        expect(q('#workspace')).to_have_value('local')
        q('#machine').select_option('server')
        expect(q('#workspace')).to_have_value('/srv/site')
        q('#choose-folder').click()
        for path in ('~/site','relative/path','/srv/~/site'):
            q('#pc-path').fill(path)
            q('#pc-folder-form .primary').click()
            expect(q('#pc-path-error')).to_be_visible()
        self.assertNotIn('server-folder', [name for name,_ in self.calls])
        q('#pc-path').fill('/srv/release notes')
        q('#pc-folder-form .primary').click()
        expect(q('#workspace')).to_have_value('/srv/release notes')
        q('#dictate').click()
        expect(q('#send')).to_be_disabled()
        page.evaluate("kestirDictation({state:'done',text:'Check the dates.'})")
        expect(q('#message')).to_have_value('Review the release notes. Check the dates.')
        page.evaluate('kestir.flushDrafts()')
        self.assertEqual(self.drafts[0]['server_workspace'],'/srv/release notes')
        page.evaluate('sessionStorage.clear()')
        page.reload()
        expect(q('#machine')).to_have_value('server')
        expect(q('#workspace')).to_have_value('/srv/release notes')
        q('#send').click()
        expect(q('#header-machine')).to_have_text('linux.example.invalid · SSH')
        expect(q('.chat[data-machine=server] .host-mark use')).to_have_attribute('href','#cloud')
        expect(q('#footer-machine use')).to_have_attribute('href','#cloud')
        self.assertEqual(len(self.messages),1)
        sent = self.messages[0]
        self.assertEqual((sent['machine'], sent['workspace_id'],sent['pc_workspace'],sent['server_workspace']),
                         ('server','local',PC_FOLDER,'/srv/release notes'))
        self.assertEqual(sent['text'],'Review the release notes. Check the dates.')
        if q('#session-actions').is_hidden(): q('#session-options').click()
        q('#header-machine').click()
        expect(q('#panel-content .host-option')).to_have_count(3)
        expect(q('#panel-content')).to_contain_text('linux.example.invalid · SSH')
        self.snap(page,'panel')
        q('.host-switch [aria-label=MacBook]').click()
        expect(q('#machine')).to_have_value('mac')
        expect(q('#workspace')).to_have_value('local')
        q('.host-switch [aria-label=Server]').click()
        expect(q('#machine')).to_have_value('server')
        expect(q('#workspace')).to_have_value('/srv/release notes')
        for panel in ('files','git','review'):
            q('#show-'+panel).click()
            expect(q('#panel-content')).to_contain_text('only shows folders on the Mac')
            expect(q('.env-label')).to_contain_text('Linux server')
            expect(q('.env-path')).to_have_text('/srv/release notes')
        q('#machine').select_option('pc')
        expect(q('.env-path')).to_have_text(PC_FOLDER)
        self.assertNotIn('workspace',[name for name,_ in self.calls])
        self.assertFalse(self.errors)

    def test_unavailable_and_server_permissions(self):
        page = self.page(self.playwright.chromium, 360)
        q = page.locator
        self.remote = dict(online=False, providers=[], models=[], folders=[])
        q('#machine').click()
        self.snap(page,'machine-narrow')
        q('#machine-menu [aria-label=Server]').click()
        expect(q('#pc-state')).to_have_text('Offline')
        q('#message').fill('Review the release notes.')
        expect(q('#send')).to_be_disabled()
        q('#message').press('Enter')
        self.snap(page,'offline-narrow')
        self.remote = dict(ONLINE, models=[])
        q('#pc-state').click()
        expect(q('#pc-state')).to_have_text('Unavailable')
        expect(q('#model option')).to_have_count(0)
        expect(q('#send')).to_be_disabled()
        self.remote = dict(ONLINE, models=[SERVER])
        q('#pc-state').click()
        expect(q('#pc-state')).to_have_text('Online')
        expect(q('#model')).to_have_value(SERVER['id'])
        expect(q('#send')).to_be_enabled()
        self.snap(page,'online-narrow')
        q('#provider').select_option('claude')
        expect(q('#permission')).to_have_value('read-only')
        expect(q('#send')).to_be_enabled()
        q('#permission').select_option('bypass')
        expect(q('#notice')).to_contain_text('Read-only or Workspace write')
        expect(q('#permission')).to_have_value('bypass')
        expect(q('#send')).to_be_disabled()
        q('#message').press('Enter')
        self.assertFalse(self.messages)
        q('#permission').select_option('workspace-write')
        expect(q('#notice')).to_be_hidden()
        expect(q('#send')).to_be_enabled()
        q('#send').click()
        expect(q('#header-machine')).to_have_text('linux.example.invalid · SSH')
        self.assertEqual(self.messages[0]['machine'],'server')
        self.assertEqual(self.messages[0]['permission'],'workspace-write')
        self.assertFalse(self.errors)

    def test_cloud_origin_and_stale_answers(self):
        self.chats.append(dict(id='old',title='Imported notes',source_machine='cloud',provider='codex',
                              status='idle',updated_at=1,messages=[],machine='mac'))
        page = self.page(self.playwright.chromium)
        q = page.locator
        q('.chat[data-machine=cloud]').click()
        expect(q('#machine')).to_be_enabled()
        expect(q('#machine')).to_have_value('mac')
        self.assertNotIn('server',[name for name,_ in self.calls])
        page.evaluate("""() => {
          const fetchNow=window.fetch;
          window.fetch=(url,options)=>url==='/api/server'
            ? new Promise(resolve=>window.release=()=>resolve(fetchNow(url,options)))
            : fetchNow(url,options);
        }""")
        q('#machine').select_option('server')
        q('#message').fill('Check status')
        expect(q('#pc-state')).to_have_text('Checking…')
        expect(q('#send')).to_be_disabled()
        q('#machine').select_option('pc')
        expect(q('#pc-state')).to_have_text('Online')
        q('#workspace').select_option(PC_FOLDER)
        page.evaluate('release()')
        page.evaluate('kestir.flushDrafts()')
        expect(q('#machine')).to_have_value('pc')
        expect(q('#workspace')).to_have_value(PC_FOLDER)
        expect(q('#model option')).to_have_count(1)
        self.assertFalse(self.errors)

    def test_https_does_not_offer_server(self):
        page = self.page(self.playwright.webkit, 360)
        page.goto('https://127.0.0.1/')
        expect(page.locator('#machine option[value=server]')).to_have_count(0)
        expect(page.locator('#server-identity')).to_be_hidden()
        self.assertNotIn('server', [name for name,_ in self.calls])
        self.assertFalse(self.errors)
