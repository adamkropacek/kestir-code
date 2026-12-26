"""Isolated desktop, real HTTP transport, no installed models or remote accounts needed."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

import ollama_local as ol
import pc
import providers
import test_accounts


TAG = dict(name="lab/qwen:v1", digest="a" * 64, size=6_000_000_000, capabilities=["completion"])
INFO = dict(details={"format": "gguf"}, capabilities=["completion", "vision"])
REPLY = dict(message=dict(role="assistant", content="Hello", thinking="hidden"), done=True)


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))) if self.command == "POST" else None
        self.server.calls.append((self.path, body, self.headers.get("Authorization")))
        if self.path == "/api/chat" and self.server.pause:
            self.server.waiting.set()
            self.server.pause.wait(3)
        self.send_response(self.server.code)
        self.end_headers()
        try:
            self.wfile.write(json.dumps(self.server.responses[self.path]).encode())
        except OSError:
            pass

    do_POST = do_GET


def fixture(test):
    h = test_accounts.RoutingTest()
    test.addCleanup(h.doCleanups)
    h.setUp()
    h.clock.side_effect = lambda: int(time.time() * 1000)
    service = test.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Loopback))
    service.code = 200
    service.responses = {"/api/tags": {"models": [TAG]}, "/api/show": INFO, "/api/chat": REPLY}
    service.calls, service.pause, service.waiting = [], None, threading.Event()
    h.serve(service)
    test.enterContext(patch.object(ol, "_ADDRESS", service.server_address))
    return h, service


def request(model, **extra):
    return dict(request_id="first", text="Hello", model=model, provider="custom", machine="mac",
                speed="standard", permission="read-only", effort="auto") | extra


class LocalModels(unittest.TestCase):
    def setUp(self):
        self.h, self.service = fixture(self)
        self.enterContext(patch.object(Path, "home", return_value=self.h.root.parent))
        self.api = self.h.api
        self.local = self.h.manager.ollama

    def scan(self, target="mac", action="list"):
        return self.api("ollama", dict(target=target, action=action))

    def test_scoped_chat_and_refresh(self):
        tags = self.service.responses["/api/tags"]["models"]
        for invalid in [dict(name="glm:cloud"), dict(name="cloud-run:latest"), dict(remote_host="remote"),
                        dict(remote_model="other"), dict(capabilities=["embedding"]), dict(name="<tag>"),
                        dict(digest="missing"), dict(size=True), dict(size=0), dict(model="another")]:
            tags.append(TAG | invalid)
        self.assertIn("mac", self.api("models")["ollama_targets"])
        self.assertEqual(self.api()["custom"], [])
        self.assertFalse(self.service.calls)
        result = self.scan()
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["models"], result["custom"])
        model, = result["models"]
        self.assertEqual(model["model"], TAG["name"])
        mid = model["id"]
        self.assertRegex(mid, "^ollama-[0-9a-f]{64}$")
        self.assertEqual(self.api("models")["custom"], [model])
        self.assertEqual(self.api()["custom"], [model])
        self.assertEqual(len(self.service.calls), 1)
        cid = self.api("messages", request(mid))["chat_id"]
        self.assertEqual(self.h.wait(cid)["reply"], "Hello")
        self.api("messages", request(mid, request_id="second", chat_id=cid, text="Next"))
        self.h.wait(cid)
        self.assertEqual(self.service.calls[-1], ("/api/chat", {
            "model": TAG["name"], "stream": False, "messages": [
                {"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hello"},
                {"role": "user", "content": "Next"}]}, None))
        tags.clear()
        self.assertEqual(self.scan()["custom"], [])
        self.api("messages", request(mid, request_id="removed"), status=409)

    def test_only_desktop_and_fixed_targets(self):
        self.api("ollama", dict(action="list", target="mac"), cookie="other", status=403)
        for settings in [dict(action="pull"), dict(url="http://arbitrary"), dict(target="server"),
                         dict(target=None), dict(action=[]), dict(target=["mac"])]:
            self.api("ollama", dict(action="list", target="mac") | settings, status=400)
        with patch.object(providers, "WINDOWS", True):
            self.assertEqual(ol.targets(), ["mac"])
            self.api("ollama", dict(target="pc", action="list"), status=400)
        self.assertFalse(self.service.calls)
        mid = self.scan()["models"][0]["id"]
        for extra in [dict(permission="bypass"), dict(workflow="run"), dict(machine="pc"),
                      dict(request_id="phone_test"), dict(request_id="schedule_test")]:
            self.api("messages", request(mid, **extra), status=400)
        self.assertEqual(len(self.service.calls), 1)

    def test_stale_digest_or_cloud_alias_never_gets_prompt(self):
        mid = self.scan()["models"][0]["id"]
        self.service.responses["/api/tags"] = dict(models=[TAG | dict(digest="b" * 64)])
        self.assertNotEqual(self.scan()["models"][0]["id"], mid)
        self.service.responses["/api/tags"] = dict(models=[TAG])
        mid = self.scan()["models"][0]["id"]
        self.service.responses["/api/show"] = INFO | dict(remote_host="host")
        job = self.api("messages", request(mid))
        result = self.h.wait(job["chat_id"], "error")
        self.assertIn("Ollama", result["error"])
        self.service.responses["/api/tags"] = {"models": []}
        with self.assertRaises(ol.OllamaError):
            self.local.run(mid, "private", [], None, threading.Event(), {})
        self.assertNotIn("/api/chat", [r[0] for r in self.service.calls])

    def test_same_model_on_two_computers_and_repairing(self):
        with patch.object(providers, "WINDOWS", False), patch.object(pc, "ollama_command", return_value=["one"]) as cmd:
            local, = self.scan()["models"]
            with patch.object(ol, "_request", return_value=dict(models=[TAG])) as read:
                remote, = self.scan("pc")["models"]
                read.assert_called_once_with("pc", "/api/tags", cancel=None)
            self.assertNotEqual(local["id"], remote["id"])
            self.assertEqual(len(self.local.models()), 2)
            with patch.object(ol, "_request", side_effect=[dict(models=[TAG]), INFO, REPLY]) as send:
                self.assertEqual(self.local.run(remote["id"], "Hi", [], [b"abc"], threading.Event(), {}), "Hello")
                self.assertEqual([x.args[0] for x in send.call_args_list], ["pc"] * 3)
                self.assertEqual(send.call_args.args[2]["messages"][-1]["images"], ["YWJj"])
            cmd.return_value = ["two"]
            self.assertEqual(self.local.models(), [local])
            with self.assertRaises(ol.OllamaError):
                self.local.run(remote["id"], "Hi", [], None, threading.Event(), {})
            cmd.side_effect = pc.PCError("disabled")
            self.assertEqual(ol.targets(), ["mac"])

    def test_start_is_explicit_idempotent_and_stops_own_process(self):
        with patch.object(ol, "_launch") as start, patch.object(ol, "_binary", return_value=Path("/bin/ollama")):
            child = start.return_value
            child.poll.return_value = None
            with patch.object(ol, "_catalog", side_effect=[ConnectionError(), ConnectionError(), [], []]):
                self.assertEqual(self.scan()["state"], "stopped")
                start.assert_not_called()
                self.assertEqual(self.scan(action="start")["state"], "ready")
                self.assertEqual(self.scan(action="start")["state"], "ready")
            start.assert_called_once_with("mac")
            self.local.close()
            child.terminate.assert_called_once()
            child.poll.return_value = 0

    def test_stopped_missing_and_offline_pc_no_fallback(self):
        with patch.object(ol, "_catalog", side_effect=ConnectionError), patch.object(ol, "_launch") as start, \
                patch.object(providers, "WINDOWS", False), patch.object(pc, "ollama_command", return_value=["ssh"]):
            with patch.object(pc, "_query", side_effect=pc.PCError("unavailable")):
                self.assertEqual(self.scan("pc", "start")["state"], "offline")
            with patch.object(ol, "_binary", return_value=None):
                self.assertEqual(self.scan("mac", "start")["state"], "missing")
            start.assert_not_called()
        mid = self.scan()["models"][0]["id"]
        with patch.object(ol, "_connect", side_effect=ConnectionError), patch("model_api.run") as cloud:
            cid = self.api("messages", request(mid))["chat_id"]
            self.assertIn("Ollama", self.h.wait(cid, "error")["error"])
            cloud.assert_not_called()

    def test_disconnected_host_is_withheld_and_recovers_with_the_same_id(self):
        with patch.object(providers, "WINDOWS", False), patch.object(pc, "ollama_command", return_value=["pc"]):
            local, = self.scan()["models"]
            with patch.object(ol, "_request", return_value={"models": [TAG]}):
                remote, = self.scan("pc")["models"]
            with patch.object(ol, "_connect", side_effect=ConnectionError), \
                    patch.object(pc, "_query", side_effect=pc.PCError("offline")):
                offline = self.scan("pc")
            self.assertEqual(offline, dict(state="offline", target="pc", models=[], custom=[local]))
            self.assertEqual(self.api("models")["custom"], [local])
            self.api("messages", request(remote["id"]), status=409)
            with patch.object(ol, "_request", return_value={"models": [TAG]}):
                self.assertEqual(self.scan("pc")["models"], [remote])
            self.assertEqual(len(self.api()["custom"]), 2)

    def test_cancellation_releases_blocked_http_read(self):
        mid = self.scan()["models"][0]["id"]
        self.service.pause = threading.Event()
        self.addCleanup(self.service.pause.set)
        cancel = threading.Event()
        errors = []

        def send():
            try:
                self.local.run(mid, "Hold", [], None, cancel, {})
            except Exception as exc:
                errors.append(type(exc))

        thread = threading.Thread(target=send)
        thread.start()
        self.assertTrue(self.service.waiting.wait(2))
        cancel.set()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [InterruptedError])

    def test_cancelled_before_send_redirect_and_invalid_output(self):
        mid = self.scan()["models"][0]["id"]
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            self.local.run(mid, "Hold", [], None, cancel, {})
        self.assertEqual(len(self.service.calls), 1)
        self.service.code = 307
        self.assertEqual(self.scan()["state"], "failed")
        self.assertEqual(len(self.service.calls), 2)
        self.service.code = 200
        self.scan()
        for bad in (dict(error="secret"), dict(done=False), dict(done_reason="length"),
                    dict(message=dict(role="assistant", thinking="secret"))):
            self.service.responses["/api/chat"] = REPLY | bad
            with self.assertRaises(ol.OllamaError) as err:
                self.local.run(mid, "Hello", [], None, threading.Event(), {})
            self.assertNotIn("secret", str(err.exception))

    def test_loopback_only_launch_and_no_inherited_tokens(self):
        with patch.object(ol, "_binary", return_value=Path("/Applications/Ollama/ollama")), \
                patch.object(ol.subprocess, "Popen") as start, patch.dict(ol.os.environ, {"TOKEN": "secret"}):
            ol._launch("mac")
            kwargs = start.call_args.kwargs
            self.assertEqual(kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")
            self.assertEqual(kwargs["env"]["OLLAMA_NO_CLOUD"], "1")
            self.assertNotIn("TOKEN", kwargs["env"])
            self.assertEqual(start.call_args.args[0][-1], "serve")
            self.assertNotIn("shell", kwargs)
