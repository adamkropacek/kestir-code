"""Local protocol and dispatcher regression checks. Never start a real model."""
from contextlib import closing
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import core
import events
import live_run
import providers


class LiveDispatch(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "workspace"))
        self.started, self.release = threading.Event(), threading.Event()
        self.runs = []

        def provider(name, text, history, image, cancel, *, options):
            self.runs.append((name, text, history, image, options))
            if text == "original":
                self.started.set()
                if not self.release.wait(5):
                    raise AssertionError("run held too long")
            return "answer for " + text
        provider.live_input = True
        self.chat = self.enterContext(closing(core.Chat(self.home / 'state', provider)))
        self.addCleanup(self.release.set)
        self.cid = self.chat.submit(dict(provider='codex', text="original", request_id="first",
                                         permission="bypass"))["chat_id"]
        self.assertTrue(self.started.wait(2))
        self.inbox = self.runs[0][4]["live_input"]

    def add(self, rid, provider='codex', **kwargs):
        return self.chat.submit(dict(provider=provider, request_id=rid, text=rid,
                                     chat_id=self.cid, **kwargs))

    def finish(self):
        self.release.set()
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing and not self.chat.pending, 3))
        return self.chat.detail(self.cid)

    def test_three_messages_in_one_turn_and_explicit_queue(self):
        self.add("two")
        self.add("three")
        self.add("four", delivery="queue")
        self.add("five")
        for key in ("two", "three"):
            self.assertEqual(self.inbox.take().rid, key)
            self.assertIsNone(self.inbox.take())
            self.assertEqual(self.add(key)["status"], "sending")
            self.assertEqual(self.chat.stop(dict(request_id=key, only_if_queued=True))["status"], "sending")
            self.inbox.resolve(True)
            self.assertEqual(self.add(key)["status"], "steered")
        self.assertIsNone(self.inbox.take())
        data = self.finish()
        self.assertEqual([r[1] for r in self.runs], ["original", "four", "five"])
        self.assertEqual(self.runs[1][2], [])  # Never rebuild native history from UI rows.
        self.assertEqual([m["text"] for m in data["messages"]], ["original", "two", "three", "four", "five"])
        self.assertEqual(data["unread_request_id"], "five")
        self.assertEqual([m["reply"] for m in data["messages"][:3]], [None, None, "answer for original"])
        self.assertTrue(all(m["status"] == "done" for m in data["messages"]))

    def test_explicit_refusal_preserves_fifo_and_settings(self):
        self.add("two")
        self.add("three", provider="claude")
        self.add("four")
        self.assertEqual(self.inbox.take().rid, "two")
        self.inbox.resolve(False)
        self.assertEqual(self.chat.receipt("two")["status"], "queued")
        self.finish()
        self.assertEqual([(n,t) for n,t,*_ in self.runs], [('codex','original'),('codex','two'),
                                                           ('claude','three'),('codex','four')])

    def test_unconfirmed_not_replayed_or_mistaken_for_a_reply(self):
        self.add("two")
        self.assertEqual(self.inbox.take().rid, "two")
        data = self.finish()
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(data["messages"][-1]["status"], "interrupted")
        self.assertIn("could not be confirmed", data["messages"][-1]["error"])

    def test_no_overtaking_different_effort_or_scheduled_turn(self):
        self.add("different", effort="high")
        self.add("next", effort="default")
        self.assertIsNone(self.inbox.take())
        self.chat.stop(dict(request_id="different"))
        self.assertEqual(self.inbox.take().rid,"next")
        self.inbox.resolve(True)
        self.add("schedule_test")
        self.add("after")
        self.assertIsNone(self.inbox.take())
        self.finish()
        self.assertEqual([r[1] for r in self.runs],["original","schedule_test","after"])

    def test_stopped_run_keeps_queued_message(self):
        self.add("accepted")
        self.add("separate", delivery="queue")
        self.inbox.take()
        self.inbox.resolve(True)
        self.chat.stop(dict(request_id="first"))
        data = self.finish()
        self.assertEqual([t['status'] for t in data['messages']], ["stopped","stopped","done"])
        self.assertEqual([r[1] for r in self.runs],["original","separate"])
        self.assertEqual(self.runs[-1][2], [])  # No replay of interrupted requests.

    def test_batch_setup_failure_does_not_restore_part_of_the_batch(self):
        self.add("prepare")
        self.add("correction")
        with patch.object(self.chat, "_prepare_sources", side_effect=core.Problem(409, "Endpoint changed")):
            data = self.finish()
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(data["messages"][-1]["status"], "error")
        self.assertNotIn("queued", [t["status"] for t in data["messages"]])
        self.chat.close()
        with closing(core.Chat(self.home / 'state', self.chat.provider)) as recovered:
            self.assertFalse(recovered.busy())
            self.assertEqual(len(self.runs), 1)


    def test_branch_does_not_duplicate_live_input(self):
        self.add("extra")
        self.inbox.take()
        self.inbox.resolve(True)
        events.progress(self.runs[0][-1], {"type":"item.started","item":{"type":"command_execution",
                        "id":"a","command":"cat example.py"}})
        data = self.finish()
        self.assertEqual(data["unread_request_id"],"extra")
        self.assertNotIn("tools",data["messages"][0])
        self.assertEqual(data["messages"][-1]["tool_facts"][0]["target"], "example.py")
        self.chat.mark_read(dict(chat_id=self.cid, request_id="first"))
        self.assertEqual(self.chat.detail(self.cid)["unread_request_id"],"extra")
        self.chat.mark_read(dict(chat_id=self.cid, request_id="extra"))
        self.assertIsNone(self.chat.detail(self.cid)["unread_request_id"])
        self.assertEqual([t["text"] for t in self.chat.branch({"chat_id":self.cid})["messages"]],["original","extra"])


