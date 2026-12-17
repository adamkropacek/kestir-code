"""Desktop session selection, durable drafts and transport routing. No paid calls."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import core
import mobile
import pc
import providers
import test_browser

MODELS = [
    dict(id="gpt-6.3-astra", name="GPT-6.3-Astra", efforts=list(providers.CODEX_EFFORTS)),
    dict(id="gpt-6-luna", name="GPT-6-Luna", efforts=list(providers.CODEX_EFFORTS[:-1])),
]
FOLDER = r"C:\Projects\Release"
ONLINE = dict(online=True, providers=["codex", "claude"], models=MODELS, folders=[FOLDER])


class Sessions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "codex_models", return_value=MODELS))

    def test_persistence_restart_and_mobile_isolation(self):
        chat = core.Chat(self.root, lambda *args: "test")
        body = dict(text="draft", provider="codex", machine="pc", pc_workspace=FOLDER,
                    model="gpt-6.3-astra", effort="ultra", permission="read-only")
        try:
            chat.save_draft(body | dict(draft_id="new"))
            chat.pc_info = ONLINE
            cid = chat.submit(body | dict(request_id="r", text="chat"))["chat_id"]
        finally:
            chat.close()
        chat = core.Chat(self.root, lambda *args: "test")
        self.addCleanup(chat.close)
        reloaded = chat.drafts()["drafts"][0]
        self.assertEqual(body, {k:reloaded[k] for k in body})
        for row in (chat.detail(cid), chat.branch({"chat_id": cid})):
            for k in ("permission","effort","model","pc_workspace","machine"):
                self.assertEqual(body[k], row[k])
            phone = mobile.mobile_chat(row)
            self.assertTrue(phone["phone_locked"])
            self.assertNotIn("pc_workspace",phone)
            with self.assertRaises(core.Problem):
                mobile.chat_route(chat, "/api/messages", dict(chat_id=row["id"], text="no", provider="codex", request_id="no"))
        for path in ("/api/pc","/api/pc-folder","/api/models"):
            with self.assertRaises(core.Problem):
                mobile.chat_route(chat,path,None)
        self.assertNotIn("pc_workspace", mobile.mobile_chat(chat.detail(cid)))

    def test_snapshots_and_no_local_fallback(self):
        first, release = threading.Event(), threading.Event()
        def gated(*a, **kw):
            first.set()
            release.wait(5)
            return "PC done"
        with patch("pc.run",side_effect=gated) as remote, patch("providers._invoke",return_value="Mac done") as local:
            chat = core.Chat(self.root, core.native_provider)
            try:
                request = dict(provider="codex", request_id="pc1", text="test", machine="pc", model="gpt-6-luna",
                               pc_workspace=FOLDER, effort="max")
                with self.assertRaises(core.Problem):
                    chat.submit(request)
                self.assertFalse(chat.list_chats()["chats"])
                chat.pc_info=ONLINE
                cid = chat.submit(request)["chat_id"]
                self.assertTrue(first.wait(2))
                chat.submit(dict(request, chat_id=cid, request_id="pc2", effort="high"))
                chat.edit(cid,dict(machine="mac", effort="medium"))
                release.set()
                with chat.lock:
                    self.assertTrue(chat.lock.wait_for(lambda:not chat.busy(),timeout=3))
                self.assertFalse(local.called)
                self.assertEqual([(c.kwargs['options']['workspace'],c.kwargs['options']['effort'])
                                  for c in remote.call_args_list], [(FOLDER,'max'),(FOLDER,'high')])
                self.assertEqual(chat.detail(cid)["machine"],"mac")
                with self.assertRaises(core.Problem):
                    chat.edit(cid,dict(effort="ultra"))
                self.assertEqual(chat.detail(cid)["effort"],"medium")
                with self.assertRaises(core.Problem):
                    chat.edit(cid,dict(pc_workspace="/Users/test"))
                with self.assertRaises(core.Problem):
                    chat.submit(dict(request,request_id="bad",model="not-a-model"))
                self.assertFalse(local.called)
            finally:
                release.set()
                chat.close()

    def test_cli_args_and_catalog(self):
        opts = dict(model="gpt-6.3-astra",effort="ultra",permission="read-only")
        args, data = providers.provider_request("codex","Hello",[],None,opts)
        self.assertEqual("gpt-6.3-astra",args[args.index("--model")+1])
        self.assertIn('model_reasoning_effort="ultra"',args)
        self.assertEqual(data,b'Hello')
        with self.assertRaises(ValueError):
            providers.provider_request("claude","Hello",[],None,opts)


class SessionUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(providers, "codex_models",return_value=MODELS))
        self.enterContext(patch("core.socket.gethostname", return_value="MacBook-Pro"))
        (test_browser.QA / "session-settings").mkdir(exist_ok=True,parents=True)

    def test_fast_chat_switch_and_restart(self):
        with self.site(self.playwright.webkit,1400,850) as (p,server):
            q=p.locator
            a=server.chat.submit(dict(request_id="first",text="First conversation",provider="codex"))["chat_id"]
            b=server.chat.submit(dict(request_id="second",text="Second conversation",provider="codex"))["chat_id"]
            p.evaluate("kestir.reload()")
            p.evaluate("id=>kestir.openChat(id)",a)
            expect(q("#permission")).to_be_enabled()
            p.evaluate("""other => {
              const real=window.fetch;
              window.fetch=async (url,options)=>{
                if (url.includes('/api/chats/') && options?.method==='POST')
                  await new Promise(done=>setTimeout(done,80));
                return real(url,options)
              };
              for (const [id,value] of [['permission','workspace-write'],['effort','ultra'],['model','gpt-6-luna'],['effort','max']]) {
                const f=document.getElementById(id); f.value=value; f.dispatchEvent(new Event('change'));
              }
              kestir.openChat(other);
            }""",b)
            expect(q("#effort")).to_have_value("medium")
            expect(q("#permission")).to_be_enabled()
            q("#effort").select_option("low")
            p.evaluate("kestir.flushDrafts()")
            self.assertEqual(server.chat.detail(a)["effort"],"max")
            self.assertEqual(server.chat.detail(a)["permission"],"workspace-write")
            self.assertEqual(server.chat.detail(b)["effort"],"low")
            p.reload()
            p.evaluate("id=>kestir.openChat(id)",a)
            expect(q("#effort-face")).to_have_text("Max")
            expect(q("#model-face")).to_have_text("GPT-6-Luna")
            expect(q("#effort option")).to_have_count(5)
            expect(q("#permission-face")).to_have_text("Workspace write")
            q("#message").fill("Follow up")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(2)
            self.assertEqual(self.calls[-1][4]["model"],"gpt-6-luna")
            self.assertEqual(self.calls[-1][4]["effort"],"max")

    def test_pc_picker_and_draft(self):
        with self.site(self.playwright.webkit,1380,840) as (p,server):
            q=p.locator
            server.chat.pc_info=ONLINE
            server.chat.pc_checked=time.monotonic()
            folder=self.root/"Project"
            folder.mkdir()
            registered=server.chat.register_workspace(folder)
            p.add_init_script("""window.webkit={messageHandlers:{chooseFolder:{postMessage(){window.requested=true}}}}""")
            p.reload()
            expect(q('#workspace')).to_be_enabled()
            q("#workspace").click()
            test_browser.BrowserTest.snap(p,"session-settings/workspace")
            q("#workspace-menu [aria-label^=Choose]").click()
            self.assertTrue(p.evaluate("window.requested"))
            p.evaluate("item=>kestirFolderChosen(item)",registered)
            expect(q("#workspace-face")).to_have_text("Project")
            q("#machine").click()
            test_browser.BrowserTest.snap(p,"session-settings/machine")
            q("#machine-menu [aria-label=PC]").click()
            expect(q("#pc-state")).to_have_text("Online")
            expect(q('#workspace')).to_have_value('default')
            expect(q('#workspace-face')).to_have_text('PC workspace')
            expect(q('#workspace')).to_have_attribute('title','Default folder on PC · Files are not synced with this Mac')
            q('#workspace').select_option(FOLDER)
            q('#effort').select_option('ultra')
            q('#permission').select_option('workspace-write')
            q('#message').fill('Windows question')
            q('#new-chat').click()
            expect(q('#machine')).to_have_value('mac')
            q('#message').fill('Separate Mac draft')
            p.evaluate('kestir.flushDrafts()')
            p.evaluate('sessionStorage.clear()')
            p.reload()
            q('.draft-open').filter(has_text='Windows question').click()
            expect(q('#workspace-face')).to_have_text('Release')
            expect(q('#pc-state')).to_have_text('Online')
            expect(q('#effort-face')).to_have_text('Ultra')
            expect(q('#permission-face')).to_have_text('Workspace write')
            q('#machine').select_option('mac')
            expect(q('#workspace-face')).to_have_text('Project')
            q('#machine').select_option('pc')
            expect(q('#workspace')).to_have_value(FOLDER)
            q('#model').click()
            test_browser.BrowserTest.snap(p,"session-settings/models")
            p.keyboard.press('Escape')
            q('#send').click()
            expect(q('#thread .reply')).to_have_count(1)
            expect(q("#chats .chat[data-machine=pc] .host-mark use")).to_have_attribute("href","#windows-pc")
            opt=self.calls[-1][4]
            self.assertEqual((opt['machine'],opt['workspace'],opt['effort']),('pc',FOLDER,'ultra'))
            q('#machine').select_option('mac')
            expect(q('#workspace-face')).to_have_text('Project')
            q('#message').fill('Local follow-up')
            q('#send').click()
            expect(q('#thread .reply')).to_have_count(2)
            self.assertEqual(self.calls[-1][4]['workspace'],str(folder.resolve()))

    def test_offline_never_dispatched(self):
        with self.site(self.playwright.chromium,1220,820) as (p,server):
            q=p.locator
            q('#machine').select_option("pc")
            expect(q('#pc-state')).to_have_text("Offline")
            q('#message').fill('Do not dispatch')
            expect(q('#send')).to_be_disabled()
            q('#message').press('Enter')
            p.evaluate('kestir.flushDrafts()')
            self.assertEqual(server.chat.drafts()['drafts'][0]['machine'],'pc')
            self.assertEqual(self.calls,[])
