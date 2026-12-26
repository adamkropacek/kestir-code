"""Loopback integration tests. No provider, account or real chat data is used."""

import base64
import concurrent.futures
from contextlib import closing
import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import providers

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


class ChatTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "data"
        self.calls = []
        self.ready = threading.Event()
        self.cancelled = threading.Event()
        self.launch()
        self.addCleanup(self.close)

    def fake(self, name, text, history, image, cancel):
        self.calls.append((name, text, history, image))
        if text == "wait":
            self.ready.set()
            if cancel.wait(4):
                self.cancelled.set()
            return "late reply"
        if text == "bad":
            raise Exception("fake internal diagnostic")
        return "reply " + text

    def launch(self, **kwargs):
        self.server = core.make_server(state_dir=self.root, provider=self.fake, port=0, **kwargs)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.02,))
        self.thread.start()
        self.host = "127.0.0.1:" + str(self.server.server_port)
        self.headers = {"Origin": "http://" + self.host, "Content-Type": "application/json", "X-Kestir": "1"}

    def close(self):
        self.server.shutdown()
        self.thread.join(2)
        self.server.server_close()

    def request(self, path, data=None, headers=None, status=200):
        client = http.client.HTTPConnection(self.host, timeout=4)
        try:
            if data is None:
                client.request("GET", path, headers=headers or {})
            else:
                client.request("POST", path, json.dumps(data), self.headers if headers is None else headers)
            response = client.getresponse()
            body = json.loads(response.read())
            self.assertEqual(status, response.status, body)
            return body
        finally:
            client.close()

    def submit(self, rid, text, chat=None, provider="codex", status=200, **extra):
        return self.request("/api/messages", dict(request_id=rid, provider=provider, text=text,
                                                  chat_id=chat, **extra), status=status)

    def wait_for(self, cid, status="done"):
        limit = time.monotonic() + 3
        while time.monotonic() < limit:
            detail = self.request("/api/chats/" + cid)
            if detail["status"] == status:
                return detail["messages"]
            time.sleep(.015)
        self.fail(detail)

    def test_racing_retries_and_restart(self):
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            acks = list(pool.map(lambda _: self.submit("one", "wait"), range(5)))
        self.assertEqual(len({ack["chat_id"] for ack in acks}), 1)
        cid = acks[0]["chat_id"]
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(1, len(self.calls))
        self.submit("one", "changed", status=409)
        self.assertEqual("queued", self.submit("two", "busy", cid)["status"])
        if providers.WINDOWS:
            win = providers.win_provider
            self.assertTrue(win.check_folder(self.root))
            self.assertIn(win._win32().owner_sid(self.root), (win._win32().user_sid(), win._ADMINISTRATORS))
        else:
            self.assertEqual(0o700, self.root.stat().st_mode & 0o777)
        with closing(sqlite3.connect(self.root / "chat.sqlite3")) as db:
            self.assertEqual(("wait", "running"), db.execute("SELECT text,status FROM turns").fetchone())
        self.close()
        self.launch()
        # The started message never repeats. The one that only waited runs after the restart.
        self.assertEqual("interrupted", self.submit("one", "wait")["status"])
        self.assertEqual(["interrupted", "done"], [m["status"] for m in self.wait_for(cid)])
        self.assertEqual(["wait", "busy"], [c[1] for c in self.calls])

    def test_stale_database_after_unclean_exit(self):
        cid = self.submit("sent", "sample")["chat_id"]
        self.wait_for(cid)
        self.close()
        with closing(sqlite3.connect(self.root / "chat.sqlite3")) as db, db:
            db.execute("UPDATE turns SET status='running',reply=NULL")
        self.launch()
        self.assertEqual("interrupted", self.submit("sent", "sample")["status"])
        self.assertIsNone(self.wait_for(cid, "interrupted")[0]["reply"])
        self.assertFalse(self.server.chat.busy())
        self.assertEqual(1, len(self.calls))

    def test_lost_ack_keeps_one_durable_request(self):
        client = http.client.HTTPConnection(self.host, timeout=3)
        body = {"request_id": "lost", "provider": "codex", "text": "wait"}
        client.request("POST", "/api/messages", json.dumps(body), self.headers)
        client.close()
        self.assertTrue(self.ready.wait(2))
        ack = self.submit("lost", "wait")
        self.assertEqual("running", ack["status"])
        self.assertEqual(1, len(self.calls))

    def test_histories_survive_a_provider_switch(self):
        a = self.submit("a", "first")["chat_id"]
        self.wait_for(a)
        b = self.submit("b", "second", provider="claude")["chat_id"]
        self.wait_for(b)
        self.submit("c", "third", a, "claude")
        messages = self.wait_for(a)
        self.assertEqual(["codex", "claude"], [m["provider"] for m in messages])
        self.assertEqual("claude", self.calls[-1][0])
        self.assertEqual(2, len(messages))
        self.assertEqual("reply third", messages[-1]["reply"])
        self.assertEqual([], self.calls[1][2])
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.
        self.assertEqual(2, len(self.request("/api/chats")["chats"]))
        self.assertEqual("done", self.submit("a", "first")["status"])

    def test_claude_reset_windows_are_local_bounded_and_survive_restart(self):
        now = core.now()
        data = {"unifiedWindows": {
            "five_hour": {"resetsAt": (now+3600000)//1000, "utilization": .12},
            "seven_day": {"resetsAt": now+86400000, "utilization": 1.2},
            "other": {"resetsAt": now+3000, "extra": "never return"}}}
        self.server.chat.record_limits(data)
        self.close()
        self.launch()
        report = self.request("/api/usage")["claude"]
        self.assertEqual(12, report["session"]["usedPct"])
        self.assertEqual(100, report["weekly"]["usedPct"])
        self.assertEqual(((now+3600000)//1000)*1000, report["session"]["resetAtMs"])
        self.assertEqual(now+86400000, report["weekly"]["resetAtMs"])
        self.assertNotIn("other", report)
        for reset in (None, True, float("nan"), -1, now-1, now+86400000, "bad"):
            self.server.chat.record_limits({"rateLimitType": "five_hour", "resetsAt": reset})
        self.assertEqual(report, self.request("/api/usage")["claude"])
        self.server.chat.record_limits({"rateLimitType": "five_hour", "resetsAt": now+3000})
        self.assertIsNone(self.request("/api/usage")["claude"]["session"]["usedPct"])
        with patch.object(core, "now", return_value=now+86400001):
            self.assertEqual({}, self.request("/api/usage"))

    def test_stale_queue_cancel_cannot_stop_a_running_message(self):
        cid = self.submit("live", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        self.submit("later", "still queued", cid)
        def cancel(rid):
            return self.request("/api/stop", {"request_id":rid, "only_if_queued":True})["status"]
        self.assertEqual(cancel("live"), "running")
        self.assertFalse(self.cancelled.is_set())
        self.assertEqual(cancel("later"), "stopped")
        self.request("/api/stop", {"request_id":"live", "only_if_queued":"yes"}, status=400)
        self.assertEqual(self.request("/api/stop", {"request_id":"live"})["status"], "stopped")
        self.assertTrue(self.cancelled.wait(2))
        self.assertEqual([x[1] for x in self.calls], ["wait"])

    def test_stop_running_and_queued(self):
        a = self.submit("a", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        b = self.submit("b", "skip", a)["chat_id"]
        for rid in ["b", "a", "a"]:
            self.assertEqual("stopped", self.request("/api/stop", {"request_id": rid})["status"])
        self.assertTrue(self.cancelled.wait(2))
        self.assertIsNone(self.wait_for(a, "stopped")[0]["reply"])
        self.wait_for(b, "stopped")
        self.submit("c", "ok", a)
        self.wait_for(a)
        self.assertEqual(["wait", "ok"], [c[1] for c in self.calls])
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.

    def test_input_and_http_guards(self):
        self.request("/api/chats", headers={"Host": "other.invalid"}, status=403)
        for override in [{"Origin": "https://other.invalid"}, {"Origin": ""}, {"X-Kestir": ""}]:
            self.request("/api/messages", {}, self.headers | override, 403)
        self.request("/api/messages", {}, self.headers | {"Content-Type": "text/plain"}, 415)
        self.request("/api/messages", [], status=400)
        self.request("/api/stop", {"request_id": "none"}, status=404)
        self.submit("a", "x", "missing", status=404)
        self.submit("a", "x", provider="sh", status=400)
        self.submit("a", "x", cwd="/", status=400)
        self.submit("a", " ", status=400)
        self.submit("a", "x" * 32001, status=400)
        self.submit("a", "x", image="file:///tmp/file", status=400)
        self.submit("a", "x", image=PNG[:-8] + "AAAAAAAA", status=400)
        self.assertEqual([], self.calls)

    def test_error_sanitization_and_recovery(self):
        cid = self.submit("a", "bad")["chat_id"]
        failed = self.wait_for(cid, "error")[0]
        self.assertNotIn("diagnostic", failed["error"])
        self.assertIsNone(failed["reply"])
        self.submit("b", "ok", cid)
        self.wait_for(cid)
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.

    def test_image_only_and_no_blob_in_response(self):
        cid = self.submit("shot", "", image=PNG)["chat_id"]
        message = self.wait_for(cid)[0]
        self.assertIs(message["has_image"], True)
        self.assertNotIn("base64", str(message))
        self.assertEqual(base64.b64decode(PNG.split(",")[1]), self.calls[-1][-1])

    def test_native_capability_and_meter(self):
        self.close()
        self.launch(capability="dummy-local-capability", usage_provider=lambda: {"codex": {"plan": "test"}})
        self.request("/api/chats", status=403)
        self.request("/api/usage", headers={"Cookie": "kestir=incorrect"}, status=403)
        self.request("/api/messages", {}, status=403)
        cookie = {"Cookie": "kestir=dummy-local-capability"}
        self.assertEqual({"codex": {"plan": "test"}}, self.request("/api/usage", headers=cookie))
        self.server.usage_provider = lambda: 1 / 0
        self.assertEqual({}, self.request("/api/usage", headers=cookie))
        self.headers.update(cookie)
        self.submit("a", "wait")
        self.assertTrue(self.ready.wait(2))
        self.assertTrue(self.server.chat.busy())
        self.request("/api/stop", {"request_id": "a"})
        self.assertFalse(self.server.chat.busy())

    def test_parallel_limit_and_fairness(self):
        limit = core.WORKERS_PER_HOST
        # Three long runs once blocked every other conversation on the Mac.
        self.assertGreater(limit, 3)
        chats = [self.submit(f"p{x}", "wait")["chat_id"] for x in range(limit + 1)]
        for cid in chats[:limit]:
            self.wait_for(cid, "running")
        self.wait_for(chats[-1], "queued")
        self.assertEqual(limit, len(self.calls))
        self.request("/api/stop", {"request_id": "p1"})
        self.wait_for(chats[-1], "running")
        # A request is durably marked running before the adapter starts.
        for _ in range(100):
            if len(self.calls) == limit + 1:
                break
            time.sleep(.01)
        self.assertEqual(limit + 1, len(self.calls))

    def test_serial_order_queue_stop_and_active_status(self):
        cid = self.submit("first", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        for rid in ["second", "third", "fourth"]:
            self.submit(rid, rid, cid)
        self.request("/api/stop", {"request_id": "third"})
        detail = self.request("/api/chats/" + cid)
        self.assertEqual(("running", "first", 2), (detail["status"], detail["active_request_id"], detail["queued_count"]))
        self.request("/api/stop", {"request_id": "first"})
        self.wait_for(cid)
        self.assertEqual(["wait", "second", "fourth"], [c[1] for c in self.calls])
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.
        detail = self.request("/api/chats/" + cid)
        self.assertIsNone(detail["active_request_id"])
        self.assertEqual([("first","stopped",None), ("second","done","reply second"),
                          ("third","stopped",None), ("fourth","done","reply fourth")],
                         [(m["request_id"],m["status"],m["reply"]) for m in detail["messages"]])

    def test_unfinished_prompts_are_not_replayed(self):
        cid = self.submit("cut", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        self.submit("never", "cancelled before start", cid)
        self.request("/api/stop", {"request_id": "never"})
        self.request("/api/stop", {"request_id": "cut"})
        with self.server.chat.lock, self.server.chat.db as db:
            db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,error)
                          VALUES ('offline',?,x'01','lost in an outage',0,1,'error','failed')""", (cid,))
        self.submit("next", "continue", cid)
        self.wait_for(cid)
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.

    def test_restart_runs_messages_that_never_started(self):
        cid = self.submit("started", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        self.submit("waiting", "still to do", cid)
        self.submit("phone_waiting", "from phone", cid)
        self.close()
        self.launch()
        self.wait_for(cid, "interrupted")
        deadline = time.monotonic() + 3
        while self.server.chat.receipt("waiting")["status"] != "done" and time.monotonic() < deadline:
            time.sleep(.015)
        status = {m["request_id"]: m["status"] for m in self.request("/api/chats/" + cid)["messages"]}
        self.assertEqual({"started": "interrupted", "waiting": "done", "phone_waiting": "interrupted"}, status)
        self.assertEqual(1, sum(c[1] == "wait" for c in self.calls))
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.

    def test_queued_followups_keep_individual_messages(self):
        cid = self.submit("first", "wait", effort="high")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        for rid, effort in (("a", "high"), ("b", "high"), ("c", "medium"), ("d", "high")):
            self.submit(rid, rid, cid, effort=effort)
        self.request("/api/stop", {"request_id": "first"})
        self.wait_for(cid)
        self.assertEqual(["wait","a","b","c","d"], [c[1] for c in self.calls])

    def test_failed_followup_does_not_consume_or_rewrite_the_next_message(self):
        cid = self.submit("first", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        self.submit("a", "bad", cid)
        self.submit("b", "next followup", cid)
        self.request("/api/stop", {"request_id": "first"})
        self.wait_for(cid)
        self.assertEqual(["wait", "bad", "next followup"], [call[1] for call in self.calls])
        self.assertEqual("error", self.server.chat.receipt("a")["status"])
        self.assertEqual("done", self.server.chat.receipt("b")["status"])
        self.assertEqual([("wait", ""), ("bad", "")], self.calls[-1][2])

    def test_bounded_queue_and_duplicate_when_full(self):
        cid = self.submit("one", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        for x in range(core.MAX_PENDING):
            self.submit(f"m{x}", "x", cid)
        self.submit("too-many", "x", cid, status=429)
        self.assertEqual("queued", self.submit("m0", "x", cid)["status"])
        self.request("/api/stop", {"request_id": "m0"})
        self.submit("too-many", "x", cid)

    def test_worker_error_does_not_repeat_or_lose_followup(self):
        records = []
        def typed(name, text, history, image, cancel, *, options):
            records.append((text, dict(options)))
            if text == "bad":
                raise TypeError("provider failure, must not retry without options")
            return "ok"

        self.close()
        self.server = core.make_server(state_dir=self.root, port=0, provider=typed)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.02,))
        self.thread.start()
        self.host = "127.0.0.1:" + str(self.server.server_port)
        self.headers["Origin"] = "http://" + self.host
        selected = self.server.chat.register_workspace(self.root.parent)
        cid = self.submit("x", "bad", effort="high", permission="workspace-write",
                          workspace_id=selected["id"])["chat_id"]
        self.submit("y", "good", cid)
        self.assertEqual(["error", "done"], [m["status"] for m in self.wait_for(cid)])
        self.assertEqual(["bad", "good"], [r[0] for r in records])
        self.assertEqual("high", records[1][1]["effort"])
        self.assertEqual("workspace-write", records[1][1]["permission"])
        self.assertEqual(str(self.root.parent.resolve()), records[1][1]["workspace"])

    def test_metadata_branch_scope_and_workspace_restart(self):
        picked = self.server.chat.register_workspace(self.root.parent)
        self.assertIn(picked, self.request("/api/workspaces")["workspaces"])
        self.submit("x", "no", workspace_id="arbitrary", status=404)
        self.submit("x", "no", permission="danger", status=400)
        self.submit("x", "no", effort="super", status=400)
        cid = self.submit("a", "turn 1", permission="bypass", workspace_id=picked["id"])["chat_id"]
        self.wait_for(cid)
        self.submit("b", "turn 2", cid)
        self.wait_for(cid)
        detail = self.request("/api/chats/" + cid, {"title": "Work", "group": "Org", "color": "#12ab34"})
        self.assertEqual(("Work", "Org", "#12ab34"), (detail["title"], detail["group"], detail["color"]))
        branch = self.request("/api/branch", {"chat_id": cid, "request_id": "a", "provider": "claude"})
        self.assertEqual(cid, branch["parent_id"])
        self.assertEqual("bypass", branch["permission"])
        self.assertEqual(picked["id"], branch["workspace_id"])
        self.assertEqual(1, len(branch["messages"]))
        self.assertEqual("turn 1", branch["messages"][0]["text"])
        self.assertNotEqual("a", branch["messages"][0]["request_id"])
        self.submit("c", "branch", branch["id"], provider="claude")
        self.wait_for(branch["id"])
        self.assertEqual([], self.calls[-1][2])  # Native transcripts never travel as text.
        self.assertEqual(2, len(self.wait_for(cid)))
        self.close()
        self.launch()
        self.assertEqual(picked, self.server.chat.workspace(picked["id"]))
        self.assertEqual("Work", self.request("/api/chats/" + cid)["title"])

    def test_draft_does_not_resurrect(self):
        d = {"chat_id": None, "provider": "codex", "text": "draft", "request_id": "drafted"}
        self.request("/api/drafts", d)
        self.assertEqual("draft", self.request("/api/drafts")["drafts"][0]["text"])
        self.submit("drafted", "draft")
        self.request("/api/drafts", d)
        self.assertEqual([], self.request("/api/drafts")["drafts"])
        self.request("/api/drafts", dict(d, request_id=None, text="next"))
        self.request("/api/drafts", d)
        self.assertEqual("next", self.request("/api/drafts")["drafts"][0]["text"])
        self.request("/api/drafts", dict(d, text="", request_id=None))
        self.assertEqual([], self.request("/api/drafts")["drafts"])

    def test_extensions_require_http_guards(self):
        seen = []
        def route(server, method, path, body):
            seen.append((method, path, body))
            if path == "/api/custom":
                return {"method": method}
        self.server.extension_route = route
        self.request("/api/custom", {}, self.headers | {"Origin": "https://invalid"}, 403)
        self.assertEqual([], seen)
        self.assertEqual("GET", self.request("/api/custom")["method"])
        self.assertEqual("POST", self.request("/api/custom", {"test": True})["method"])
        self.assertEqual(("POST", "/api/custom", {"test": True}), seen[-1])
        self.request("/api/unknown", {}, status=404)

    def test_second_instance_cannot_interrupt_active_server(self):
        cid = self.submit("x", "wait")["chat_id"]
        self.assertTrue(self.ready.wait(2))
        with self.assertRaises(BlockingIOError):
            core.make_server(state_dir=self.root, provider=self.fake, port=0)
        self.wait_for(cid, "running")


class AdapterTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        fixed = patch.object(providers, "WORKSPACE", Path(temporary.name) / "scratch")
        fixed.start()
        self.addCleanup(fixed.stop)
        if providers.WINDOWS:
            # Patch the Windows launcher itself. JobProcess inherits Popen before this test starts.
            self.enterContext(patch.object(providers, "_command", side_effect=lambda name: [name + ".exe"]))
            process = patch.object(providers.win_provider, "spawn")
        else:
            process = patch.object(providers.subprocess, "Popen")
        self.spawn = process.start()
        self.addCleanup(process.stop)
        self.proc = self.spawn.return_value.__enter__.return_value
        self.proc.returncode = 0
        self.proc.poll.return_value = 0
        self.image = core.png(PNG)
        self.cancel = threading.Event()

    def test_bypass_arguments_for_both_clients(self):
        for name, flag in (("codex", "--dangerously-bypass-approvals-and-sandbox"), ("claude", "bypassPermissions")):
            self.proc.communicate.return_value = (b'{"type":"result","subtype":"success","result":"ok"}', None)
            providers.native_provider(name, "sample", [], None, self.cancel, options={"permission": "bypass"})
            args = self.spawn.call_args.args[0]
            self.assertIn(flag, args)
            self.assertNotIn("--sandbox", args)
            self.assertNotIn("--tools", args)

    def test_codex_stdin_and_private_attachment(self):
        def answer(data, **options):
            self.assertEqual("user text", data.decode())
            args = self.spawn.call_args.args[0]
            self.assertNotIn("user text", str(args))
            self.assertIn("read-only", args)
            self.assertEqual(self.image, Path(args[args.index("--image") + 1]).read_bytes())
            return b"codex reply", None

        self.proc.communicate.side_effect = answer
        result = providers.native_provider("codex", "user text", [("old turn", "reply")], self.image, self.cancel)
        self.assertEqual("codex reply", result)
        self.assertEqual([], list(providers.WORKSPACE.iterdir()))
        if providers.WINDOWS:
            self.assertEqual(providers.WORKSPACE, self.spawn.call_args.args[1])
            self.assertNotIn("OPENAI_API_KEY", self.spawn.call_args.args[2])
            return
        self.assertEqual(providers.WORKSPACE, self.spawn.call_args.kwargs["cwd"])
        self.assertFalse(self.spawn.call_args.kwargs.get("shell"))
        self.assertNotIn("OPENAI_API_KEY", self.spawn.call_args.kwargs["env"])

    def test_claude_stdin_and_typed_reply(self):
        output = {"type": "result", "subtype": "success", "result": "text"}
        self.proc.communicate.return_value = (json.dumps(output).encode(), None)
        result = providers.native_provider("claude", "sample", [], self.image, self.cancel)
        content = json.loads(self.proc.communicate.call_args.args[0])["message"]["content"]
        self.assertEqual(content[0]["text"], "sample")
        self.assertEqual(base64.b64decode(content[1]["source"]["data"]), self.image)
        self.assertEqual(result, "text")
        self.assertNotIn("sample", str(self.spawn.call_args))
        output["is_error"] = True
        self.proc.communicate.return_value = (json.dumps(output).encode(), None)
        with self.assertRaises(RuntimeError):
            providers.native_provider("claude", "sample", [], None, self.cancel)

    def test_explicit_effort_reaches_both_clients(self):
        for level in ("default", *providers.EFFORT_LEVELS):
            expected = level
            for name in ("codex", "claude"):
                self.proc.communicate.return_value = (b'{"type":"result","subtype":"success","result":"ok"}', None)
                providers.native_provider(name, "sample", [], None, self.cancel, options={"effort": level})
                args = self.spawn.call_args.args[0]
                if level == "default":
                    self.assertNotIn("--effort", args)
                    self.assertFalse(any(value.startswith("model_reasoning_effort=") for value in args))
                elif name == "codex":
                    self.assertIn(f'model_reasoning_effort="{expected}"', args)
                else:
                    self.assertEqual(expected, args[args.index("--effort")+1])

    def test_cancel_before_dispatch(self):
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            providers.native_provider("codex", "skip", [], None, self.cancel)
        self.spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