class Protocol(unittest.TestCase):
    def setUp(self):
        self.additions=[]
        self.receipts=[]
        self.sent=[]
        self.rid=uuid.uuid4().hex
        self.opts=dict(workspace=str(Path.cwd()),effort='high',model='gpt-example',speed='fast',
                       permission='bypass',request_id=self.rid,chat_id=self.rid,live_input=self)

    def take(self):
        if self.additions:
            return self.additions.pop(0)

    def resolve(self,ack):
        self.receipts.append(ack)

    def codex(self):
        session=live_run.Codex(self.sent.append,("Initial", None),self.opts)
        for k,r in enumerate([{},{"thread":{"id":"a"}},{"turn":{"id":"b"}}],1):
            session.event(dict(id=k,result=r))
        self.assertEqual(self.sent[-1]["params"]["serviceTier"],"priority")
        self.assertEqual(self.sent[-1]["params"]["effort"],"high")
        return session

    def event(self,session,method,**params):
        return session.event({"method":method, "params":dict(threadId="a", turnId="b", **params)})

    def test_input_question_ends_local_stream_without_approval(self):
        import completion
        self.opts["run_receipt"] = {"checks": {}}
        messages = [dict(id=k,result=r) for k,r in enumerate([{},{"thread":{"id":"a"}},{"turn":{"id":"b"}}],1)]
        messages.append(dict(id=9, method="item/tool/requestUserInput", params=dict(threadId="a", turnId="b",
            questions=[dict(id="private-id", question="Choose a format", isSecret=False,
                            options=[dict(label="PDF",description="Print"),dict(label="HTML")]),
                       dict(question="What title?", options=None)])))
        stream=SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(
            b"".join(json.dumps(msg).encode()+b"\n" for msg in messages)))
        value=live_run.run(stream,"codex",("Initial", None),self.opts,threading.Event())
        self.assertEqual(value,"Choose a format\n1. PDF - Print\n2. HTML\n\nWhat title?")
        self.assertNotIn(b'"answers"',stream.stdin.getvalue())
        facts=self.opts["run_receipt"]["checks"]
        self.assertEqual(completion.decide(value,evidence=facts),("waiting","user_decision"))
        self.assertNotIn("private-id",str(self.opts["run_receipt"]))

    def test_reject_stale_secret_or_malformed_question(self):
        c=self.codex()
        self.opts["run_receipt"]={"checks":{}}
        for thread,turn,question in [("a","old",{"question":"Q?"}),("x","b",{"question":"Q?"}),
                ("a","b",{"question":"Q?","isSecret":True}),("a","b",{"question":"Q?","options":[1]})]:
            self.assertIsNone(c.event(dict(id=9,method="item/tool/requestUserInput",
                             params=dict(threadId=thread,turnId=turn,questions=[question]))))
            self.assertIn("error",self.sent[-1])
            self.assertFalse(self.opts["run_receipt"]["checks"])

    def test_no_implicit_developer_prompt(self):
        self.codex()
        frame = next(row for row in self.sent if row["method"] == "thread/start")
        self.assertNotIn("developerInstructions", frame["params"])

    def test_codex_command_actions_are_used_without_queries_or_raw_paths(self):
        c=self.codex()
        cases = [
            ("read", "/work/project/index.html", {"title":"Read","target":"index.html"}),
            ("search", "src", {"title":"Search","target":"src"}),
            ("listFiles", None, {"title":"List"}),
            ("read", "/work/.ssh/keys.txt", {"title":"Read"}),
            ("read", "/work/.env", {"title":"Read"}),
        ]
        for i, (kind, path, expected) in enumerate(cases):
            item = dict(type="commandExecution", id=str(i), status="inProgress")
            self.event(c,"item/started",item=item)
            item.update(status="completed", commandActions=[
                dict(type=kind, path=path, name="private-name", query="private-query", command="private-command")],
                aggregatedOutput="private-output\n", exitCode=0)
            self.event(c,"item/completed",item=item)
            self.assertEqual(events.action_facts(self.rid)[self.rid][-1],dict(expected,status="done",lines=1))
        snapshot = events.activity_snapshot(self.rid,include_details=True,include_facts=True)
        self.assertNotIn("private-",repr(snapshot))
        self.assertNotIn("/work",repr(snapshot))
        self.assertEqual([len(column[self.rid]) for column in snapshot], [len(cases)]*4)

    def test_codex_public_notes_plan_deltas_and_diff(self):
        c=self.codex()
        self.event(c,'item/started',item=dict(type="agentMessage",id="note",phase="commentary",text=""))
        self.event(c,'item/agentMessage/delta',itemId="note",delta="Public note")
        self.event(c,'item/completed',item=dict(type="agentMessage",id="note",phase="commentary",text="Public note"))
        self.event(c,'item/completed',item=dict(type="reasoning",id="private",content="DO_NOT_RENDER"))
        self.event(c,'turn/plan/updated',plan=[dict(step="Check files",status="completed"),
                                              dict(step="Apply change",status="inProgress")])
        item=dict(type="fileChange", id="edit", status="completed",changes=[dict(path="app/main.py",
                  kind={"type":"update"},diff="@@ -1 +1,2 @@\n-a\n+b\n+c\n")])
        self.event(c,'item/completed',item=item)
        self.assertEqual(events.action_facts(self.rid)[self.rid],
                         [dict(title="Edit",target="main.py",added=2,removed=1,status="done")])
        self.event(c,'item/started',item=dict(type="agentMessage",id="final",phase="final_answer",text=""))
        self.event(c,'item/agentMessage/delta',itemId="final",delta="Café")
        self.assertEqual(events.read(self.rid)["text"],"Café")
        self.assertNotIn("DO_NOT_RENDER",json.dumps(events.read(self.rid)))
        trace=events.public_trace(self.rid)
        self.assertEqual(trace['notes'],["Public note"])
        self.assertEqual(trace["plan"][1]["status"],"in_progress")
        self.assertEqual(self.event(c,'turn/completed',turn={"id":"b","status":"completed"}),"Café")

    def test_codex_child_answer_is_separate_from_parent_and_agent_status(self):
        c = self.codex()
        def child(method, thread="child", **params):
            c.event(dict(method=method, params={"threadId": thread, "turnId": "ct", **params}))
        def complete(phase, text, **fields):
            child("item/completed", item=dict(type="agentMessage", id="m", phase=phase, text=text, **fields))
        def activity(kind):
            self.event(c, "item/completed", item=dict(type="subAgentActivity", id="i", kind=kind,
                       agentThreadId="child", agentPath="/root/check_windows_name", message="private payload"))
        activity("started")
        child("turn/started", turn={"id": "ct"})
        child("item/completed", thread="foreign", item=dict(type="agentMessage", phase="final_answer", text="foreign"))
        child("item/completed", item=dict(type="reasoning", phase="final_answer", text="hidden"))
        child("item/completed", turnId="old", item=dict(type="agentMessage", phase="final_answer", text="stale"))
        for phase in ("partial_answer", "commentary", None):
            complete(phase, "non-final")
        complete("final_answer", "blocked", moderation={"moderated": True})
        row, = events.subagents(self.rid)
        self.assertEqual((row["name"], row["status"], row["summary"]), ("check windows name", "running", ""))
        complete("final_answer", "Updated the Windows title.")
        child("turn/completed", turn={"id": "ct", "status": "completed", "items": []})
        activity("completed")
        child("thread/name/updated", threadName="Check the Windows title")
        self.event(c, "item/completed", item=dict(type="collabAgentToolCall", tool="wait", id="w",
                   receiverThreadIds=["child"], agentsStates={"child":{"status":"completed","message":"Done"}}))
        row, = events.subagents(self.rid)
        self.assertEqual((row["name"], row["status"]), ("Check the Windows title", "done"))
        self.assertEqual((row["summary"], row["summary_kind"]), ("Updated the Windows title.", "answer"))
        self.assertEqual((c.answer, c.end, events.read(self.rid)["text"]), ("", None, ""))
        self.assertNotIn("Windows", json.dumps(events.public_trace(self.rid)))

    def test_codex_final_answer_in_child_turn_snapshot_only(self):
        c = self.codex()
        c.event(dict(method="thread/started", params={"thread":dict(parentThreadId="a", id="child",
                     name="Verify Mac title", preview="private prompt", agentNickname="Random")}))
        c.event(dict(method="turn/completed", params=dict(threadId="child", turn=dict(
            id="child-turn", status="completed", items=[
                dict(type="agentMessage", phase="commentary", text="private commentary"),
                dict(type="agentMessage", phase="final_answer", text="Mac title is correct."),
                dict(type="reasoning", text="private reasoning")]))))
        row, = events.subagents(self.rid)
        self.assertEqual((row["name"], row["summary"], row["summary_kind"]),
                         ("Verify Mac title", "Mac title is correct.", "answer"))
        self.assertNotIn("private", json.dumps(row))
        self.assertIsNone(c.end)

    def test_codex_specific_turn_ack_and_late_message(self):
        c=self.codex()
        self.additions=[SimpleNamespace(rid="second",text="Add tests",image=(b'a',b'b'))]
        c.offer()
        steer=self.sent[-1]
        self.assertEqual((steer['method'],steer['params']['expectedTurnId']),("turn/steer","b"))
        self.assertEqual(len(steer['params']['input']),3)
        self.assertEqual(steer["params"]["input"][0]["text"], "Add tests")
        c.event(dict(id=steer['id'],result={"turnId":"b"}))
        self.assertEqual(self.receipts,[True])
        self.event(c,'item/agentMessage/delta',itemId="final",delta="Answer")
        self.additions.append(SimpleNamespace(rid="last",text="Wait",image=None))
        c.offer()
        self.assertEqual(len(self.additions),1)
        self.assertEqual(self.event(c,'turn/completed',turn={"id":"b","status":"completed"}),"Answer")

    def test_codex_wrong_receipt_and_provider_request(self):
        c=self.codex()
        self.additions=[SimpleNamespace(rid="second",text="Extra",image=None)]
        c.offer()
        c.event(dict(id=self.sent[-1]['id'],result={"turnId":"foreign"}))
        c.event(dict(id=11,method="item/permissions/requestApproval",params={}))
        self.assertEqual(self.receipts,[None])
        self.assertIn("error",self.sent[-1])

    def test_claude_ack_by_uuid_never_by_tool_result(self):
        opts=dict(self.opts,model="opus",speed="standard")
        _,payload=providers.provider_request("claude","Original",[],None,opts)
        c=live_run.Claude(self.sent.append,payload,opts)
        c.event(dict(type="system",subtype="init"))
        self.additions=[SimpleNamespace(rid="second",text="Follow up",image=None)]
        c.offer()
        msg=self.sent[-1]
        c.event(dict(type="user",message={"content":[dict(type="tool_result",tool_use_id="fake")]}))
        self.assertEqual(self.receipts,[])
        c.event(dict(msg,isReplay=True))
        self.assertEqual(self.receipts,[True])
        c.event(dict(type='stream_event',event={'delta':dict(type='text_delta',text="Answer")}))
        self.additions=[SimpleNamespace(rid="last",text="Another",image=None)]
        c.offer()
        self.assertEqual(len(self.additions),1)
        self.assertEqual(c.event(dict(type="result",subtype="success",result="Answer")),"Answer")

    def test_claude_task_progress_and_private_events(self):
        for name,value,meta in [("TaskCreate",{"subject":"Run tests"},{"task":{"id":"1"}}),
                                ("TaskUpdate",{"taskId":"1","status":"completed"}, {})]:
            events.progress(self.opts,{"type":"assistant","message":{"content":[
                dict(type="thinking",thinking="DO_NOT_RENDER"),
                dict(type="tool_use",id=name,name=name,input=value)]}})
            events.progress(self.opts,{"type":"user","message":{"content":[dict(type="tool_result",tool_use_id=name)]},
                                       "tool_use_result":meta})
        self.assertEqual(events.read(self.rid)["plan"],[dict(text="Run tests",status="completed")])
        self.assertNotIn("DO_NOT_RENDER",str(events.read(self.rid)))

    def test_dead_stream_and_cancel_are_bounded(self):
        proc=SimpleNamespace(stdin=io.BytesIO(),stdout=io.BytesIO())
        with self.assertRaises(providers.ProviderError):
            live_run.run(proc,"codex",("hello",None),self.opts,threading.Event())
        cancel=threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            live_run.run(proc,"codex",("hello",None),self.opts,cancel)

    def test_no_total_limit_only_idle(self):
        # Simulated clock: three hours after start with recent output is fine; 30 silent minutes are not.
        with patch.object(providers.time,"monotonic",return_value=3*60*60):
            providers._check_timeout(3*60*60-29*60,providers.LOCAL_IDLE_TIMEOUT)
            with self.assertRaises(providers.ProviderError) as caught:
                providers._check_timeout(3*60*60-providers.LOCAL_IDLE_TIMEOUT,providers.LOCAL_IDLE_TIMEOUT)
        self.assertEqual("idle",caught.exception.reason)
