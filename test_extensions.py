"""Integrated standalone checks. Synthetic fixtures, no network beyond loopback."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from playwright.sync_api import expect
import test_browser
import core
import events
import extensions
import bridge
from sources import title_for


class Extensions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()
        self.server = self.enterContext(core.make_server(state_dir=self.path/"state",provider=lambda *a:"ok",port=0))
        extensions.start(self.server)
        self.addCleanup(extensions.stop, self.server)

    def call(self, endpoint, body=None):
        return extensions.route(self.server, "POST" if body is not None else "GET",
                                "/api/"+endpoint, body or {})

    def test_title(self):
        self.assertEqual(title_for("  Please update   search\nfilters. "), "Update search filters.")
        self.assertLessEqual(len(title_for("sample prompt "*40)), 48)
        self.assertNotIn("?x", title_for("Check https://example.test?x=abc"))

    def test_hidden_sidebar_is_bounded_and_survives_restart(self):
        keys = ['group:Studio', '["mac","default","Laptop"]']
        self.call("preferences", dict(hiddenSidebar=keys))
        extensions.stop(self.server)
        extensions.start(self.server)
        for invalid in ("Studio", [1], [""], ["a"*4097], ["a"]*2049, ["a"*4096]*65):
            with self.assertRaises(core.Problem):
                self.call("preferences", dict(hiddenSidebar=invalid))
        self.assertEqual(self.call("preferences")["hiddenSidebar"], keys)
        self.assertEqual(self.call("preferences", dict(hiddenSidebar=[]))["hiddenSidebar"], [])

    def test_enabled_and_appearance_survive_restart(self):
        self.assertEqual(len(self.call("loops")["loops"]),4)
        self.assertEqual(self.call("preferences"),{})
        self.call("preferences",dict(font="17",width=316,theme="dark",accent="sand"))
        with self.assertRaises(core.Problem):
            self.call("preferences",dict(theme="grey"))
        self.call("loops",{"id":"drafts","enabled":False})
        extensions.stop(self.server)
        extensions.start(self.server)
        self.assertEqual(self.call("preferences")["width"],316)
        self.assertEqual(self.call("preferences")["theme"],"dark")
        self.assertFalse(next(x for x in self.call("loops")["loops"] if x["id"]=="drafts")["enabled"])
        self.assertTrue(next(x for x in self.call("loops",dict(id="turns",run=True))["loops"] if x["id"]=="turns")["last_run"])

    def test_capability_is_required_for_native(self):
        with self.assertRaises(ValueError):
            core.make_server(state_dir=self.path/"unsafe",port=0)

    def test_phone_enable_has_no_implicit_side_effect(self):
        with patch.object(bridge,"PrivatePhone") as phone:
            self.assertFalse(self.call("phone")["enabled"])
            with self.assertRaises(core.Problem):
                self.call("phone",dict(action="renew"))
            phone.assert_not_called()
            phone.return_value.status.return_value={"enabled":True}
            self.assertTrue(self.call("phone",dict(enabled=True))["enabled"])
            self.assertTrue(self.call("phone",dict(action="renew"))["enabled"])
            phone.return_value.renew.assert_called_once()
            phone.assert_called_once_with(self.server)
            self.call("phone",dict(enabled=False))
            phone.return_value.close.assert_called_once()

    def test_no_takeover_of_existing_mapping(self):
        with patch.object(bridge,"mapping",return_value={"TCP":{"9443":{}}}),patch.object(bridge.mobile,"enable") as enable:
            with self.assertRaises(core.Problem): self.call("phone",{"enabled":True})
            enable.assert_not_called()
        self.assertTrue(bridge.matches({"Foreground":{"test":{"Web":{"host:9443":{"Handlers":{"/":{"Proxy":bridge.TARGET}}}}}}},"host:9443"))

    def test_chat_permission_and_telemetry(self):
        chat=self.server.chat
        cid=chat.submit(dict(request_id="first",text="first",provider="codex",permission="bypass"))["chat_id"]
        self.assertEqual(chat.detail(cid)["permission"],"bypass")
        chat.submit(dict(request_id="second",text="second",provider="codex",chat_id=cid))
        with chat.lock:
            self.assertEqual([json.loads(r[0])["permission"] for r in chat.db.execute("SELECT options FROM turns ORDER BY seq")],["bypass","bypass"])
        options={"chat_id":cid,"request_id":"first"}
        events.progress(options,{"type":"item.started","item":{"type":"command_execution","command":"do-not-emit"}})
        events.progress(options,{"type":"turn.completed","usage":{"input_tokens":65,"model_context_window":130}})
        record=self.call("activity")
        self.assertEqual(record["stats"]["total"],2)
        self.assertNotIn("do-not-emit",json.dumps(record))
        self.assertTrue(any(x["label"]=="Run command" for x in record["events"]))
        self.assertEqual(self.call("progress/first")["tokens"],65)
        events.progress(options, {"type": "item.started", "item": {
            "type": "command_execution", "command": "git status", "id": "command-2"}})
        for data in (self.call("progress/first"), chat.detail(cid)["messages"][0]):
            self.assertEqual(data["tool_details"][-2:], ["", "git status"])
            self.assertEqual(len(data["tool_details"]), len(data["tools"]))
        self.assertNotIn("git status", json.dumps(self.call("activity")))

    def test_activity_and_progress_deltas(self):
        chat = self.server.chat
        cid = chat.submit(dict(request_id="delta", text="query", provider="codex"))["chat_id"]
        options = dict(chat_id=cid, request_id="delta")
        item = dict(type="command_execution", id="tool-d", command="git status")
        events.progress(options, dict(type="item.started", item=item))
        with patch.object(chat, "list_chats", side_effect=AssertionError):
            data = self.call("activity")
            self.assertEqual(set(data["chats"][0]), {"title", "id"})
        path = "progress/delta/since/0"
        first = self.call(path)
        since = path + "/actions/" + first["actions_revision"]
        small = self.call(since)
        self.assertTrue(small["actions_unchanged"])
        self.assertNotIn("tool_details", small)
        events.progress(options, dict(type="item.completed", item=dict(item, exit_code=0)))
        final = self.call(since)
        self.assertNotEqual(first["actions_revision"], final["actions_revision"])
        self.assertIsNotNone(final["tool_timings"][-1]["finished_at"])

    def test_import_idempotent(self):
        payload={"version":1,"chats":[{"id":"legacy","title":"Sample","provider":"claude","messages":[{"text":"Q","reply":"A","created_at":1700000000000}]}]}
        self.assertEqual(self.call("import",payload)["imported"],1)
        self.assertEqual(self.call("import",payload)["skipped"],1)
        self.assertEqual(self.call("activity")["stats"]["completed"],1)


class Views(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def test_phone_qr_renew_disconnect(self):
        with self.site(self.playwright.webkit,1250,810) as (p,server), patch.object(bridge,"PrivatePhone") as phone:
            p.on("dialog",lambda d:d.accept())
            settings = dict(enabled=True, paired=False, url="https://test.demo.ts.net:9443/",
                            code="00000000", expires_at=core.now()+300000,
                            qr="data:image/png;base64,"+test_browser.base64.b64encode(test_browser.PNG).decode())
            phone.return_value.status.side_effect=lambda: dict(settings)
            phone.return_value.renew.side_effect=lambda:settings.update(code="12345678")
            p.locator("#show-more").click()
            p.get_by_role("button",name="Enable private access").click()
            expect(p.locator("#phone-qr")).to_be_visible()
            expect(p.locator("#phone-code")).to_have_text("00000000")
            p.get_by_role("button",name="New code").click()
            expect(p.locator("#phone-code")).to_have_text("12345678")
            phone.assert_called_once()
            settings.update(paired=True)
            settings.pop("code")
            expect(p.locator("#phone-paired")).to_be_visible(timeout=6000)
            expect(p.locator("#phone-code")).to_have_count(0)
            expect(p.locator("#phone-qr")).to_have_count(0)
            p.get_by_role("button",name="Disable access").click()
            expect(p.get_by_role("button",name="Enable private access")).to_be_visible()
            phone.return_value.close.assert_called_once()

    def test_integrated_panels_and_ack(self):
        with self.site(self.playwright.chromium,1340,800,lose_ack=True) as (p,server):
            q=p.locator
            q("#show-files").click()
            q('[data-entry="notes.md"]').click()
            expect(q("#panel-content")).to_contain_text("Local release notes")
            q("#show-loops").click()
            expect(q("[data-loop]")).to_have_count(4)
            q('[data-loop="turns"] button').click()
            expect(q('[data-loop="turns"]')).to_contain_text("Last run")
            q("#show-more").click()
            expect(q("#panel-content")).to_contain_text("Enable private access")
            q("#accent").select_option("indigo")
            expect(q("#licenses")).to_have_count(0)
            p.get_by_role('button',name='About KESTIR CODE').click()
            q("#licenses summary").click()
            expect(q("#licenses pre")).to_contain_text("Apache License")
            p.keyboard.press('Escape')
            expect(q("#licenses")).to_have_count(0)
            payload={"version":1,"chats":[{"id":"archive","title":"Archived sample","provider":"claude","messages":[{"text":"Question","reply":"Answer","created_at":1700000000000}]}]}
            q("#history-file").set_input_files({"name":"qa.json","mimeType":"application/json","buffer":json.dumps(payload).encode()})
            expect(q("#import-result")).to_contain_text("Imported 1")
            expect(q("#chats")).to_contain_text("Archived sample")
            q("#show-more").click()
            q("#message").fill("First question")
            p.evaluate("""() => {
              document.getElementById('composer').requestSubmit();
              const field=document.getElementById('message');
              field.value='Next draft';
              field.dispatchEvent(new Event('input',{bubbles:true}));
            }""")
            expect(q("#thread .reply")).to_have_count(1)
            expect(q("#message")).to_have_value("Next draft")
            self.assertEqual(len(self.calls),1)
            self.assertEqual(len(self.requests),2)
            self.guard_view(p)

    def test_saved_context_after_reopening_and_switching(self):
        import providers
        models = [dict(id="codex-a",name="A",efforts=["high"],context=872000)]
        self.enterContext(patch.object(providers, "codex_models", return_value=models))
        with self.site(self.playwright.chromium,1150,770) as (p,server):
            q = p.locator
            with server.chat.lock, server.chat.db as db:
                for cid, tokens in (("saved",152817),("small",200),("missing",None)):
                    db.execute("INSERT INTO chats(id,title,provider,updated_at,model) VALUES (?,?,'codex',1,'codex-a')",(cid,cid))
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,context_tokens)
                               VALUES (?,?,randomblob(32),'Check this document',0,1,'done','Checked.',?)""",(cid,cid,tokens))
            p.reload()
            for cid, reading in (("saved","18%"),("small","<1%"),("missing","-"),("saved","18%")):
                q(f'.chat[data-chat-id="{cid}"]').click()
                expect(q("#context-usage")).to_have_text(reading)
                q("#context-usage").click()
                if cid == "saved":
                    expect(q("#context-reading")).to_have_text("152,817 of 872,000 tokens used (18%). 719,183 tokens remaining.")
                    p.screenshot(path=test_browser.QA/"saved-context.png")
                if cid == "missing":
                    expect(q("#context-reading")).to_contain_text("No saved count")
                q("#context-close").click()

    def test_live_progress_and_usage(self):
        import providers
        for engine in ("codex","claude"):
            models=[dict(id=engine+"-a",name="A",efforts=["high"],context=100),
                    dict(id=engine+"-b",name="B",efforts=["high"],context=500),
                    dict(id=engine+"-c",name="C",efforts=["high"])]
            self.enterContext(patch.object(providers,engine+"_models",return_value=models))
        with self.site(self.playwright.webkit,1150,770) as (p,server):
            q=p.locator
            q("#context-usage").click()
            expect(q("#context-reading")).to_contain_text("No token count")
            p.keyboard.press("Escape")
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("[data-status=running]")).to_have_count(1)
            options=self.calls[0][-1]
            events.progress(options,{"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"Partial reply"}}})
            events.progress(options,{"type":"turn.completed","usage":{"input_tokens":25,"model_context_window":50}})
            expect(q(".live")).to_have_text("Partial reply")
            expect(q("#context-usage")).to_have_text("25%")
            q("#stop").click()
            expect(q("[data-status=stopped]")).to_have_count(1)
            cid=p.evaluate("kestir.active")
            p.reload()
            q(f'.chat[data-chat-id="{cid}"]').click()
            expect(q("#context-usage")).to_have_text("25%")
            for width in (1150,390):
                p.set_viewport_size({"width":width,"height":770})
                for draft in ("Follow up",""):
                    q("#message").fill(draft)
                    expect(q("#composer-usage")).to_have_count(0)
                    q("#context-usage").click()
                    expect(q("#context-reading")).to_have_text("25 of 100 tokens used (25%). 75 tokens remaining.")
                    q("#context-close").click()
                    expect(q("#message")).to_have_value(draft)
            q("#model").select_option(index=1)
            expect(q("#context-usage")).to_have_text("5%")
            q("#model").select_option(index=2)
            expect(q("#context-usage")).to_have_text("25 tok")
            q("#model").select_option(index=0)
            expect(q("#context-usage")).to_have_text("25%")

if __name__=="__main__":
    unittest.main()
