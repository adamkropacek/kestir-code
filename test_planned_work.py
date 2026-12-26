"""Plan handoff, execution scope, checkpoints and local Codex mode."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import core
import events
import live_run
import providers

ASTRA = "gpt-6.3-astra"
PLAN = ("1. Find where the contact import stops.\n"
        "2. Fix reading rows with an empty phone number.\n"
        "3. Verify the contact count after the import, including duplicates.")
REQUEST = "Fix the contact import. Rows without a phone number are currently dropped."
MODELS = [dict(id=ASTRA, name="GPT-6.3-Astra", efforts=["medium", "max", "ultra"])]


class Workflow(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=MODELS))
        self.enterContext(patch.object(providers, "WINDOWS", False))
        self.calls = []
        self.images = []
        self.proposal = PLAN
        self.ask_user = False
        self.go, self.started = threading.Event(), threading.Event()
        self.go.set()
        self.chat = core.Chat(self.home / 'state', self.provider)
        self.addCleanup(lambda: self.chat.close())
        self.addCleanup(self.go.set)

    def provider(self, name, text, history, image, cancel, *, options):
        self.calls.append((text, history, options))
        self.images.append(image)
        if self.ask_user:
            # Exercise the actual tool request, including the thread/turn check.
            sent = []
            client = live_run.Codex(sent.append, (text, None), dict(options, live_input=object()))
            client.thread, client.turn = "one", "two"
            return client.event(dict(id=9, method="item/tool/requestUserInput", params={
                "threadId":"one", "turnId":"two", "questions":[{"question":self.proposal}]}))
        if options.get("workflow") == "plan":
            return self.proposal
        self.started.set()
        if not self.go.wait(6):
            raise TimeoutError()
        if options.get("plan_from"):
            events.progress(options, {"type": "item.updated", "item": {"type": "todo_list", "items":
                [dict(text=step, status="completed") for step in PLAN.splitlines()]}})
        return "Verified on a copy."

    provider.live_input = True

    def send(self, **kw):
        args = dict(provider='codex', model=ASTRA, effort='max', permission='bypass',
                    text=REQUEST, request_id=uuid.uuid4().hex)
        return self.chat.submit(args | kw)

    def finish(self, cid):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing and not self.chat.pending, 5))
        return self.chat.detail(cid)['messages'][-1]

    def test_plan_question_stays_open(self):
        self.ask_user = True
        self.proposal = "Which file should I review?"
        draft = self.send(workflow="plan")
        answer = self.finish(draft["chat_id"])
        self.assertEqual(answer["status"], "waiting")
        self.assertEqual(answer["reply"], self.proposal)
        self.assertEqual(answer["run_info"]["reason"], "user_decision")
        with self.assertRaises(core.Problem):
            self.send(chat_id=draft["chat_id"],workflow="run",plan_from=draft["request_id"])
        self.assertFalse(answer.get("can_run_plan"))
        self.assertEqual(len(self.calls), 1)

    def test_preview_click_and_duplicate(self):
        draft = self.send(workflow="plan")
        cid, rid = draft["chat_id"], draft["request_id"]
        self.assertTrue(self.finish(cid)["can_run_plan"])
        self.assertEqual(self.chat.detail(cid)["permission"], "bypass")
        self.assertEqual(self.calls[0][-1]["permission"], "read-only")
        self.assertNotIn("live_input", self.calls[0][-1])
        run = dict(chat_id=cid, workflow="run", plan_from=rid, text="Run the plan.")
        req = self.send(**run)
        self.assertEqual(self.finish(cid)['status'], "done")
        self.assertEqual(self.send(**run, request_id=req["request_id"])["status"],"done")
        with self.assertRaises(core.Problem):
            self.send(**run)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][1], [(REQUEST, PLAN)])
        self.assertNotIn("persistent",self.calls[-1][-1])
        self.assertEqual(self.calls[-1][0],run["text"])
        self.assertEqual(self.calls[-1][-1]["permission"], "bypass")
        self.assertEqual(self.calls[-1][-1]["effort"], "max")
        self.assertEqual(self.chat.detail(cid)['effort'], "max")
        self.send(chat_id=cid, text="Quick question")
        self.assertNotIn("persistent", self.finish(cid))
        self.assertEqual(len(self.calls),3)

    def test_reference_images_cannot_be_silently_dropped(self):
        from test_multi_images import URIS, DATA
        preview=self.send(workflow="plan", images=URIS)
        cid=preview["chat_id"]
        self.finish(cid)
        args=dict(workflow="run", chat_id=cid, plan_from=preview["request_id"])
        with self.assertRaises(core.Problem):
            self.send(**args)
        self.send(**args, images=URIS)
        self.finish(cid)
        self.assertEqual(self.images,[DATA,DATA])
        self.assertNotIn(URIS[0],str(list(self.chat.db.iterdump())))
        self.send(chat_id=cid, text="Thanks")
        self.finish(cid)
        self.assertIsNone(self.images[-1])

    def test_direct_run_steer_and_restart(self):
        self.go.clear()
        req = self.send(workflow="run")
        cid, rid = req["chat_id"], req["request_id"]
        self.assertTrue(self.started.wait(4))
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0][:2],(REQUEST,[]))
        opts = self.calls[0][-1]
        self.assertNotIn("persistent",opts)
        self.assertEqual(opts["permission"],"bypass")
        self.assertFalse(events.read(rid).get("plan"))
        self.assertEqual(self.chat.detail(cid)["active_effort"], "max")
        self.send(chat_id=cid, text="Also keep contacts without an email address.")
        box = opts["live_input"]
        self.assertIn("email",box.take().text)
        box.resolve(True)
        events.progress(opts,dict(type="item.updated",item=dict(type="todo_list",explanation="Changed request.",
            items=[dict(text="Add a test without an email address",status="in_progress"),dict(text="Verify the result")])))
        self.assertEqual(self.chat.detail(cid)["messages"][0]["plan"][0]["status"],"in_progress")
        self.go.set()
        self.assertEqual(self.finish(cid)["plan_description"],"Changed request.")
        self.chat.close()
        events.forget_chat(cid, [rid])
        self.chat = core.Chat(self.home / 'state', self.provider)
        restored=self.finish(cid)
        self.assertEqual(restored["plan"][0]["text"],"Add a test without an email address")
        self.assertEqual(1,len(self.calls))

    def test_reject_stale_wrong_target_and_unknown_actions(self):
        first=self.send(workflow='plan')
        cid=first["chat_id"]
        self.finish(cid)
        src=dict(chat_id=cid,workflow='run',plan_from=first["request_id"])
        alt = self.home/'Other'
        alt.mkdir()
        other=self.send(workflow='plan')['chat_id']
        self.finish(other)
        for kw in [dict(chat_id=other), dict(workspace_id=self.chat.register_workspace(alt)["id"]),
                   dict(delivery="queue"),dict(request_id="phone_1"),dict(workflow="unsupported")]:
            with self.assertRaises(core.Problem):
                self.send(**(src | kw))
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.chat.detail(cid)['workspace_id'],'default')

    def test_no_execution_after_question_or_invalid_plan(self):
        for p in ["Which columns?", "No plan", "1. "+'x'*301, "1. Test\n\nUnrelated"]:
            self.proposal=p
            result=self.finish(self.send(workflow="plan")["chat_id"])
            self.assertEqual((result["status"],result["reply"]), ("done",p))
            self.assertFalse(self.started.is_set())
            self.assertNotIn("live_input",self.calls[-1][-1])
            self.assertNotIn("work_instructions",self.calls[-1][-1])
        self.assertEqual([o["permission"] for _,_,o in self.calls],["read-only"]*4)

    def test_claude_tasks_scope_and_fallback(self):
        req=self.send(provider="claude",model="",effort="medium",workflow="run",permission="read-only")
        cid=req['chat_id']
        self.finish(cid)
        opts=self.calls[-1][-1]
        self.assertNotIn("persistent",opts)
        self.assertEqual(opts["permission"],"read-only")
        self.assertNotIn("persistent",repr(self.chat.detail(cid)))
        self.assertNotIn("work_instructions",opts)
        self.assertEqual(opts["workflow"],"run")
        self.assertEqual(self.calls[0][:2],(REQUEST,[]))
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("Run plan",repr(self.chat.detail(cid)))

    def test_supplied_plan_and_undelivered_edits_never_replay(self):
        self.go.clear()
        req = self.send(text=PLAN,workflow="run")
        cid = req["chat_id"]
        self.assertTrue(self.started.wait(4))
        self.assertEqual(len(self.calls),1)
        change = dict(workflow="revise",chat_id=cid,provider="codex",plan_from=req["request_id"],
                      request_id=uuid.uuid4().hex,text="Add another test.")
        # A supplied prompt alone is not a provider plan. Edits become valid only
        # after an actual plan event on the live run.
        with self.assertRaises(core.Problem):
            self.chat.submit(change)
        events.progress(self.calls[-1][-1], dict(type="item.updated",item=dict(type="todo_list",
            items=[dict(text="Check the import", status="in_progress")])))
        self.assertEqual(self.chat.submit(change)["status"],"queued")
        self.assertEqual(self.chat.submit(change)["status"],"queued")
        box=self.calls[-1][-1]["live_input"]
        self.assertEqual(box.take().text,change["text"])
        box.resolve(False)
        self.go.set()
        self.assertEqual(self.finish(cid)["status"],"stopped")
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(core.Problem):
            self.chat.submit(change | dict(request_id="late"))

    def test_text_progress_is_not_a_second_answer(self):
        answer = "- [x] An actual deliverable"
        prefix = "- [>] Check\n- [ ] Confirm\n\n- [x] Check\n- [x] Confirm\n\n"
        for text in (answer, prefix+"Result", "<work_plan>\n- [x] Check\n</work_plan>\n"+answer):
            self.proposal = text
            cid = self.send(workflow="plan")["chat_id"]
            result = self.finish(cid)
            self.assertEqual(result["reply"], text)
            self.assertEqual(len(self.chat.detail(cid)["messages"]), 1)
            self.assertFalse(self.started.is_set())
        self.assertEqual(len(self.calls), 3)
        opts = dict(request_id=uuid.uuid4().hex)
        events.progress(opts,dict(type="commentary",text="- [>] Check\n- [ ] Confirm",complete=True))
        events.progress(opts,dict(type="commentary",text="- [x] Check\n- [x] Confirm",complete=True))
        self.assertEqual([s["status"] for s in events.read(opts["request_id"])["plan"]], ["completed"]*2)


    def test_protocol(self):
        for name,host,model,mode in [('codex','pc',ASTRA,'run'),('codex','mac','gpt-6.2-sol','run'),
                                      ('claude','mac','sonnet','run'),('codex','mac',ASTRA,'plan')]:
            args,body=providers.provider_request(name,"Test",[],None,dict(
                machine=host,model=model,workflow=mode,permission="read-only",effort="medium"))
            self.assertNotIn("persistent",repr(args))
            self.assertNotIn("work_instructions",repr(body))
            if name=="codex":
                self.assertEqual(args[args.index("--sandbox")+1],"read-only")
                self.assertIn('model_reasoning_effort="medium"',args)
                self.assertEqual(body,b"Test")
        opts=dict(model=ASTRA,effort="max",workspace=str(self.home),machine="mac",workflow="run",
                  permission="workspace-write",request_id="sample")
        args,body=providers.provider_request("codex","Test",[],None,opts)
        self.assertIn('model_reasoning_effort="max"',args)
        self.assertIn("workspace-write",args)
        self.assertEqual(body,b"Test")
        opts.update(permission="bypass",live_input=object())
        for selected in ("persistent", "medium", None):
            sent=[]
            run=live_run.Codex(sent.append,("Test",None),opts)
            run.event(dict(id=1,result={}))
            self.assertNotIn("persistent",repr(sent))
            run.event(dict(id=2,result=dict(thread={"id":"abc"},model=ASTRA,reasoningEffort=selected)))
            self.assertEqual(sent[-1]["method"],"turn/start")
            self.assertEqual(sent[-1]["params"]["effort"], "max")
            self.assertEqual(sent[-1]["params"]["input"], [{"type":"text","text":"Test"}])
            self.assertEqual(sum(m.get("method")=="turn/start" for m in sent),1)


    def test_stop_and_recovery_with_public_checklist(self):
        self.go.clear()
        req=self.send(workflow="run")
        self.assertTrue(self.started.wait(4))
        cid=req["chat_id"]
        opts=self.calls[-1][-1]
        events.progress(opts,dict(type="commentary",text="- [x] Review the inputs\n- [>] Verify the export",complete=True))
        events.progress(opts,dict(type="item.completed",item={"type":"reasoning","text":"Never store me"}))
        self.chat.stop(dict(request_id=req['request_id']))
        self.go.set()
        result=self.finish(cid)
        self.assertEqual(result["status"],"stopped")
        self.assertEqual(result["plan"][1]["status"],"in_progress")
        self.send(chat_id=cid,text="Continue")
        self.finish(cid)
        self.assertEqual(self.calls[-1][1], [])
        self.assertEqual(result["plan"][1]["text"],"Verify the export")
        self.assertNotIn("Never store me",repr(self.calls[-1][1]))
        self.assertNotIn("Never store me",str(list(self.chat.db.iterdump())))


@unittest.skipIf(os.environ.get("CODEX_SANDBOX")=="seatbelt", "No local browser under seatbelt")
class PlanUI(unittest.TestCase):
    def test_preview_and_run(self):
        import test_browser as fixtures
        from playwright.sync_api import expect, sync_playwright
        browser=fixtures.BrowserTest()
        self.addCleanup(browser.doCleanups)
        browser.setUp()
        self.enterContext(patch.object(providers,"codex_models",return_value=MODELS))
        started,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        attachments=[]
        def provider(name,text,history,image,cancel,*,options):
            attachments.append(image)
            browser.calls.append((text,history,options))
            if options.get('workflow')=='plan':return PLAN
            if options.get('workflow')=='run':
                events.progress(options,dict(type="item.updated",item=dict(type="todo_list",
                    items=[dict(text=line,status="pending") for line in PLAN.splitlines()])))
                started.set()
                if release.is_set():
                    # Later mock runs also need to complete their own plan.
                    plan = events.read(options["request_id"])["plan"]
                    events.progress(options, dict(type="item.updated", item=dict(type="todo_list",
                        items=[dict(step, status="completed") for step in plan])))
                if not release.wait(25):raise TimeoutError()
            return "The import also passed for contacts without a phone number."
        provider.live_input=True
        browser.provider=provider
        directory=fixtures.QA/'plan'
        directory.mkdir(parents=True,exist_ok=True)
        pw=self.enterContext(sync_playwright())
        class Chrome:
            def launch(self,**kw):
                return pw.chromium.launch(channel="chrome",**kw)
        with browser.site(Chrome(),1320,840) as (page,server):
            q=page.locator
            try:
                expect(q("#permission")).to_have_value("read-only")
                q("#permission").select_option("bypass")
                expect(q("#permission")).to_have_value("bypass")
                q("#model").select_option(ASTRA)
                q("#effort").select_option("medium")
                q("#message").fill(REQUEST)
                expect(q("#plan-actions, #plan-only, #plan-run")).to_have_count(0)
                expect(q("#plan-commands")).to_be_hidden()
                q("#message").fill("/")
                q("#message").press("Escape")
                expect(q("#plan-commands")).to_be_hidden()
                q("#message").fill("/p")
                expect(q("#command-plan")).to_be_visible()
                expect(q("#command-run")).to_be_visible()
                page.screenshot(path=directory/'composer.png')
                q("#command-plan").click()
                expect(q("#message")).to_have_value("/plan ")
                self.assertFalse(browser.calls)
                q("#message").press("Enter")
                expect(q("#notice")).to_contain_text("Add a task")
                q("#message").fill("/plan "+REQUEST)
                page.route("**/api/messages", lambda r:r.fulfill(status=400,json={"error":"Try again"}),times=1)
                q("#send").click()
                expect(q("#message")).to_have_value("/plan "+REQUEST)
                expect(q("#notice")).to_contain_text("Try again")
                self.assertFalse(browser.calls)
                q("#message").press("Enter")
                expect(q(".run-proposal")).to_be_enabled()
                expect(q(".run-proposal")).to_have_attribute("title", "Carry out this plan. Uses the selected model and permissions.")
                page.screenshot(path=directory/'preview.png')
                self.assertEqual(len(browser.calls),1)
                self.assertEqual(browser.calls[0][2]["permission"],"read-only")
                q("#message").fill("Unsent note")
                expect(q(".run-proposal")).to_be_disabled()
                q("#message").fill("")
                q(".run-proposal").click()
                self.assertTrue(started.wait(5))
                expect(q(".work-plan li")).to_have_count(3)
                opts=browser.calls[-1][-1]
                self.assertTrue(opts["plan_from"])
                self.assertEqual(opts["permission"],"bypass")
                events.progress(opts,dict(type="item.updated",item=dict(type="todo_list",items=[
                    dict(text="Find the dropped rows",status="completed"),
                    dict(text="Also handle an empty email address",status="in_progress"),dict(text="Reload the whole file")])))
                expect(q(".work-plan [data-step=in_progress]")).to_contain_text("email")
                expect(q("#stop")).to_be_visible()
                q("#message").fill("/plan Check again")
                q("#send").click()
                expect(q("#notice")).to_contain_text("idle Codex or Claude")
                expect(q("#message")).to_have_value("/plan Check again")
                expect(q(".plan-heading")).to_contain_text("Updated plan")
                page.screenshot(path=directory/'running.png')
                q("#message").fill("Draft in progress")
                q(".edit-plan").click()
                expect(q("#plan-steps")).to_have_value("Also handle an empty email address\nReload the whole file")
                q("#plan-steps").fill("Handle an empty email address and phone number\nVerify duplicates")
                page.screenshot(path=directory/'edit.png')
                q("#submit-plan").click()
                expect(q("#edit-plan")).to_be_hidden()
                follow=opts["live_input"].take()
                self.assertIn("Verify duplicates",follow.text)
                opts["live_input"].resolve(True)
                expect(q("#queued")).to_be_hidden()
                self.assertEqual(q("#message").input_value(),"Draft in progress")
                q("#message").fill("")
                events.progress(opts,dict(type="item.updated",item=dict(type="todo_list",items=[
                    dict(text="Find the dropped rows",status="completed"),
                    dict(text="Handle an empty email address and phone number",status="in_progress"),
                    dict(text="Verify duplicates")])))
                expect(q(".work-plan")).to_contain_text("Verify duplicates")
                page.set_viewport_size(dict(width=390,height=812))
                expect(q("#sidebar")).to_be_hidden()
                browser.guard_view(page)
                page.screenshot(path=directory/'compact.png')
                events.progress(opts,dict(type="item.updated",item=dict(type="todo_list",items=[
                    dict(text=text,status="completed") for text in
                    ("Find the dropped rows","Handle an empty email address and phone number","Verify duplicates")])))
                release.set()
                expect(q("#stop")).to_be_hidden()
                q("#message").fill("/")
                q("#message").press("ArrowDown")
                q("#message").press("Tab")
                expect(q("#message")).to_have_value("/plan-run ")
                q("#message").fill("/plan-run "+"Repeat the test with duplicates.")
                browser.guard_view(page)
                page.screenshot(path=directory/'narrow.png')
                q("#send").click()
                expect(q("#thread .turn[data-status=done]")).to_have_count(4)
                self.assertEqual(len(browser.calls),3)
                self.assertEqual(browser.calls[-1][0],"Plan & run\n\nRepeat the test with duplicates.")
                self.assertEqual(browser.calls[-1][-1]["permission"],"bypass")
                self.assertNotIn("plan_from",browser.calls[-1][-1])
                q("#message").fill("Thanks")
                q("#message").press("Enter")
                expect(q("#thread .turn[data-status=done]")).to_have_count(5)
                self.assertNotIn("workflow",browser.calls[-1][-1])
                def attach():
                    q("#file").set_input_files({"name":"example.png", "mimeType":"image/png", "buffer":fixtures.PNG})
                    expect(q("#attachment .shot")).to_have_count(1)
                for reload in (False,True):
                    q("#message").fill("Check the attached sample.")
                    q("#message").fill("/plan "+q("#message").input_value())
                    attach()
                    q("#send").click()
                    button=q(".turn:last-child .run-proposal")
                    expect(button).to_contain_text("Run plan with 1 image")
                    if reload:
                        cid=browser.calls[-1][-1]["chat_id"]
                        page.reload()
                        page.evaluate("cid=>kestir.openChat(cid)",cid)
                        expect(button).to_contain_text("Reattach 1 image")
                        attach()
                        expect(button).to_contain_text("Run plan with 1 image")
                    button.click()
                    expect(q("#thread .turn[data-status=done]")).to_have_count(9 if reload else 7)
                    self.assertEqual(attachments[-2:], [fixtures.PNG,fixtures.PNG])
                    expect(q("#attachment")).to_be_hidden()
            finally:
                release.set()
