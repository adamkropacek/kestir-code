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

    def test_missing_session_imports_roles_once_before_sending(self):
        self.client.event(dict(id=2,error={"code":-32601}))
        self.assertEqual(self.sent[-1]["method"], "thread/start")
        self.reply(self.scope | {"thread":{"id":"new", "ephemeral":False}})
        self.assertEqual([x["role"] for x in self.sent[-1]["params"]["items"]], ["user","assistant"])
        self.reply({})
        with self.assertRaises(providers.ProviderError):
            self.client.event(dict(id=self.sent[-1]["id"], error={"code":-1}))
        self.assertEqual(sum(m.get("method")=="turn/start" for m in self.sent), 1)
        self.assertNotIn("confirmed", self.state)

    def test_external_turn_before_resume_uses_local_messages(self):
        self.reply({"data":[{"id":"other","status":"completed"}]})
        self.assertEqual(self.sent[-1]["method"], "thread/start")
        self.assertEqual(self.info["continuation"], "diverged")
        self.assertNotIn("thread/resume", repr(self.sent))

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

    def test_resume_after_reopen_and_never_on_a_branch(self):
        cid = self.send("one")
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        with patch("run_history.build",side_effect=AssertionError):
            self.send("two",cid)
        self.assertEqual(self.calls[-1],("thread-one", True, False))
        branch = self.chat.branch({"chat_id":cid})["id"]
        self.send("copy",branch)
        self.assertEqual(self.calls[-1],(None, True, True))
        self.assertNotIn("thread-one", repr(self.chat.detail(cid)))
        self.send("parent",cid)
        self.assertEqual(self.calls[-1],("thread-one", True, False))

    def test_no_resume_across_failed_or_restricted_exchange(self):
        cid = self.send("one")
        self.send("failure",cid)
        self.send("retry",cid)
        self.assertEqual(self.calls[-1],(None, True, True))
        self.send("read",cid,permission="read-only")
        self.send("write",cid)
        self.assertEqual(self.calls[-1],(None, True, True))

    def test_images_and_memory_opt_out_are_not_persisted_by_codex(self):
        cid = self.send("one")
        self.send("image",cid,image=PNG)
        self.assertEqual(self.calls[-1],(None, False, True))
        self.send("private",cid,text="Continue without memory")
        self.assertEqual(self.calls[-1],(None, False, True))
        self.send("again",cid)
        self.assertEqual(self.calls[-1],(None, False, True))

    def test_folder_change_has_no_parent_context(self):
        cid = self.send("one")
        other = self.root / "other"
        other.mkdir()
        self.send("elsewhere",cid,workspace_id=self.chat.register_workspace(other)["id"])
        self.assertEqual(self.calls[-1],(None, True, False))
