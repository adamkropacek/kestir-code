"""Native continuation, explicit privacy, plan isolation and error recovery without CLI or network."""
import json
import unittest
from unittest.mock import patch

import core
import model_api
import providers
import test_shared_context as fixture


class Boundaries(unittest.TestCase):
    setUp = fixture.AutomaticContext.setUp
    send = fixture.AutomaticContext.send
    wait = fixture.AutomaticContext.wait
    invoke = fixture.AutomaticContext.invoke

    def test_codex_defaults_to_read_only_and_reserves_live_input_for_desktop_bypass(self):
        with patch.object(providers, "_invoke", wraps=self.invoke) as dispatch:
            ack = self.chat.submit(dict(provider="codex", text="First", request_id="first"))
            self.wait()
            cid = ack["chat_id"]
            for rid, permission in (("first", "read-only"), ("edit", "workspace-write")):
                if rid != "first":
                    self.send(rid, cid, permission=permission)
                args, payload, _, _, options = dispatch.call_args.args
                self.assertEqual(args[args.index("--sandbox")+1], permission)
                self.assertIn("--ignore-user-config", args)
                self.assertNotIn("live_input", options)
                self.assertNotIn("native_thread", options)
                self.assertEqual(payload, b"First" if rid == "first" else b"edit")
            self.send("desktop", cid, permission="bypass")
            args, _, _, _, options = dispatch.call_args.args
            self.assertIn("app-server", args)
            self.assertIn("live_input", options)
            self.assertNotIn("interactive_questions", options)
            self.send("phone_next", cid, permission="bypass")
            args, payload, _, _, options = dispatch.call_args.args
            self.assertIn("exec", args)
            self.assertEqual(payload, b"phone_next")
            self.assertNotIn("live_input", options)
            self.assertNotIn("native_thread", options)

    def test_only_accepted_private_exchange_reaches_either_provider(self):
        for provider in ("codex", "claude"):
            with self.subTest(provider=provider):
                cid = self.send(provider+"old", provider=provider, text="OLDMARK")
                plan = provider+"plan"
                self.send(plan, cid, provider=provider, text="/private PLANMARK", workflow="plan")
                rid = provider+"run"
                self.send(rid, cid, provider=provider, text="Execute", workflow="run", plan_from=plan)
                expected = [dict(role="user", content="PLANMARK"), dict(role="assistant", content="Reply "+plan)]
                if provider == "codex":
                    self.assertEqual(self.payloads[rid], ("Execute", None))
                    self.assertEqual(self.calls[-1][3], expected)
                else:
                    parts = json.loads(self.payloads[rid])["message"]["content"]
                    self.assertEqual(len(parts), 2)
                    self.assertEqual(json.loads(parts[0]["text"]), {"history": expected})
                    self.assertEqual(parts[1], dict(type="text", text="Execute"))
                self.assertTrue(self.calls[-1][5])
                self.assertIsNone(self.calls[-1][1])
                self.send(provider+"again", cid, provider=provider, text="Continue")
                self.assertIsNone(self.calls[-1][1])
                self.assertFalse(any(self.calls[-1][2:6]))
                self.assertNotIn("PLANMARK", str(self.payloads[provider+"again"]))

    def test_folder_change_in_live_queue_across_restart_and_new_permission(self):
        other = self.home/"Cedar"
        other.mkdir()
        wid = self.chat.register_workspace(other)["id"]
        cid = self.send("hold", text="Orchid OLDA", wait=False)
        self.assertTrue(self.ready.wait(3))
        self.send("switch", cid, text="Cedar NEWB", workspace_id=wid, wait=False)
        self.assertIsNone(self.input.take())
        self.release.set()
        self.wait()
        self.assertIsNone(self.calls[-1][1])
        self.assertEqual(self.payloads["switch"], ("Cedar NEWB", None))
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.send("continue", cid, text="Continue")
        self.assertEqual(self.calls[-1][1], "thread-switch")
        self.send("fresh", cid, text="Continue", permission="read-only")
        self.assertIsNone(self.calls[-1][1])
        self.assertEqual(self.payloads["fresh"], b"Continue")
        self.assertFalse(self.calls[-1][3])

    def test_live_followup_uses_the_run_not_topic_words(self):
        cid = self.send("hold", text="Orchid", wait=False)
        self.assertTrue(self.ready.wait(3))
        for i, text in enumerate(("Cedar", "without memory", "continue")):
            rid = "after" + str(i)
            self.send(rid, cid, text=text, wait=False)
            turn = self.input.take()
            self.assertEqual((turn.rid, turn.text), (rid, text))
            self.input.resolve(True)
        self.release.set()
        self.wait()
        self.send("next", cid, text="Orchid Cedar")
        self.assertEqual(self.calls[-1][1], "thread-hold")
        self.assertFalse(any(self.calls[-1][2:6]))

    def test_private_live_followup_cannot_join_a_persistent_thread(self):
        cid = self.send("hold", wait=False)
        self.assertTrue(self.ready.wait(3))
        self.send("separate", cid, text="/private Question", wait=False)
        self.assertIsNone(self.input.take())
        self.release.set()
        self.wait()
        self.assertEqual(self.payloads["separate"], ("Question", None))
        self.assertIsNone(self.calls[-1][1])
        self.assertTrue(self.calls[-1][5])

    def local_api(self):
        self.chat.accounts.change(dict(action="add", name="Example", provider="custom", protocol="chat",
                                       url="http://127.0.0.1:8080", key="", model="demo"))
        model = next(r["model_id"] for r in self.chat.accounts.rows() if r["provider"] == "custom")
        api = dict(provider="custom", model=model, permission="read-only", effort="auto")
        reply = b'{"choices":[{"message":{"content":"OK"}}]}'
        return api, self.enterContext(patch.object(model_api, "_post", return_value=(200, {}, reply)))

    def test_stateless_chat_treats_privacy_words_as_text_and_private_as_a_boundary(self):
        api, post = self.local_api()
        cid = self.send("old", text="First", **api)
        self.send("phrase", cid, text="Without memory", **api)
        self.assertEqual(json.loads(post.call_args.args[3])["messages"], [
            dict(role="user", content="First"), dict(role="assistant", content="OK"),
            dict(role="user", content="Without memory")])
        self.send("private", cid, text="/private  Only this\n", **api)
        self.assertEqual(json.loads(post.call_args.args[3])["messages"],
                         [dict(role="user", content=" Only this\n")])
        self.send("after", cid, text="After", **api)
        self.assertEqual(json.loads(post.call_args.args[3])["messages"], [dict(role="user", content="After")])

    def test_plan_rejects_another_folder_or_provider_before_dispatch(self):
        other = self.home/"Other"
        other.mkdir()
        wid = self.chat.register_workspace(other)["id"]
        cid = self.send("plan", text="Orchid", workflow="plan")
        with self.assertRaises(core.Problem) as denied:
            self.send("folder", cid, workspace_id=wid, text="Run", workflow="run", plan_from="plan")
        self.assertEqual(denied.exception.status, 409)
        self.send("other", cid, provider="claude", text="Cedar", workflow="run", plan_from="plan", status="error")
        self.assertEqual([x[0] for x in self.calls], ["plan"])

    def test_image_only_request_cannot_reopen_unverified_legacy_history(self):
        from test_core import PNG
        cid = self.send("old", text="Orchid OLDA")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET context_scope=NULL WHERE chat_id=?", (cid,))
        self.send("image", cid, text="", image=PNG)
        self.assertIsNone(self.calls[-1][1])
        self.assertFalse(self.calls[-1][3])
        self.assertEqual(self.payloads["image"], ("", core.png(PNG)))

    def test_branch_never_reuses_parent_thread_or_transcript(self):
        cid = self.send("a", text="Orchid OLDA")
        self.send("b", cid, text="Cedar NEWB")
        self.assertEqual(self.calls[-1][1], "thread-a")
        branch = self.chat.branch({"chat_id": cid})["id"]
        self.send("copy", branch, text="Continue")
        self.assertFalse(any(self.calls[-1][1:5]))
        self.assertEqual(self.payloads["copy"], ("Continue", None))
        self.send("original", cid)
        self.assertEqual(self.calls[-1][1], "thread-a")

    def test_mixed_topic_does_not_trigger_a_network_lookup(self):
        with patch("socket.create_connection", side_effect=AssertionError) as connect:
            cid = self.send("old", text="Orchid")
            self.send("mixed", cid, text="Orchid Cedar")
            self.assertEqual(self.calls[-1][1], "thread-old")
            self.assertFalse(any(self.calls[-1][2:6]))
            self.assertEqual(self.payloads["mixed"], ("Orchid Cedar", None))
            connect.assert_not_called()

    def test_legacy_thread_without_clean_receipt_is_display_only(self):
        cid = self.send("first", text="GENERAL")
        self.send("two", cid, text="Continue")
        self.assertEqual(self.calls[-1][1], "thread-first")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET run_record=json_remove(run_record,'$.ui_only') WHERE chat_id=?", (cid,))
        self.send("three", cid, text="Continue")
        self.assertFalse(any(self.calls[-1][1:5]))
        self.assertEqual(self.payloads["three"], ("Continue", None))
        self.assertEqual(self.chat.detail(cid)["messages"][0]["text"], "GENERAL")

    def test_claude_continuation_verifies_transcript_and_recovers(self):
        fixture.write(self.root / "claude-native-history", "on")
        with patch("sys.platform", "darwin"):
            cid = self.send("first", provider="claude", text="Orchid")
            sid = self.chat.db.execute("SELECT session_id FROM claude_threads WHERE chat_id=?", (cid,)).fetchone()[0]
            transcript = self.folder.parent / (sid + ".jsonl")
            original = transcript.read_bytes()
            transcript.write_bytes(original + b'{"type":"attachment"}\n')
            self.send("changed", cid, provider="claude", text="Cedar", status="error")
            self.assertEqual(len(self.calls), 1)
            transcript.write_bytes(original)
            self.send("retry", cid, provider="claude", text="Cedar")
            self.assertEqual(self.calls[-1][1], sid)
            self.assertNotIn("Orchid", str(self.payloads["retry"]))
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("UPDATE provider_accounts SET changed=changed+1 WHERE id='claude'")
            self.send("other", cid, provider="claude", text="Other")
            self.assertIsNone(self.calls[-1][1])
            self.assertFalse(self.calls[-1][3])

    def test_stateless_budget_rejects_stale_fallback_and_preserves_original(self):
        api, post = self.local_api()
        for size in (64000, 64001):
            suffix = str(size)
            rid = "latest"+suffix
            cid = self.send(rid, text="FIX", **api)
            reply = "x" * (size-3)
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("UPDATE turns SET reply=? WHERE request_id=?", (reply, rid))
            count = post.call_count
            self.send("go"+suffix, cid, text="Continue", status="done" if size == 64000 else "error", **api)
            if size == 64000:
                self.assertEqual(json.loads(post.call_args.args[3])["messages"], [
                    dict(role="user", content="FIX"), dict(role="assistant", content=reply),
                    dict(role="user", content="Continue")])
            else:
                self.send("retry", cid, text="Retry", status="error", **api)
                self.assertEqual(post.call_count, count)
            self.assertEqual(self.chat.db.execute("SELECT reply FROM turns WHERE request_id=?", (rid,)).fetchone()[0], reply)
