"""Public progress, verified delivery, real blockers and no-hit search results."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

import core
import events
import providers
import run_record

NOTE = "- [x] Inspected the build.\n- [>] Check tests and rollback."
REPORT = "Checks complete. 12 tests passed. [Results](<{0}>)"
SAMPLE = "1. Find the cause.\n2. Check the fix."


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.workspace = self.home/"Workspace"
        self.workspace.mkdir()
        self.report = self.workspace/"result.md"
        self.report.write_text('OK')
        self.enterContext(patch.object(providers, "WORKSPACE", self.workspace))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.calls = []
        self.ready, self.go = threading.Event(), threading.Event()
        self.go.set()
        self.chat = core.Chat(self.home/"db", self.fake)
        self.addCleanup(lambda: self.chat.close())
        self.addCleanup(self.go.set)
        self.mode = ""

    def fake(self, name, text, history, image, cancel, *, options):
        self.calls.append((text, history, options))
        if options.get("workflow") == "plan":
            return SAMPLE
        self.ready.set()
        if not self.go.wait(6):
            raise TimeoutError()
        def tests(code=0):
            events.progress(options, dict(type="item.completed",item=dict(type="command_execution",id="t",
               command="python -m unittest test_sample",exit_code=code,aggregated_output="Ran 12 tests in 0.1s")))
        if self.mode == "earlier": tests()
        if self.mode == "provider":
            events.progress(options, dict(type="item.updated",item=dict(type="todo_list",items=[
                dict(text="Check tests",status="completed"),dict(text="Run other tests",status="in_progress")])))
        note = NOTE
        if self.mode == "pending": note += "\n- [ ] One more test."
        if self.mode == "dispatch": note = "- [x] Test\n- [>] Send a message."
        if self.mode != "proposal":
            events.progress(options, dict(type="commentary",text=note,complete=True))
        if self.mode != "earlier": tests(1 if self.mode == "failed" else 0)
        if self.mode == "missing": return REPORT.format(self.workspace/"missing.md")
        if self.mode == "waiting": return "Should I use the result?"
        if self.mode == "blocked": return REPORT.format(self.report)+"\nWork is unfinished."
        if self.mode == "no_result": return "Done."
        if self.mode == "tool": options["run_receipt"]["checks"]["pending_tools"] = 1
        return REPORT.format(self.report)
    fake.live_input = True

    def send(self, **kw):
        return self.chat.submit(dict(provider='codex', permission="bypass", text='Check the build', request_id=uuid.uuid4().hex) | kw)

    def finish(self, cid):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(),5))
        return self.chat.detail(cid)['messages'][-1]

    def test_native_progress_survives_steering_and_restart_without_extra_model_calls(self):
        self.go.clear()
        req = self.send(workflow="run")
        cid, rid = req["chat_id"],req["request_id"]
        self.assertTrue(self.ready.wait(4))
        self.send(chat_id=cid,text="Also check rollback.")
        box = self.calls[-1][-1]["live_input"]
        self.assertIn("rollback",box.take().text)
        box.resolve(True)
        self.go.set()
        message = self.finish(cid)
        self.assertEqual(message["status"], "done")
        self.assertNotIn("progress_reconciled", message["run_info"]["checks"])
        self.assertEqual([s["status"] for s in message["plan"]], ["completed", "in_progress"])
        self.assertEqual(len(self.calls), 1)
        self.chat.close()
        events.forget_chat(cid,[rid])
        self.chat=core.Chat(self.home/"db",self.fake)
        self.assertEqual(self.finish(cid)["plan"], message["plan"])
        self.assertEqual(self.chat.detail(cid)["status"],"done")
        self.send(chat_id=cid,text="Read the result.")
        self.finish(cid)
        self.assertEqual(self.calls[-1][1], [])  # Visible messages stay local.
        self.assertEqual(len(self.calls), 2)

    def test_receipt_records_provider_completion_without_grading_its_text(self):
        for mode in ("proposal", "provider", "pending", "dispatch", "earlier", "failed",
                     "missing", "tool", "waiting", "no_result", "blocked"):
            with self.subTest(mode=mode):
                self.mode = mode
                result = self.finish(self.send(workflow="run")["chat_id"])
                self.assertEqual(result["status"], "done")
                self.assertEqual(result["run_info"]["reason"], "done")
                self.assertTrue(result["run_info"]["ui_only"])
                self.assertNotIn("progress_reconciled", result["run_info"]["checks"])
                if mode == "tool":
                    self.assertEqual(result["run_info"]["checks"]["pending_tools"], 1)
                if mode == "blocked":
                    self.assertIn("Work is unfinished.", result["reply"])
                if mode == "waiting":
                    self.assertEqual(result["reply"], "Should I use the result?")

    def test_explicit_user_plan_is_not_auto_completed_by_commentary(self):
        message = self.finish(self.send(workflow="run", text=SAMPLE)["chat_id"])
        self.assertEqual(message["plan"][-1]["status"], "in_progress")
        self.assertNotIn("progress_reconciled", message["run_info"]["checks"])

    def test_examples_are_not_steps(self):
        rid=uuid.uuid4().hex
        opts={"request_id":rid}
        events.progress(opts, dict(type="commentary", complete=True,text="Example\n~~~\n- [>] Fake\n~~~"))
        self.assertNotIn("plan",events.read(rid))


class Search(unittest.TestCase):
    def test_clean_misses_and_errors(self):
        for cmd,code,out,ok in [('rg missing src',1,'',True), ("/bin/zsh -lc 'grep -n word file'",1,'',True),
                   (['rg','nothing','file'],1,'',True),('rg missing src',2,'',False),('rg bad src',1,'error',False),
                   ('rg missing file && false',1,'',False),('rg term | grep word',1,'',False),
                   ('rg --files',1,'',False),('false',1,'',False),('rg x; false',1,'',False)]:
            with self.subTest(command=cmd):
                item=dict(type="command_execution",command=cmd,status="failed",exit_code=code,aggregated_output=out)
                row={"_fact":events._codex_command(item)}
                events._complete_codex(row,item)
                self.assertEqual(row["_fact"]["status"],"done" if ok else "error")
                proc=dict(finished_at=None,created_at=1)
                events._process_finish(proc,item)
                self.assertEqual(proc['status'],"done" if ok else "error")
                self.assertEqual(proc["exit_code"],code)
