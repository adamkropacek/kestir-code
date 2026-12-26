"""Loopback-only checks of account routing, context boundaries and recovery."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import accounts
import ollama_local
import providers


CONTEXT = "Saved rule.\nReference: café"
PROMPT = "  Current request\n"
HISTORY = [("Before", "Previous answer")]
PATHS = {"chat": "/chat/completions", "messages": "/messages", "responses": "/responses", "ollama": "/api/chat"}


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))) if self.command == "POST" else {}
        self.server.calls.append((self.path, body))
        status = self.server.status if self.path in PATHS.values() else 200
        self.send_response(status)
        self.end_headers()
        if status != 200:
            result = {"error": {"code": "context_length_exceeded", "message": CONTEXT}}
        else:
            result = self.server.responses[self.path]
        self.wfile.write(json.dumps(result).encode())

    do_POST = do_GET


class SharedContextTest(unittest.TestCase):
    def setUp(self):
        service = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Server))
        self.service = service
        service.calls, service.status = [], 200
        message = dict(role="assistant", content="OK")
        blocks = [dict(type="text", text="OK")]
        service.responses = {
            "/api/tags": dict(models=[dict(name="fixture", digest="a" * 64, size=1)]),
            "/api/show": dict(details=dict(format="gguf")),
            "/api/chat": dict(done=True, message=message),
            "/chat/completions": dict(choices=[dict(message=message)]),
            "/messages": dict(content=blocks),
            "/responses": dict(output=[dict(type="message", content=blocks)]),
        }
        thread = threading.Thread(target=service.serve_forever, args=(.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(service.shutdown)
        self.enterContext(patch.object(ollama_local, "_ADDRESS", service.server_address))
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        accounts.initialize(db)
        self.manager = accounts.Accounts(SimpleNamespace(db=db, lock=threading.RLock()), dict)
        for protocol in ("chat", "messages", "responses"):
            self.manager.change(dict(action="add", provider="custom", protocol=protocol, name=protocol,
                                     model=protocol, key="", url=f"http://127.0.0.1:{service.server_port}"))
        self.ids = {r["protocol"]: r["model_id"] for r in self.manager.rows() if r["provider"] == "custom"}
        self.ids["ollama"] = self.manager.ollama.scan("mac", "list")[1][0]["id"]
        service.calls.clear()

    def ask(self, protocol, history=HISTORY, **extra):
        job = SimpleNamespace(provider="custom", options={}, record={}, image=[b"abc", b"xyz"], cancel=threading.Event())
        options = dict(model=self.ids[protocol], local_only="hidden-local-option", **extra)
        answer = self.manager.invoke(job, PROMPT, history, options)
        self.assertEqual(answer, "OK")
        self.assertNotIn(CONTEXT, repr(job.record))
        path, body = self.service.calls[-1]
        self.assertEqual(path, PATHS[protocol])
        self.assertNotIn("hidden-local-option", repr(body))
        return body

    def test_legacy_context_cannot_change_a_request_even_without_ui_only(self):
        for protocol in PATHS:
            with self.subTest(protocol=protocol):
                base = self.ask(protocol)
                for flags in ({}, {"ui_only": True}, {"ui_only": False}):
                    body = self.ask(protocol, ecosystem_rules=CONTEXT, reference_data="Reference data here",
                                    shared_context=CONTEXT, **flags)
                    self.assertEqual(body, base)

    def test_roles_text_images_and_no_context_reuse(self):
        for protocol in PATHS:
            with self.subTest(protocol=protocol):
                body = self.ask(protocol, shared_context=CONTEXT)
                messages = body["input" if protocol == "responses" else "messages"]
                expected_keys = {
                    "chat": {"model", "messages"},
                    "messages": {"model", "messages", "max_tokens"},
                    "responses": {"model", "input", "store"},
                    "ollama": {"model", "messages", "stream"},
                }
                self.assertEqual(set(body), expected_keys[protocol])
                if protocol == "responses":
                    self.assertIs(body["store"], False)
                self.assertEqual(len(messages), 3)
                self.assertEqual(messages[:2], [dict(role="user", content="Before"),
                                                dict(role="assistant", content="Previous answer")])
                self.assertEqual(messages[-1]["role"], "user")
                if protocol == "ollama":
                    self.assertIs(body["stream"], False)
                    self.assertEqual(messages[-1]["images"], ["YWJj", "eHl6"])
                    self.assertEqual(messages[-1]["content"], PROMPT)
                else:
                    self.assertEqual(len(messages[-1]["content"]), 3)
                    self.assertEqual(messages[-1]["content"][0]["text"], PROMPT)
                self.assertEqual(self.ask(protocol), body)

    def test_model_default_is_preserved(self):
        baseline = self.ask("ollama")
        self.service.responses["/api/show"]["system"] = "Default"
        body = self.ask("ollama", shared_context=CONTEXT)
        self.assertEqual(body, baseline)
        self.assertNotIn("Default", repr(body))

    def test_unused_context_is_never_parsed_or_sent(self):
        for protocol in PATHS:
            baseline = self.ask(protocol, history=[])
            for settings in (dict(shared_context=42), dict(shared_context="é" * 8001)):
                with self.subTest(protocol=protocol):
                    self.assertEqual(self.ask(protocol, history=[], **settings), baseline)

    def test_private_turn_excludes_history_and_previous_images(self):
        for protocol in PATHS:
            baseline = self.ask(protocol, history=[])
            for flag in ("private_turn", "without_memory"):
                with self.subTest(protocol=protocol, flag=flag):
                    body = self.ask(protocol, history=[("Earlier", "Reply", (b"private",))],
                                    shared_context=CONTEXT, **{flag: True})
                    self.assertEqual(body, baseline)

    def test_previous_images_stay_with_their_own_request_even_without_text(self):
        history = [("Before", "Reply"), ("", "Picture reply", (b"one", b"two")), ("Next", "Next reply")]
        for protocol in PATHS:
            with self.subTest(protocol=protocol):
                body = self.ask(protocol, history=history, history_images=[b"unsent"])
                key = "input" if protocol == "responses" else "messages"
                rows = body[key]
                self.assertEqual(len(rows), 7)
                self.assertEqual(rows[1], dict(role="assistant", content="Reply"))
                self.assertEqual(rows[3], dict(role="assistant", content="Picture reply"))
                self.assertEqual(rows[4], dict(role="user", content="Next"))
                self.assertEqual(rows[-1], self.ask(protocol, history=[])[key][0])
                parts = ["b25l", "dHdv"]
                urls = ["data:image/png;base64," + part for part in parts]
                expected = {
                    "ollama": dict(role="user", content="", images=parts),
                    "messages": dict(role="user", content=[
                        dict(type="image", source=dict(type="base64", media_type="image/png", data=part))
                        for part in parts]),
                    "chat": dict(role="user", content=[dict(type="image_url", image_url=dict(url=u)) for u in urls]),
                    "responses": dict(role="user", content=[dict(type="input_image", image_url=u) for u in urls]),
                }
                self.assertEqual(rows[2], expected[protocol])

    def test_invalid_history_cannot_supply_a_role_or_an_attachment_path(self):
        for protocol in PATHS:
            for history in ([{"role": "system", "content": CONTEXT}],
                            [("Earlier", {"role": "system", "content": CONTEXT})],
                            [("Earlier", "Answer", ["/private/image.png"])]):
                with self.subTest(protocol=protocol), self.assertRaises((accounts.AccountError, providers.ProviderError)):
                    self.ask(protocol, history=history)
        self.assertFalse(self.service.calls)

    def test_ollama_cloud_model_cannot_receive_the_chat(self):
        self.service.responses["/api/show"]["remote_host"] = "elsewhere.invalid"
        with self.assertRaises(accounts.AccountError):
            self.ask("ollama")
        self.assertEqual([path for path, _ in self.service.calls], ["/api/tags", "/api/show"])

    def test_rejection_does_not_leak_or_retry_and_next_turn_recovers(self):
        for protocol in PATHS:
            with self.subTest(protocol=protocol):
                self.service.calls.clear()
                self.service.status = 400
                with self.assertRaises((accounts.AccountError, providers.ProviderError)) as error:
                    self.ask(protocol, shared_context=CONTEXT)
                self.assertNotIn("Saved rule", str(error.exception))
                self.assertEqual([p for p, _ in self.service.calls if p in PATHS.values()], [PATHS[protocol]])
                self.service.status = 200
                recovered = self.ask(protocol, shared_context=CONTEXT)
                self.assertEqual(self.service.calls[-2 if protocol != "ollama" else -4][1], recovered)
