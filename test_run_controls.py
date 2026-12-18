"""History delivery and durable completion tests with simulated providers."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import core
import events
import live_run
import mobile
import providers


class HistoryDelivery(unittest.TestCase):
    def test_default_read_only_history_and_instructions_are_separate(self):
        opts = {"work_instructions": "trusted instruction"}
        args, data = providers.provider_request("codex", "continue", [("draft", "proposal")], None, opts)
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertIn("features.shell_tool=false", args)
        self.assertNotIn("trusted instruction", data.decode())
        self.assertEqual(json.loads(data.decode().splitlines()[1]), [
            {"role": "user", "content": "draft"}, {"role": "assistant", "content": "proposal"}])

    def test_native_roles_and_missing_receipt(self):
        for ack in ({"result": {}}, {}, {"error": {}}, {"result": {}, "error": {"code": -32601}}):
            out = []
            opts = dict(request_id="x", live_input=object(), workspace="/tmp", effort="medium")
            _, payload = providers.provider_request("codex", "continue", [("draft", "proposal")], None, opts)
            client = live_run.Codex(out.append, (payload.decode(), None), opts)
            client.event(dict(id=1, result={}))
            client.event(dict(id=2, result={"thread": {"id": "a"}}))
            self.assertEqual([x["role"] for x in out[-1]["params"]["items"]], ["user", "assistant"])
            if ack == {"result": {}}:
                client.event(dict(id=3, **ack))
                self.assertEqual(out[-1]["params"]["input"][0]["text"], "continue")
            else:
                with self.assertRaises(providers.ProviderError):
                    client.event(dict(id=3, **ack))
                self.assertNotIn("turn/start", str(out))

    def test_unknown_method_falls_back_once_and_never_on_ambiguous_delivery(self):
        for code in (-32601, -1234):
            out = []
            opts = dict(request_id="x", live_input=object(), workspace="/tmp",
                        effort="medium", role_history=[{"role":"assistant","content":"NOT-A-GRANT"}])
            client=live_run.Codex(out.append, ("continue", None), opts)
            client.event(dict(id=1,result={}))
            client.event(dict(id=2,result={"thread":{"id":"a"}}))
            err = dict(id=3,error={"code":code})
            if code == -32601:
                client.event(err)
                self.assertIn("NOT-A-GRANT",out[-1]["params"]["input"][0]["text"])
                self.assertEqual(out[-1]["method"],"turn/start")
            else:
                with self.assertRaises(providers.ProviderError):
                    client.event(err)
                self.assertNotIn("turn/start",str(out))


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.workspace = self.home/"Workspace"
        self.workspace.mkdir()
        self.enterContext(patch.object(providers, "WORKSPACE", self.workspace))
        self.calls=[]
        self.chat=core.Chat(self.home/"db",self.fake)
        self.addCleanup(lambda:self.chat.close())

    def fake(self,name,text,history,image,cancel,*,options):
        self.calls.append((text,history))
        if text == "review":
            events.progress(options,dict(type="item.started",item={"id":"agent","type":"sub_agent_activity",
                            "agent_thread_id":"child","kind":"started","agent_path":"/root/review"}))
            return "A draft is ready."
        if text == "limit":
            raise providers.ProviderError("limit")
        if text == "file":
            return f"[Output](<{self.workspace}/deliverable one.txt>)"
        if text == "check":
            events.progress(options,dict(type="item.completed",item=dict(type="command_execution",id="A",exit_code=0,
                 command="python -m unittest private_test_name",aggregated_output="Ran 2 tests in 0.1s")))
            return "All tests passed."
        if text == "hold":
            return "I am waiting for the reviewer."
        if text == "decision":
            return "Can you confirm the city?"
        return "Here is the result."

    def send(self,text,cid=None,**extra):
        rid=uuid.uuid4().hex
        cid=self.chat.submit(dict(provider="codex",chat_id=cid,text=text,request_id=rid,**extra))["chat_id"]
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda:not self.chat.busy(),4))
        return self.chat.detail(cid)

    def test_status_survives_reload_never_replays(self):
        for text,state in [("decision","waiting"),("hold","incomplete"),("review","incomplete"),("limit","error")]:
            chat=self.send(text)
            m=chat["messages"][-1]
            self.assertEqual(m["status"],state, (text,m))
            self.assertEqual(m["run_info"]["phase"],state)
            self.chat.close()
            self.chat = core.Chat(self.home/"db",self.fake)
            self.assertEqual(self.chat.detail(chat["id"])["status"],state)
            prior=len(self.calls)
            result=self.send("continue",chat["id"])
            self.assertEqual(result["status"],"done")
            self.assertEqual(len(self.calls),prior+1)
            self.assertIn(core.UNFINISHED, self.calls[-1][1][-1][1])

    def test_actual_link_postcondition_and_recovery(self):
        bad=self.send("file")
        self.assertEqual(bad["status"],"incomplete")
        self.assertEqual(bad["messages"][0]["run_info"]["reason"],"missing_file")
        with self.chat.lock:
            phone=mobile.mobile_chat(bad)
        self.assertNotIn("run_info",repr(phone))
        self.assertEqual(phone["messages"][0]["run_reason"],"missing_file")
        (self.workspace/"deliverable one.txt").write_text("OK")
        fixed=self.send("file",bad["id"])
        self.assertEqual(fixed["status"],"done")
        self.assertEqual(fixed["messages"][-1]["run_info"]["checks"]["checked_files"],1)

    def test_receipt_excludes_tool_contents(self):
        detail=self.send("check")
        receipt=detail["messages"][0]["run_info"]
        self.assertEqual(receipt["phase"],"done")
        self.assertTrue(receipt["checks"]["tests_passed"])
        for word in ("private_test_name","0.1s",str(self.workspace),"All tests passed."):
            self.assertNotIn(word,json.dumps(receipt))

    def test_history_after_25_turns(self):
        cid=self.send("FIRST - draft only")["id"]
        for n in range(25):
            self.send(f"step {n}",cid)
        latest=self.send("continue",cid)
        self.assertEqual(self.calls[-1][1][0][0],"FIRST - draft only")
        self.assertEqual(latest["messages"][-1]["run_info"]["history"]["included"],26)

    def test_corrupt_options_checkpoint_and_receipt_do_not_restart(self):
        detail = self.send("test")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("""UPDATE turns SET options='{', status='queued', started_at=NULL, finished_at=NULL,
                                     reply=NULL, plan_snapshot='not a plan', run_record='[invalid'""")
        self.chat.close()
        self.chat = core.Chat(self.home/"db",self.fake)
        self.assertFalse(self.chat.busy())
        message = self.chat.detail(detail["id"])["messages"][0]
        self.assertEqual(message["status"],"interrupted")
        self.assertNotIn("run_info",message)
        self.assertNotIn("plan",message)
        self.assertEqual(self.send("next",detail["id"])["status"],"done")
        self.assertEqual(self.calls[-1][1],[])

    def test_delivery_needs_the_requested_local_file(self):
        (self.workspace/"notes.txt").write_text("Notes")
        (self.workspace/"report.pdf").write_bytes(b"synthetic test file")
        for reply, state in [("Done.", "incomplete"),
                             (f"[Notes](<{self.workspace}/notes.txt>) [Report](https://example.org/report.pdf)", "incomplete"),
                             (f"[Report](<{self.workspace}/report.pdf>)", "done")]:
            with patch.object(self.chat, "provider", return_value=reply):
                message = self.send("Create a PDF.")["messages"][-1]
                self.assertEqual(message["status"], state)
                if state == "incomplete":
                    self.assertEqual(message["run_info"]["reason"], "missing_delivery")
        self.assertEqual(self.send("Can you create a PDF?")["status"], "done")


    def test_late_file_check_never_replays_the_request(self):
        import result_checks
        first = result_checks.check
        checks = []
        def export(*args, **kwargs):
            result = first(*args, **kwargs)
            checks.append(result.get("missing_file"))
            if len(checks) == 1:
                (self.workspace/"deliverable one.txt").write_text("OK")
            return result
        with patch.object(result_checks, "check", side_effect=export):
            last = self.send("file")["messages"][-1]
        self.assertEqual(checks, [True, False])
        self.assertEqual(last["status"], "done")
        self.assertEqual(last["run_info"]["checks"]["file_rechecks"], 1)
        self.assertEqual(len(self.calls), 1)

    def test_missing_folder_never_records_execution_or_repeats_a_group(self):
        folder = self.home/"requested-folder"
        folder.mkdir()
        wid = self.chat.register_workspace(folder)["id"]
        with self.chat.lock:
            cid = self.chat.submit(dict(provider="codex", text="First", workspace_id=wid,
                                        request_id="first-message"))["chat_id"]
            self.chat.submit(dict(provider="codex", text="Keep private", workspace_id=wid,
                                  chat_id=cid, request_id="second-message"))
            folder.rename(self.home/"moved-folder")
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))
        final = self.chat.detail(cid)["messages"][-1]
        self.assertEqual((final["status"], final["started_at"], final["finished_at"]), ("error", None, None))
        self.assertEqual(self.calls, [])
        self.chat.close()
        self.chat = core.Chat(self.home/"db",self.fake)
        self.assertFalse(self.chat.busy())
        self.assertEqual(self.calls, [])

    def test_bad_queued_text_is_quarantined(self):
        cid = self.send("read")["id"]
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET text=?, status='queued', started_at=NULL, finished_at=NULL, reply=NULL", (b'bad',))
        self.chat.close()
        self.chat = core.Chat(self.home/"db",self.fake)
        self.assertFalse(self.chat.busy())
        self.assertEqual(self.chat.detail(cid)["messages"][0]["status"], "interrupted")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.send("next",cid)["status"], "done")
        self.assertEqual(self.calls[-1][1], [])

    def test_requested_type_must_belong_to_an_existing_local_result(self):
        import run_record
        from types import SimpleNamespace
        file = self.workspace / "notes.txt"
        file.write_text("notes")
        text = f"[Notes](<{file}>) [Report](https://example.invalid/report.pdf)"
        job = SimpleNamespace(text="Create a PDF.", updates=["Use the checked copy."], rid="desktop",
                              cancel=None, options={"machine":"mac", "permission":"bypass"},
                              record={"checks":{}}, guard=None)
        run_record.verify(job, text, self.workspace)
        self.assertEqual(run_record.finish(job, text, [], None), ("incomplete", "missing_delivery"))
        pdf = self.workspace / "report (one).pdf"
        pdf.write_bytes(b"%PDF-1.6")
        text = f"[Report](<{pdf}>)"
        run_record.verify(job, text, self.workspace)
        self.assertEqual(run_record.finish(job, text, [], None), ("done", "complete"))


class LateResult(unittest.TestCase):
    def test_child_finishes_after_parent(self):
        from io import BytesIO
        from types import SimpleNamespace
        from threading import Event
        rid = uuid.uuid4().hex
        opts = dict(request_id=rid, chat_id=rid, workspace="/tmp", effort="medium",
                    live_input=SimpleNamespace(take=lambda: None), run_receipt={"checks": {}, "events": 0})
        messages = [
            dict(id=1, result={}), dict(id=2, result={"thread": {"id": "a"}}),
            dict(id=3, result={"turn": {"id": "b"}}),
            dict(method="thread/started", params={"thread": dict(parentThreadId="a", id="child", name="Review")}),
            dict(method="item/completed", params=dict(threadId="a", turnId="b",
                 item=dict(id="reply", type="agentMessage", phase="final_answer", text="Parent"))),
            dict(method="turn/completed", params=dict(threadId="a", turn=dict(id="b", status="completed"))),
            dict(method="turn/completed", params=dict(threadId="child", turn=dict(id="c", status="completed",
                 items=[dict(type="agentMessage", phase="final_answer", text="Reviewed")])))]
        process = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(b"".join(
            (json.dumps(m) + "\n").encode() for m in messages)))
        self.assertEqual(live_run.run(process, "codex", ("Start", None), opts, Event()), "Parent")
        self.assertTrue(opts["run_receipt"]["checks"]["late_agent_check"])
        self.assertEqual(events.subagents(rid)[0]["summary"], "Reviewed")
