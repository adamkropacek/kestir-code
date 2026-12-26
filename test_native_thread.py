"""Codex app-server protocol, no CLI or network required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import events
import live_run
import providers
from test_core import PNG


class NativeProtocol(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.state = dict(persist=True, resume="original", previous="first", base=(100, 25))
        self.info = {"checks": {}}
        self.opts = dict(native_thread=self.state, native_codex=True, run_receipt=self.info,
                         workspace="/project", model="gpt-6.3-astra", effort="low", live_input=object(),
                         history_for_start=lambda: [("older", "reply")], chat_id="chat", request_id="later")
        self.client = live_run.Codex(self.sent.append, ("continue", None), self.opts)
        self.reply({})
        self.assertEqual(self.sent[-1]["method"], "thread/turns/list")
        self.last = {"data": [{"id": "first", "status": "completed"}]}
        self.scope = dict(thread={"id": "original", "ephemeral": False}, cwd="/project",
                          approvalPolicy="never", sandbox={"type":"dangerFullAccess"}, model=self.opts["model"])

    def reply(self, value):
        self.client.event(dict(id=self.sent[-1]["id"], result=value))

    def test_interrupt_needs_exact_terminal_receipt(self):
        import queue
        self.client.thread = "original"
        self.client.turn = "current"
        self.client.start_id = 4
        for thread, turn, status in (("other","current","interrupted"), ("original","other","interrupted"),
                                      ("original","current","completed"), ("original","current","interrupted")):
            incoming = queue.Queue()
            incoming.put(dict(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn,status=status))))
            incoming.put(None)
            self.client.interrupt(incoming)
            self.assertEqual(self.sent[-1]["method"], "turn/interrupt")
            self.assertEqual(self.sent[-1]["params"], dict(threadId="original", turnId="current"))
            self.assertEqual("interrupted" in self.state, thread=="original" and turn=="current" and status=="interrupted")
        self.assertNotIn("confirmed", self.state)

    def test_wrong_profile_never_opens_saved_thread(self):
        import hashlib
        sent = []
        self.state["expected_account"] = hashlib.sha256(b"first@example.invalid").hexdigest()
        client = live_run.Codex(sent.append, ("continue", None), self.opts)
        client.event(dict(id=1, result={}))
        self.assertEqual(sent[-1]["method"], "account/read")
        with self.assertRaises(providers.ProviderError):
            client.event(dict(id="profile-check",result=dict(account=dict(type="chatgpt",email="second@example.invalid"))))
        self.assertNotIn("thread/", repr(sent))
        self.assertNotIn("turn/start", repr(sent))
        self.assertNotIn("@", repr(self.info))

    def test_scoped_resume_without_second_transcript_or_hidden_prompt(self):
        self.reply(self.last)
        self.assertEqual(self.sent[-1]["method"], "thread/resume")
        self.assertNotIn("developerInstructions", self.sent[-1]["params"])
        self.assertNotIn("features.hooks", self.sent[-1]["params"]["config"])
        self.reply(self.scope)
        self.assertEqual(self.sent[-1]["method"], "thread/turns/list")
        self.reply(self.last)
        self.assertEqual(self.sent[-1]["method"], "turn/start")
        self.assertEqual(self.sent[-1]["params"]["input"], [{"type":"text", "text":"continue"}])
        self.assertNotIn("older", repr(self.sent))
        self.assertNotIn("original", repr(self.info))
        self.reply({"turn":{"id":"second"}})
        with patch.object(events, "progress") as progress:
            self.client.event(dict(method="thread/tokenUsage/updated", params=dict(
                threadId="original", turnId="second", tokenUsage={"total":{"inputTokens":135,"outputTokens":32}})))
            self.assertEqual(progress.call_args.args[1]["total"], {"inputTokens":35,"outputTokens":7})

    def test_missing_session_stops_before_prompt(self):
        with self.assertRaises(providers.ProviderError):
            self.client.event(dict(id=2,error={"code":-32601}))
        self.assertNotIn("thread/start", repr(self.sent))
        self.assertNotIn("turn/start", repr(self.sent))
        self.assertNotIn("confirmed", self.state)

    def test_external_turn_before_resume_stops_before_prompt(self):
        with self.assertRaises(providers.ProviderError):
            self.reply({"data":[{"id":"other","status":"completed"}]})
        self.assertEqual(self.info["continuation"], "diverged")
        for method in ("thread/resume", "thread/start", "turn/start", "thread/inject_items"):
            self.assertNotIn(method, repr(self.sent))

    def test_external_turn_during_resume_stops_before_prompt(self):
        self.reply(self.last)
        self.reply(self.scope)
        with self.assertRaises(providers.ProviderError):
            self.reply({"data":[{"id":"other","status":"completed"}]})
        self.assertNotIn("turn/start", repr(self.sent))

    def test_mismatched_response_stops_before_prompt(self):
        self.reply(self.last)
        for override in (dict(thread={"id":"other","ephemeral":False}), dict(cwd="/other"),
                         dict(model="other"), dict(approvalPolicy="different"), dict(sandbox={}),
                         dict(thread={"id":"original","status":{"type":"active"},"ephemeral":False})):
            with self.assertRaises(providers.ProviderError):
                self.reply(self.scope | override)
        self.assertNotIn("turn/start", repr(self.sent))

    def test_plan_and_run_does_not_send_when_default_model_changed(self):
        self.opts.update(workflow="run", model="")
        self.state["previous_model"] = "previous-default"
        self.reply(self.last)
        with self.assertRaises(providers.ProviderError):
            self.reply(self.scope)
        self.assertNotIn("turn/start", repr(self.sent))

    def test_hook_counts_exclude_disabled_and_do_not_store_configuration(self):
        self.reply(self.last)
        self.reply(self.scope)
        hooks = [dict(enabled=on,trustStatus=trust,command="sensitive") for on,trust in
                 [(True,"untrusted"),(True,"managed"),(True,"trusted"),(False,"trusted")]]
        self.client.event(dict(id="hook-inventory",result={"data":[dict(hooks=hooks)]}))
        self.assertEqual(self.info["hooks"], {"enabled":3, "trusted":2})
        self.assertNotIn("sensitive", repr(self.info))


class NativeStorage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root / "Workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch.object(providers, "cli_command", return_value=["fake"]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.calls = []
        self.chat = core.Chat(self.root, providers.native_provider)
        self.addCleanup(lambda: self.chat.close())

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        state = options.get("native_thread", {})
        rid = options["request_id"]
        self.calls.append((state.get("resume"), bool(state), bool(options.get("role_history"))))
        if rid == "failure":
            raise providers.ProviderError("failed")
        if state:
            state["confirmed"] = state.get("resume", "thread-"+rid), rid
        return "Received."

    def send(self, rid, cid=None, **options):
        request = dict(provider="codex", text=rid, permission="bypass", chat_id=cid, request_id=rid)
        cid = self.chat.submit(request | options)["chat_id"]
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))
        self.assertEqual(self.chat.detail(cid)["messages"][-1]["status"], "error" if rid=="failure" else "done")
        return cid

    def test_queue_stop_and_explicit_model_keep_the_same_thread(self):
        cid = self.send("one",model="first")
        with self.chat.lock:
            self.chat.submit(dict(chat_id=cid,request_id="aborted",provider="codex",text="do not send"))
            self.chat.stop(dict(request_id="aborted",only_if_queued=True))
        self.send("second",cid,model="second")
        self.assertEqual(self.calls, [(None, True, False), ("thread-one", True, False)])
        self.send("default",cid,model="")
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_resume_after_reopen_and_never_on_a_branch(self):
        cid = self.send("one")
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        with patch("run_history.delivery",side_effect=AssertionError):
            self.send("two",cid)
        self.assertEqual(self.calls[-1],("thread-one", True, False))
        branch = self.chat.branch({"chat_id":cid})["id"]
        self.send("copy",branch)
        self.assertEqual(self.calls[-1],(None, True, False))
        self.assertNotIn("thread-one", repr(self.chat.detail(cid)))
        self.send("parent",cid)
        self.assertEqual(self.calls[-1],("thread-one", True, False))

    def test_no_resume_across_failed_or_restricted_exchange(self):
        cid = self.send("one")
        self.send("failure",cid)
        self.send("retry",cid)
        self.assertEqual(self.calls[-1],(None, True, False))
        self.send("read",cid,permission="read-only")
        self.send("write",cid)
        self.assertEqual(self.calls[-1],(None, True, False))

    def test_plan_and_run_preserves_both_sides_of_the_same_thread(self):
        cid = self.send("first")
        with patch("run_history.delivery", side_effect=AssertionError):
            self.send("plan-run", cid, workflow="run")
            self.send("later", cid)
            self.send("again", cid, workflow="run")
        self.assertEqual(self.calls[1:], [("thread-first", True, False)] * 3)
        self.assertEqual(self.chat.detail(cid)["messages"][1]["workflow"], "run")

    def test_proposal_and_approved_run_do_not_join_or_create_native_thread(self):
        cid = self.send("first")
        self.send("proposal", cid, workflow="plan")
        self.assertEqual(self.calls[-1][:2], (None, False))
        self.send("approved", cid, workflow="run", plan_from="proposal")
        self.assertEqual(self.calls[-1], (None, False, True))
        self.send("next", cid, workflow="run")
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_plan_and_run_checks_account_model_permissions_and_sources(self):
        cid = self.send("one", model="gpt-first")
        self.send("model", cid, workflow="run", model="gpt-second")
        self.assertEqual(self.calls[-1], ("thread-one", True, False))
        self.send("access", cid, workflow="run", permission="read-only")
        self.assertEqual(self.calls[-1], (None, False, False))
        self.chat.accounts.login_started("codex")
        self.send("account", cid, workflow="run", permission="bypass")
        self.assertEqual(self.calls[-1], (None, True, False))
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET shared_revision='changed' WHERE request_id='account'")
        self.send("source", cid, workflow="run", permission="bypass")
        self.assertEqual(self.calls[-1], ("thread-account", True, False))
        self.send("same", cid, permission="bypass")
        self.assertEqual(self.calls[-1], ("thread-account", True, False))

    def test_no_thread_across_private_plan_and_run(self):
        cid = self.send("one")
        self.send("private", cid, workflow="run", text="/private Continue")
        self.assertEqual(self.calls[-1], (None, False, False))
        self.send("after", cid, workflow="run")
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_signed_out_then_ready_cannot_reopen_an_earlier_thread(self):
        cid = self.send("one")
        for state in ("signed_out", "ready"):
            self.chat.accounts.note_status({"codex": {"state": state}})
        self.send("after", cid, workflow="run")
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_plan_and_run_never_reuses_another_client(self):
        cid = self.send("one")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET context_scope=? WHERE request_id='one'", ("managed/"+"a"*64,))
        self.send("other", cid, workflow="run")
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_images_and_quoted_words_keep_native_context(self):
        cid = self.send("one")
        for rid, kwargs in [("image",dict(image=PNG)), ("only",dict(image=PNG,text="")),
                            ("quoted",dict(text='Translate "without memory"')),
                            ("again",dict(text="Check the application without memory")),
                            ("words",dict(text="Something without memory"))]:
            self.send(rid,cid,**kwargs)
            self.assertEqual(self.calls[-1],("thread-one", True, False))

    def test_phone_does_not_inherit_the_desktop_thread(self):
        cid = self.send("one")
        self.send("phone_again", cid)
        self.assertEqual(self.calls[-1], (None, False, False))
        self.send("after", cid)
        self.assertEqual(self.calls[-1], (None, True, False))

    def test_legacy_thread_with_injected_guidance_is_not_resumed(self):
        cid = self.send("old")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET run_record=? WHERE request_id='old'",
                                 ('{"v":1,"rules":{"guidance":true}}',))
        self.send("clean",cid)
        self.assertEqual(self.calls[-1],(None, True, False))
        self.send("later",cid)
        self.assertEqual(self.calls[-1],("thread-clean", True, False))

    def test_folder_change_has_no_parent_context(self):
        cid = self.send("one")
        other = self.root / "other"
        other.mkdir()
        self.send("elsewhere",cid,workspace_id=self.chat.register_workspace(other)["id"])
        self.assertEqual(self.calls[-1],(None, True, False))
