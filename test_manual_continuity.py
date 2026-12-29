"""Manual follow-ups after a lost response. No CLI, account or network required."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import live_run
import providers


class ManualContinuity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root / "Workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch("run_history.delivery", side_effect=AssertionError("no transcript")))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.chat = core.Chat(self.root, providers.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.started, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        self.calls = []
        self.pending = False

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        state = options.get("native_thread", {})
        self.calls.append((payload, state.copy()))
        rid = options["request_id"]
        if rid == "first":
            state["accepted"] = ("saved-thread", "first-turn")
            self.live = options["live_input"]
            self.started.set()
            if self.pending:
                self.release.wait(5)
            raise providers.ProviderError("idle")
        if rid == "unconfirmed":
            raise providers.ProviderError("failed")
        if rid == "question":
            # A public question ends the process after a confirmed interruption.
            options["run_receipt"]["checks"]["input_question"] = True
            state["interrupted"] = "saved-thread", "question-turn"
            return "Where?"
        state["confirmed"] = state.get("resume", "fresh"), rid
        return "Received."

    def send(self, key, cid=None, **kw):
        # Codex resumes its own thread only for local Bypass chats in this version.
        req = dict(provider="codex", chat_id=cid, request_id=key, text=key, permission="bypass")
        return self.chat.submit(req | kw)["chat_id"]

    def wait(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy() and not self.chat.executing, 5))

    def test_exact_input_and_binding_after_reopen(self):
        cid = self.send("first")
        self.wait()
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.assertEqual(len(self.calls), 1)
        self.send("next", cid, text="pokračuj", effort="high")
        self.wait()
        payload, state = self.calls[1]
        self.assertEqual(payload, ("pokračuj", None))
        self.assertEqual((state["resume"], state["previous"]), ("saved-thread", "first-turn"))
        self.assertIs(state.get("manual_followup"), True)
        self.assertNotIn("saved-thread", repr(self.chat.detail(cid)))
        self.send("normal", cid)
        self.wait()
        self.assertEqual(self.calls[-1][1]["previous"], "next")
        self.assertNotIn("manual_followup", self.calls[-1][1])

    def test_question_and_next_reply_share_verified_thread(self):
        cid = self.send("question")
        self.wait()
        self.assertEqual(self.chat.receipt("question")["status"], "waiting")
        self.send("answer", cid, text="Here")
        self.wait()
        self.assertEqual(self.chat.receipt("answer")["status"], "done")
        state = self.calls[-1][1]
        self.assertEqual((state["resume"], state["previous"]), ("saved-thread", "question-turn"))
        self.assertEqual(state["previous_status"], "interrupted")
        self.assertNotIn("manual_followup", state)

    def steer(self, accepted):
        self.pending = True
        cid = self.send("first")
        self.assertTrue(self.started.wait(3))
        self.send("extra", cid)
        self.assertEqual(self.live.take().rid, "extra")
        self.live.resolve(accepted)
        self.release.set()
        self.wait()
        self.send("followup", cid)
        self.wait()
        return self.calls[-1][1]

    def test_acknowledged_addition_keeps_the_same_turn(self):
        self.assertEqual(self.steer(True)["previous"], "first-turn")

    def test_no_binding_for_unknown_delivery(self):
        self.assertNotIn("resume", self.steer(None))

    def test_no_jump_over_an_unacknowledged_failure(self):
        cid = self.send("first")
        self.wait()
        self.send("unconfirmed", cid)
        self.wait()
        self.send("next", cid)
        self.wait()
        self.assertNotIn("resume", self.calls[-1][1])

    def test_never_cross_permission(self):
        cid = self.send("first")
        self.wait()
        self.send("new", cid, permission="read-only")
        self.wait()
        self.assertNotIn("resume", self.calls[-1][1])

    def test_never_cross_account(self):
        cid = self.send("first")
        self.wait()
        self.chat.accounts.login_started("codex")
        self.send("new", cid)
        self.wait()
        self.assertNotIn("resume", self.calls[-1][1])


class Protocol(unittest.TestCase):
    def start(self):
        self.sent = []
        self.state = dict(persist=True, resume="original", previous="first", manual_followup=True)
        opts = dict(permission="bypass", native_thread=self.state, native_codex=True, live_input=None,
                    run_receipt={"checks": {}}, workspace="/project", request_id="later", effort="high")
        self.client = live_run.Codex(self.sent.append, ("pokračuj", None), opts)
        self.reply({})
        self.scope = dict(thread={"id":"original", "ephemeral":False, "status":{"type":"idle"}},
                          cwd="/project", sandbox={"type":"dangerFullAccess"}, approvalPolicy="never")
        self.assertEqual(self.sent[-1]["method"], "thread/turns/list")

    def reply(self, value):
        self.client.event(dict(id=self.sent[-1]["id"], result=value))

    def probe(self, status, key="first"):
        self.reply({"data": [{"id":key, "status":status}]})

    def test_only_a_matching_closed_turn_can_receive_the_new_message(self):
        for status in ("interrupted", "completed", "failed"):
            with self.subTest(status=status):
                self.start()
                self.probe(status)
                self.assertEqual(self.sent[-1]["method"], "thread/resume")
                self.reply(self.scope)
                self.probe(status)
                self.assertEqual(self.sent[-1]["method"], "turn/start")
                self.assertEqual(self.sent[-1]["params"]["input"], [{"type":"text", "text":"pokračuj"}])
                self.assertNotIn("accepted", self.state)
                self.reply({"turn":{"id":"second"}})
                self.assertEqual(self.state["accepted"], ("original", "second"))

    def test_mismatch_and_active_session_stop_before_sending(self):
        for case in ("active", "unknown", "thread", "turn", "changed", "different", "missing"):
            with self.subTest(case=case):
                self.start()
                with self.assertRaises(providers.ProviderError) as err:
                    if case == "active":
                        self.probe("inProgress")
                    elif case == "unknown":
                        self.probe("other")
                    elif case == "turn":
                        self.probe("failed", "external")
                    elif case == "missing":
                        self.reply({"data":[]})
                    else:
                        self.probe("interrupted")
                        if case == "thread":
                            self.scope["thread"]["status"]["type"] = "active"
                        self.reply(self.scope)
                        self.probe("failed" if case == "changed" else "interrupted", "external" if case == "different" else "first")
                self.assertEqual(err.exception.reason, "history")
                for method in ("thread/start", "turn/start", "thread/inject_items"):
                    self.assertNotIn(method, repr(self.sent))
