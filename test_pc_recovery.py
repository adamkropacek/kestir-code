"""Regression coverage for failed Windows turns, host capacity and draft recovery."""
import io
import json
import re
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

from playwright.sync_api import expect

import core
import mobile
import providers
import test_browser


PC = dict(online=True, providers=["claude", "codex"], models=[], folders=[],
          claude_signed_in=True, default_folder=r"C:\Users\Test\AppData\Local\KESTIR Core\Workspace")
ORIGINAL = dict(machine="pc", permission="bypass", effort="high", pc_workspace="default", model="")
ERROR = "No reply from the PC. Check the selected CLI and its sign-in on Windows."


class Recovery(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home))
        self.enterContext(patch.object(core, "WORKERS_PER_HOST", 3))
        self.release = threading.Event()
        self.calls = []
        self.pc_started = threading.Event()
        self.three_started = threading.Event()

        def run(name, text, history, image, cancel, *, options):
            self.calls.append((text, options["machine"], history))
            if text == "other PC":
                self.pc_started.set()
            if text.startswith("hold"):
                if len([t for t, *_ in self.calls if t.startswith("hold")]) >= 3:
                    self.three_started.set()
                if not self.release.wait(5):
                    raise AssertionError("gated job timed out")
            return "OK"

        self.chat = core.Chat(self.home / "db", run)
        self.addCleanup(self.chat.close)
        self.addCleanup(self.release.set)
        self.chat.pc_info = dict(PC)
        self.chat.server_info = dict(PC)

    def send(self, rid, machine="mac", cid=None, **kw):
        return self.chat.submit(dict(provider="claude", machine=machine, chat_id=cid,
                                     text=rid.replace("_", " "), request_id=rid, **kw))["chat_id"]

    def wait(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.executing and not self.chat.pending, 3))

    def test_saturated_mac_does_not_block_pc_or_reorder_same_chat(self):
        for i in range(3):
            self.send(f"hold{i}")
        self.assertTrue(self.three_started.wait(2))
        cid = self.send("waiting_on_mac")
        self.send("later_PC", "pc", cid)
        self.send("other_PC", "pc")
        self.assertTrue(self.pc_started.wait(2))
        self.assertEqual(len(self.calls), 4)
        self.assertEqual([m["status"] for m in self.chat.detail(cid)["messages"]], ["queued", "queued"])
        self.release.set()
        self.wait()
        self.assertEqual(self.calls[-2:], [("waiting on mac", "mac", []),
                                          ("later PC", "pc", [("waiting on mac", "OK")])])

    def test_each_remote_keeps_its_own_bound(self):
        for i in range(4):
            self.send(f"hold{i}", "pc")
        self.assertTrue(self.three_started.wait(2))
        self.send("elsewhere", "server")
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: self.chat.receipt("elsewhere")["status"] == "done", 2))
        self.assertEqual(self.chat.receipt("hold3")["status"], "queued")
        self.release.set()
        self.wait()
        self.assertEqual(len(self.calls), 5)

    def test_signed_out_fails_before_queue_and_keeps_draft(self):
        self.chat.pc_info = dict(PC, claude_signed_in=False)
        self.chat.save_draft(dict(provider="claude", text="draft", **ORIGINAL))
        with self.assertRaisesRegex(core.Problem, "signed out on the PC"):
            self.send("draft", "pc")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.chat.list_chats()["chats"], [])
        self.assertEqual(self.chat.drafts()["drafts"][0]["text"], "draft")
        self.chat.submit(dict(provider="codex", text="ok", request_id="other", machine="pc"))
        self.wait()
        self.assertEqual(self.calls, [("ok", "pc", [])])
        self.chat.pc_info = dict(PC)
        self.send("draft", "pc")
        self.wait()
        self.assertEqual(self.calls[-1][:2], ("draft", "pc"))

    def test_signed_out_status_can_be_refreshed_immediately(self):
        self.chat.provider = core.native_provider
        with patch("pc.status", side_effect=[dict(PC, claude_signed_in=False), PC]) as status:
            self.assertIs(self.chat.pc_status()["claude_signed_in"], False)
            self.assertIs(self.chat.pc_status()["claude_signed_in"], True)
            self.assertIs(self.chat.pc_status()["claude_signed_in"], True)
            self.assertEqual(status.call_count, 2)

    def test_interrupt_and_read_receipts_invalidate_cached_state(self):
        cid = self.send("finished")
        self.wait()
        updated = self.chat.detail(cid)["updated_at"]
        self.assertFalse(self.chat.list_changed(f"1-{updated}-1")["changed"])
        self.chat.mark_read(dict(chat_id=cid, request_id="finished"))
        self.assertTrue(self.chat.list_changed(f"1-{updated}-1")["changed"])
        self.assertFalse(self.chat.list_changed(f"1-{updated}-0")["changed"])
        self.assertFalse(self.chat.list_changed(f"1-{updated}")["changed"])
        with self.chat.lock:
            self.send("next", cid=cid)
            before = self.chat.detail(cid)["updated_at"]
            self.chat.interrupt()
            self.assertTrue(self.chat.list_changed(f"1-{before}")["changed"])
            self.assertEqual(self.chat.detail(cid)["status"], "queued")  # Never started, so it waits for the next launch.

    def test_folder_lost_before_launch_has_no_phantom_finish(self):
        folder = self.home / "project"
        folder.mkdir()
        wid = self.chat.register_workspace(folder)["id"]
        with self.chat.lock:
            cid = self.send("gone", workspace_id=wid)
            folder.rename(self.home / "moved")
        self.wait()
        message, = self.chat.detail(cid)["messages"]
        self.assertEqual((message["status"], message["started_at"], message["finished_at"]), ("error", None, None))
        self.assertEqual(self.calls, [])

    def test_only_structured_error_codes_change_diagnostics(self):
        for raw, reason in [
            (dict(type="turn.failed", error=dict(code="context_length_exceeded", message="private")), "context"),
            (dict(type="result", is_error=True, error="authentication_failed", result="private"), "auth"),
            (dict(type="turn.failed", error=dict(type="rate_limit_error")), "limit"),
            (dict(type="turn.failed", error=dict(message="private authentication_failed")), "failed"),
            (dict(type="result", subtype="success", is_error=True, result="private"), "failed"),
        ]:
            with self.subTest(reason=reason):
                process = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(json.dumps(raw).encode()))
                process.wait.return_value = 1
                with self.assertRaises(providers.ProviderError) as err:
                    providers._stream(process, b"test", {}, time.monotonic()+3, threading.Event(), idle_timeout=1)
                self.assertEqual(err.exception.reason, reason)
                self.assertNotIn("private", str(err.exception))
        with self.assertRaises(providers.ProviderError) as err:
            providers.claude_result('{"type":"result","subtype":"success","result":""}')
        self.assertEqual(err.exception.reason, "empty")
        self.assertEqual(providers.claude_result('{"type":"result","subtype":"success","result":"ok"}\nnoise'), "ok")


class RecoveryUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(test_browser, "QA", self.root))

    def test_imported_pc_failure_recovery_is_explicit(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            q = p.locator
            with server.chat.lock, server.chat.db as db:
                db.execute("""INSERT INTO chats(id,title,provider,updated_at,machine,permission)
                           VALUES ('import-claude-case','Single choice','claude',10,'mac','read-only')""")
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,error,
                           started_at,finished_at,options) VALUES ('failed','import-claude-case',randomblob(32),
                           'Where is this running?',0,1000,'error',?,170000,171741,?)""",
                           (ERROR, json.dumps(dict(ORIGINAL, workspace_id="default", server_workspace="/private"))))
            saved = server.chat.detail("import-claude-case")
            self.assertEqual(saved["messages"][0]["run"], ORIGINAL)
            self.assertNotIn("run", mobile.mobile_chat(saved)["messages"][0])
            self.enterContext(patch.object(server.chat, "pc_status", return_value=PC))
            server.chat.pc_info = PC
            p.evaluate("kestir.reload()")
            q('[data-chat-id="import-claude-case"]').click()
            expect(q(".turn-target")).to_contain_text("PC workspace")
            expect(q(".turn-target")).to_contain_text("Bypass permission")
            expect(q(".turn-duration")).to_contain_text("Queued 2:49")
            q("#message").fill("Separate text")
            q(".recover-prompt").click()
            expect(q("#recover-target")).to_be_visible()
            expect(q("#recover-current")).to_contain_text("MacBook")
            expect(q("#recover-original")).to_contain_text("PC")
            q("#recover-cancel").click()
            expect(q("#message")).to_have_value("Separate text")
            expect(q("#permission")).to_have_value("read-only")
            q(".recover-prompt").click()
            q("#recover-keep").click()
            expect(q("#machine")).to_have_value("mac")
            expect(q("#message")).to_have_value("Separate text\n\nWhere is this running?")
            q(".recover-prompt").click()
            q("#recover-restore").click()
            expect(q("#machine")).to_have_value("pc")
            expect(q("#permission")).to_have_value("bypass")
            expect(q("#effort")).to_have_value("high")
            expect(q("#pc-state")).to_have_text("Online")
            expect(q("#workspace")).to_have_attribute("title", re.compile(r"KESTIR Core"))
            expect(q("#message")).to_have_value("Separate text\n\nWhere is this running?")
            self.assertEqual(self.requests, [])
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0][4]["machine"], "pc")
            self.assertEqual(self.calls[0][2], [("Where is this running?", core.UNFINISHED)])

    def test_windows_sign_in_blocks_only_claude_and_keeps_input(self):
        with self.site(self.playwright.chromium, 1150, 770) as (p, server):
            state = self.enterContext(patch.object(server.chat, "pc_status", return_value=dict(PC, claude_signed_in=False)))
            q = p.locator
            q("#provider").select_option("claude")
            q("#machine").select_option("pc")
            q("#message").fill("Please keep this text")
            expect(q("#pc-state")).to_have_text("Signed out")
            expect(q("#notice")).to_contain_text("Sign in to Claude Code on the PC")
            expect(q("#send")).to_be_disabled()
            q("#provider").select_option("codex")
            expect(q("#send")).to_be_enabled()
            expect(q("#notice")).to_be_hidden()
            q("#provider").select_option("claude")
            state.return_value = PC
            q("#pc-state").click()
            expect(q("#pc-state")).to_have_text("Online")
            expect(q("#notice")).to_be_hidden()
            expect(q("#send")).to_be_enabled()
            expect(q("#message")).to_have_value("Please keep this text")
            self.assertEqual(self.requests, [])
