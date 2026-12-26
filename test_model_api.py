"""Network tests use a private loopback server and synthetic credentials only."""
import base64
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import events
import model_api
from providers import ProviderError


def answer(text="A reply"):
    return {"choices": [{"message": {"content": text, "reasoning_content": "private"}}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        test = self.server.current
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        test.requests.append((self.path, self.headers, request))
        test.started.set()
        if test.block:
            if test.block == "body":
                self.send_response(200)
                self.send_header("Content-Length", "200")
                self.end_headers()
            if not self.rfile.read(1):
                test.disconnected.set()
            return
        self.send_response(test.status)
        for key, value in test.fields.items():
            self.send_header(key, value)
        data = test.data if isinstance(test.data, bytes) else json.dumps(test.data).encode()
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, args=(.05,), daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.current = self
        self.started, self.disconnected, self.cancel = (threading.Event() for _ in range(3))
        self.block = False
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/"
        self.status, self.fields, self.data = 200, {}, answer()
        self.requests, self.reports = [], []

    def ask(self, protocol="chat", image=None, key="dummy", **settings):
        account = dict(url=self.url, protocol=protocol, model="vendor/model:1.0", key=key)
        return model_api.run(account, "Hello", [("First", "Second")], image, self.cancel,
                             settings, self.reports.append)

    def rejected(self, reason, **settings):
        with self.assertRaises(ProviderError) as error:
            self.ask(**settings)
        self.assertEqual(error.exception.reason, reason)
        self.assertNotIn("dummy", str(error.exception))
        self.assertEqual(reason == "limit", getattr(error.exception, "safe_retry", False))

    def test_validate(self):
        normalize = model_api.validate_endpoint
        self.assertEqual(normalize("HTTPS://ExAmple.org:443/custom/v1///"), "https://example.org:443/custom/v1")
        for host in ("localhost:8080", "127.0.0.1", "127.10.0.1", "[::1]:8000"):
            self.assertEqual(normalize("http://" + host + "/"), "http://" + host)
        for url in (None, "", "ftp://example.org", "https:///v1", "http://example.org", "http://127.1",
                    "http://localhost.example.org", "http://192.168.10.1", "http://[::1]example.org",
                    "http://[::1%25lo]", "http://[::]", "https://user:dummy@host", "https://@host",
                    "https://host:99999", "https://host:0", "https://h:foo", "https://x/\r\n",
                    "https://host?q=dummy", "https://host#dummy", "https://host?", "https://x\\@y"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize(url)

    def test_chat_history_images_privacy_and_usage(self):
        self.data["usage"] = {"prompt_tokens": 15, "completion_tokens": 6}
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            self.assertEqual("A reply", self.ask(image=(b"png1", b"png2"), work_instructions="local",
                                                 chat_id="test", request_id="usage-api", workspace="private"))
        path, headers, body = self.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer dummy")
        self.assertEqual(set(body), {"model", "messages"})
        self.assertEqual(body["model"], "vendor/model:1.0")
        self.assertEqual(body["messages"][:2], [{"role": "user", "content": "First"},
                                               {"role": "assistant", "content": "Second"}])
        blocks = body["messages"][-1]["content"]
        self.assertEqual(blocks[0], {"type": "text", "text": "Hello"})
        self.assertEqual([base64.b64decode(b["image_url"]["url"].split(",")[1]) for b in blocks[1:]],
                         [b"png1", b"png2"])
        self.assertEqual(events.turn_usage("test", "usage-api")[1:], (15, 6))
        self.assertFalse(self.reports)

    def test_messages(self):
        self.data = {"content": [{"type": "thinking", "thinking": "private"}, {"type": "text", "text": "OK"}]}
        self.assertEqual("OK", self.ask("messages", b"foo"))
        path, headers, body = self.requests[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["x-api-key"], "dummy")
        self.assertTrue(headers["anthropic-version"])
        self.assertNotIn("Authorization", headers)
        self.assertGreater(body["max_tokens"], 0)
        self.assertEqual(body["messages"][-1]["content"][1]["source"],
                         {"type": "base64", "media_type": "image/png", "data": "Zm9v"})

    def test_responses_skips_reasoning_and_tools(self):
        self.data = {"status": "completed", "output": [
            {"type": "reasoning", "text": "private"}, {"type": "function_call", "name": "ignored"},
            {"type": "message", "content": [{"type": "output_text", "text": "OK"}]}]}
        self.assertEqual("OK", self.ask("responses", b"foo", key=""))
        path, headers, body = self.requests[0]
        self.assertEqual(path, "/v1/responses")
        self.assertNotIn("Authorization", headers)
        self.assertIs(body["store"], False)
        self.assertEqual(body["input"][-1]["content"][1],
                         {"type": "input_image", "image_url": "data:image/png;base64,Zm9v"})

    def test_no_redirect_or_header_injection(self):
        self.fields, self.status = {"Location": self.url + "private"}, 307
        self.rejected("failed")
        self.rejected("auth", key="dummy\r\nX-Injected: yes")
        self.assertEqual(len(self.requests), 1)
        self.url = "https://example.invalid"
        self.rejected("auth", key="")

    def test_errors_are_sanitized_and_only_quota_is_retryable(self):
        for status, code, reason in ((400, "context_length_exceeded", "context"), (401, "bad", "auth"),
                                     (403, "permission_denied_error", "auth"), (503, "rate_limit", "unavailable"),
                                     (429, "engine_overloaded_error", "unavailable"),
                                     (429, "rate_limit_reached_error", "limit"),
                                     (402, "exceeded_current_quota_error", "limit"),
                                     (400, "insufficient_quota", "limit"), (400, "unknown", "failed")):
            with self.subTest(status=status, code=code):
                self.status, self.data = status, {"error": {"type": code, "message": "dummy rate_limit"}}
                self.rejected(reason)
        self.assertEqual(len(self.reports), 3)
        self.assertEqual(self.reports[0], {"other": {"usedPct": 100, "resetAtMs": None}})
        self.status, self.data = 200, answer("429 rate_limit")
        self.assertEqual("429 rate_limit", self.ask())
        self.assertEqual(len(self.reports), 3)

    def test_recovery_after_invalid_truncated_and_oversized_replies(self):
        for data in (b"<html>dummy", b"[]", b'{"choices":99}', b'{"choices":[{"message":5}]}'):
            self.data = data
            self.rejected("output")
        self.data = answer("a" * 100)
        with patch.object(model_api, "_MAX_RESPONSE", 100):
            self.rejected("output")
        self.data = answer("partial")
        self.data["choices"][0]["finish_reason"] = "length"
        self.rejected("failed")
        self.data = answer("")
        self.rejected("empty")
        self.data = answer()
        self.assertEqual("A reply", self.ask())

    def test_cancel_before_and_during_read_closes_connection(self):
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.ask()
        self.assertFalse(self.requests)
        self.cancel.clear()
        self.block = True
        def stop():
            self.started.wait(2)
            self.cancel.set()
        threading.Thread(target=stop, daemon=True).start()
        before = time.monotonic()
        with self.assertRaises(InterruptedError):
            self.ask()
        self.assertLess(time.monotonic() - before, 2)
        self.assertTrue(self.disconnected.wait(1))
        self.cancel.clear()
        self.block = False
        self.assertEqual("A reply", self.ask())

    def test_stop_after_headers(self):
        self.block = "body"
        def stop():
            self.started.wait(2)
            time.sleep(.10)
            self.cancel.set()
        threading.Thread(target=stop, daemon=True).start()
        with self.assertRaises(InterruptedError):
            self.ask()
        self.assertTrue(self.disconnected.wait(1))

    @patch("model_api.time.time", return_value=1800000000)
    def test_coded_windows_and_budget_exhaustion(self, clock):
        self.fields = {"X-Codex-Primary-Used-Percent": "20.5", "X-Codex-Primary-Window-Minutes": "300",
                       "X-Codex-Primary-Reset-After-Seconds": "120",
                       "X-Codex-Secondary-Window-Minutes": "10080", "X-Codex-Secondary-Used-Percent": "100",
                       "X-Codex-Secondary-Reset-At": "1800036000"}
        self.status, self.data = 429, b""
        self.rejected("limit")
        self.assertEqual(self.reports.pop(), {"session": {"usedPct": 20.5, "resetAtMs": 1800000120000},
                                              "weekly": {"usedPct": 100, "resetAtMs": 1800036000000}})

    def test_explicit_weekly_reset_and_mixed_failure(self):
        self.status = 429
        self.data = {"error": {"type": "usage_limit_reached", "rate_limit_type": "seven_day",
                               "resets_at": 1800500000}}
        self.rejected("limit")
        self.assertEqual(self.reports.pop(), {"weekly": {"usedPct": 100, "resetAtMs": 1800500000000}})
        self.data.update(answer("partial"))
        with self.assertRaises(ProviderError) as error:
            self.ask()
        self.assertFalse(getattr(error.exception, "safe_retry", False))

    def test_surrogate_escape_and_invalid_quota_metadata(self):
        self.fields = {"retry-after": "bad", "x-ratelimit-limit-tokens": "NaN",
                       "x-ratelimit-remaining-tokens": "Infinity", "x-ratelimit-reset": "invalid"}
        self.data = answer("\ud800")
        self.rejected("output")
        self.assertFalse(self.reports)

    @patch("model_api.time.time", return_value=1800000000)
    def test_windows_and_resets(self, clock):
        self.fields = {"X-RateLimit-Limit-Requests": "100", "x-ratelimit-remaining-requests": "90",
                       "x-ratelimit-limit-tokens": "500", "x-ratelimit-remaining-tokens": "50",
                       "x-ratelimit-reset-tokens": "1m5.5s", "anthropic-ratelimit-unified-5h-utilization": "0.25",
                       "anthropic-ratelimit-unified-5h-reset": "1800003200",
                       "anthropic-ratelimit-unified-7d-utilization": "0.75",
                       "anthropic-ratelimit-unified-7d-reset": "1800500000"}
        self.ask()
        self.assertEqual(self.reports.pop(), {"session": {"usedPct": 25, "resetAtMs": 1800003200000},
                                              "weekly": {"usedPct": 75, "resetAtMs": 1800500000000},
                                              "other": {"usedPct": 90, "resetAtMs": 1800000065500}})
        self.fields = {"anthropic-ratelimit-requests-limit": "100", "anthropic-ratelimit-requests-remaining": "50",
                       "anthropic-ratelimit-requests-reset": "2027-01-15T08:01:00Z"}
        self.ask()
        self.assertEqual(self.reports.pop(), {"other": {"usedPct": 50, "resetAtMs": 1800000060000}})
        self.status, self.data = 429, b"dummy"
        for value in ("60", "Fri, 15 Jan 2027 08:01:00 GMT"):
            self.fields = {"Retry-After": value}
            self.rejected("limit")
            self.assertEqual(self.reports.pop(), {"other": {"usedPct": 100, "resetAtMs": 1800000060000}})
        self.fields = {"x-ratelimit-reset": "1800000100", "retry-after": "NaN"}
        self.rejected("limit")
        self.assertEqual(self.reports.pop()["other"]["resetAtMs"], 1800000100000)


if __name__ == "__main__":
    unittest.main()
