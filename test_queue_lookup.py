"""Exercise queue races against native request preparation without a live CLI."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import events
import providers


class QueueLookup(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = home / "state"
        workspace = self.root / "Workspace"
        workspace.mkdir(parents=True)
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": "", "CLAUDE_CONFIG_DIR": "", "PAMET_VKLADANI": "1"}))
        self.enterContext(patch.object(providers, "WORKSPACE", workspace))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch.object(providers, "_command", return_value=["mock-cli"]))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.calls = []
        self.ready, self.release = threading.Event(), threading.Event()
        self.entered, self.resume = threading.Event(), threading.Event()
        self.blocked = None
        self.resolve = core.Chat._sources
        self.sources = self.enterContext(patch.object(core.Chat, "_sources", side_effect=self.lookup))
        self.chat = core.Chat(self.root, core.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=2))
        self.addCleanup(self.resume.set)
        self.addCleanup(self.release.set)

    def send(self, rid, cid=None, *, wait, **extra):
        body = dict(provider="codex", text=rid, permission="bypass", chat_id=cid, request_id=rid)
        cid = self.chat.submit(body | extra)["chat_id"]
        if wait:
            self.wait()
        return cid

    def wait(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        rid = options["request_id"]
        self.calls.append(rid)
        if rid == "hold":
            self.input = options["live_input"]
            self.ready.set()
            self.release.wait(8)
        return "Reply " + rid

    def lookup(self, request):
        if request.text == self.blocked:
            self.entered.set()
            if not self.resume.wait(4):
                raise TimeoutError()
        return self.resolve(request)

    def running(self):
        self.cid = self.send("hold", wait=False)
        self.assertTrue(self.ready.wait(3))

    def pending(self):
        self.running()
        self.blocked = "next"
        self.send("next", self.cid, wait=False)
        future = self.pool.submit(self.input.take)
        self.assertTrue(self.entered.wait(2))
        return future

    def test_cancel_during_start_skips_dispatch(self):
        self.blocked = "starting"
        self.send("starting", wait=False)
        self.assertTrue(self.entered.wait(2))
        stop = self.pool.submit(self.chat.stop, {"request_id": "starting"})
        self.assertEqual(stop.result(1)["status"], "stopped")
        self.resume.set()
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing, 3))
        self.assertFalse(self.calls)
        self.assertEqual(self.chat.receipt("starting")["status"], "stopped")

    def test_changed_account_during_start_blocks_dispatch(self):
        self.blocked = "starting"
        self.send("starting", wait=False)
        self.assertTrue(self.entered.wait(2))
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE provider_accounts SET changed=changed+1 WHERE id='codex'")
        self.resume.set()
        self.wait()
        self.assertEqual(self.chat.receipt("starting")["status"], "error")
        self.assertFalse(self.calls)

    def test_revoked_access_during_start_blocks_dispatch(self):
        destination = self.enterContext(patch.object(self.chat, "_destination", return_value=("before", True)))
        self.blocked = "starting"
        self.send("starting", wait=False)
        self.assertTrue(self.entered.wait(2))
        destination.return_value = ("after", False)
        self.resume.set()
        self.wait()
        self.assertEqual(self.chat.receipt("starting")["status"], "error")
        self.assertFalse(self.calls)

    def test_plan_edit_does_not_block_stop_or_revive_a_stopped_job(self):
        self.running()
        events.progress(dict(request_id="hold", chat_id=self.cid),
                        dict(type="item.updated", item=dict(type="todo_list",
                             items=[dict(text="Check queue", status="in_progress")])))
        self.blocked = "revision"
        edit = dict(provider="codex", chat_id=self.cid, workflow="revise",
                    request_id="revision", text="revision", plan_from="hold")
        future = self.pool.submit(self.chat.submit, edit)
        self.assertTrue(self.entered.wait(2))
        stop = self.pool.submit(self.chat.stop, {"request_id": "hold"})
        self.assertEqual(stop.result(1)["status"], "stopped")
        self.resume.set()
        with self.assertRaises(core.Problem):
            future.result(2)
        self.assertFalse(self.chat.pending)

    def test_cancel_head_during_join_cannot_steer_the_next_message(self):
        future = self.pending()
        self.send("tail", self.cid, wait=False)
        self.assertIsNone(self.pool.submit(self.input.take).result(1))
        stop = self.pool.submit(self.chat.stop, {"request_id": "next", "only_if_queued": True})
        self.assertEqual(stop.result(1)["status"], "stopped")
        self.resume.set()
        self.assertIsNone(future.result(2))
        self.assertEqual(self.chat.receipt("next")["status"], "stopped")
        self.assertEqual(self.chat.receipt("tail")["status"], "queued")
        self.assertEqual(self.input.take().rid, "tail")
        self.input.resolve(True)

    def test_account_selection_changed_during_join_keeps_original_queue(self):
        future = self.pending()
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("INSERT INTO provider_accounts(id,provider,name) VALUES('second','codex','Second')")
            self.chat.db.execute("INSERT OR REPLACE INTO account_selection VALUES('codex','second')")
        self.resume.set()
        self.assertIsNone(future.result(2))
        self.assertEqual(self.chat.receipt("next")["status"], "queued")
        self.assertIsNone(self.input.take())
        self.assertTrue(self.chat.pending["next"].separate)

    def test_endpoint_changed_during_join_never_receives_the_queued_request(self):
        destination = self.enterContext(patch.object(self.chat, "_destination", return_value=("before", True)))
        future = self.pending()
        destination.return_value = ("after", True)
        self.resume.set()
        self.assertIsNone(future.result(2))
        self.assertEqual(self.chat.receipt("next")["status"], "queued")
        self.assertFalse(self.input.job.sending)
        self.release.set()
        self.wait()
        self.assertEqual(self.chat.receipt("hold")["status"], "done")
        self.assertEqual(self.chat.receipt("next")["status"], "error")
        self.assertEqual(self.calls, ["hold"])

    def test_scope_change_and_restore_during_join_remains_separate(self):
        future = self.pending()
        self.chat.edit(self.cid, dict(permission="read-only"))
        self.chat.edit(self.cid, dict(permission="bypass"))
        self.resume.set()
        self.assertIsNone(future.result(2))
        self.assertIsNone(self.input.take())
        self.assertTrue(self.chat.pending["next"].separate)

    def test_stop_running_job_during_join_leaves_followup_runnable(self):
        future = self.pending()
        self.assertEqual(self.chat.stop({"request_id": "hold"})["status"], "stopped")
        self.resume.set()
        self.assertIsNone(future.result(2))
        self.release.set()
        self.wait()
        self.assertEqual(self.calls, ["hold", "next"])

    def test_confirmed_mismatch_checked_once_and_restored_separately(self):
        self.running()
        self.enterContext(patch.object(core.Chat, "_destination", return_value=("other-endpoint", False)))
        self.send("next", self.cid, wait=False)
        self.sources.reset_mock()
        for _ in range(10):
            self.assertIsNone(self.input.take())
        self.assertEqual(self.sources.call_count, 1)
        request = self.sources.call_args.args[0]
        self.assertEqual(request.token, "other-endpoint")
        expected_scope = self.resolve(request)[-1]
        self.assertNotEqual(expected_scope, self.input.job.context_scope)
        self.chat.interrupt()
        self.release.set()
        self.chat.close()
        self.chat = core.Chat(self.root, core.native_provider)
        self.wait()
        self.assertEqual(self.calls, ["hold", "next"])
        self.assertEqual(self.chat.receipt("hold")["status"], "interrupted")
        self.assertEqual(self.chat.receipt("next")["status"], "done")
        with self.chat.lock:
            row = self.chat.db.execute("SELECT separate_turn,context_scope FROM turns WHERE request_id='next'").fetchone()
        self.assertEqual(tuple(row), (1, expected_scope))

    def test_timeout_backoff_then_fresh_lookup(self):
        self.running()
        self.send("next", self.cid, wait=False)
        self.sources.side_effect = core.Problem(409, "Test endpoint timed out")
        self.assertIsNone(self.input.take())
        self.sources.side_effect = self.lookup
        self.sources.reset_mock()
        self.assertIsNone(self.input.take())
        self.sources.assert_not_called()
        with self.chat.lock:
            self.chat.pending["next"].retry_input_at = 0
        self.assertEqual(self.input.take().rid, "next")
        self.sources.assert_called_once()
        self.input.resolve(True)
