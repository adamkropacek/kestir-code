"""Desktop account routing with temporary storage, synthetic keys and no paid calls."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import account_keys
import accounts
import core
import provider_setup
import providers


class FakeAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        token = self.headers.get("Authorization")
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, token, data))
        if token == "Bearer fixture-one":
            self.send_response(429)
            self.send_header("Retry-After", "90")
            value = {"error": {"rate_limit_type": "seven_day"}}
        else:
            self.send_response(200)
            value = {"choices": [{"message": {"content": "API reply"}}]}
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())


class RoutingTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=root))
        self.enterContext(patch.object(providers, "WORKSPACE", root / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.login = self.enterContext(patch.object(provider_setup, "perform"))
        self.check = self.enterContext(patch.object(provider_setup, "_state", return_value="ready"))
        self.keys = {}

        def credential(row, action, key=""):
            target = account_keys._target(row)
            if action == "save":
                self.keys[target] = key
            elif action == "read":
                return self.keys[target]
            else:
                self.keys.pop(target, None)

        self.enterContext(patch.object(account_keys, "credential", side_effect=credential))
        self.clock = self.enterContext(patch.object(accounts, "now", return_value=1900000000000))
        self.root = root / "state"
        self.meter = {}
        self.server = self.enterContext(core.make_server(state_dir=self.root, port=0, capability="desktop",
                                                         usage_provider=lambda: self.meter))
        self.chat = self.server.chat
        self.manager = self.chat.accounts
        self.serve(self.server)

    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def api(self, path="accounts", body=None, status=200, cookie="desktop"):
        host = "127.0.0.1:" + str(self.server.server_port)
        client = http.client.HTTPConnection(host, timeout=5)
        try:
            client.request("GET" if body is None else "POST", "/api/" + path,
                           None if body is None else json.dumps(body),
                           {"Origin": "http://" + host, "Cookie": "kestir=" + cookie,
                            "Content-Type": "application/json", "X-Kestir": "1"})
            response = client.getresponse()
            result = json.loads(response.read())
            self.assertEqual(status, response.status, result)
            return result
        finally:
            client.close()

    def native(self, provider="claude", name="Second"):
        added = self.api(body=dict(action="add", provider=provider, name=name))["accounts"][-1]
        self.assertFalse(added["ready"])
        aid = added["id"]
        env = self.login.call_args.kwargs["account_env"]
        self.assertEqual(env, {accounts.NATIVE[provider]: str(self.root / "Profiles" / aid)})
        self.api(body=dict(action="check", id=aid))
        self.assertEqual(self.check.call_args.kwargs["account_env"], env)
        return aid

    def window(self, used, after):
        return dict(usedPct=used, resetAtMs=accounts.now() + after)

    def choose(self, provider="claude"):
        return self.manager.selection(provider, "")

    def test_explicit_choice_is_independent_of_reset_time_and_limits(self):
        second, third = self.native(), self.native(name="Third")
        self.manager.report("claude", dict(session=self.window(15, 5000), weekly=self.window(95, 8000)))
        self.manager.report(second, dict(session=self.window(70, 6000), weekly=self.window(80, 2000)))
        self.assertEqual(self.choose(), "claude")
        self.api(body=dict(action="select", id=second))
        self.manager.report(second, dict(weekly=self.window(100, 2000)))
        self.manager.report("claude", dict(session=self.window(100, 1000), weekly=self.window(100, 8000)))
        for delta in (0, 1000, 1000, 6000):
            self.clock.return_value += delta
            self.assertEqual(self.choose(), second)
            self.assertEqual([row["id"] for row in self.api()["accounts"]
                              if row["provider"] == "claude" and row["selected"]], [second])
        self.assertNotEqual(second, third)

    def test_unknown_reset_expires_and_stale_sample_cannot_reopen(self):
        b = self.native("codex")
        self.meter["codex"] = dict(observedAtMs=accounts.now()-1, session=self.window(20, 20000))
        self.manager.report("codex", dict(session=self.window(100, 20000)))
        self.manager.report(b, dict(other=dict(usedPct=100, resetAtMs=None)))
        rows = {r["id"]:r for r in self.api()["accounts"]}
        self.assertEqual(rows["codex"]["session"]["usedPct"], 100)
        self.assertEqual(rows[b]["other"]["usedPct"], 100)
        self.clock.return_value += 20000
        self.assertNotIn("session", self.manager.rows()[0])
        self.clock.return_value += 40000
        self.assertNotIn("other", self.manager.rows()[-1])
        self.assertEqual(self.choose("codex"), "codex")

    def test_disable_and_sign_in_isolation(self):
        b = self.native()
        self.manager.report(b, dict(weekly=self.window(100, 8000)))
        self.assertEqual(self.choose(), "claude")
        self.clock.return_value += 1
        self.api(body=dict(action="login", id=b))
        self.api(body=dict(action="select", id=b), status=409)
        self.api(body=dict(action="check", id=b))
        self.api(body=dict(action="enable", id="claude", enabled=False))
        self.api(body=dict(action="select", id="claude"), status=409)
        self.assertEqual(self.choose(), "claude")
        self.api(body=dict(action="select", id=b))
        self.assertEqual(self.choose(), b)
        self.assertEqual(self.choose("codex"), "codex")
        self.api(body=dict(action="remove", id=b))
        self.assertTrue((self.root / "Profiles" / b).is_dir())
        self.api(body=dict(action="select", id=b), status=409)
        job = core.Job("r", "c", "claude", "Question", None, {"account_id": b})
        with patch.object(self.chat, "provider") as run:
            with self.assertRaises(accounts.AccountError):
                self.manager.invoke(job, job.text, [], {})
            run.assert_not_called()

    def test_signed_out_default_and_delayed_update_after_sign_in(self):
        self.check.side_effect = ["signed_out", "ready"]
        aid = self.native()
        self.assertFalse(self.api()["accounts"][1]["ready"])
        self.assertEqual(self.choose(), "claude")
        self.api(body=dict(action="select", id=aid))
        self.manager.note_status({"claude": {"state": "ready"}})
        self.manager.login_started("claude")
        self.manager.report("claude", dict(session=self.window(100, 5000)), generation=0)
        self.assertEqual(self.choose(), aid)
        self.assertNotIn("session", self.api()["accounts"][1])

    def test_reject_unsafe_configuration(self):
        self.api(cookie="wrong", status=403)
        self.api(body=dict(action="remove", id="codex"), status=409)
        self.api(body=dict(action="add", provider="codex", name="Test", account_env={}), status=409)
        self.login.assert_not_called()
        for url in ("http://example.invalid", "https://a:b@example.invalid", "https://example.invalid?a=b"):
            self.api(body=self.custom("One", url, "fixture-one"), status=409)
        self.assertFalse(self.keys)

    def custom(self, name, url, key):
        return dict(action="add", provider="custom", name=name, url=url, model="lab/model:small",
                    protocol="chat", key=key)


    def wait(self, cid, expected="done"):
        until = time.monotonic() + 4
        while time.monotonic() < until:
            item = self.api("chats/" + cid)
            if item["status"] == expected:
                return item["messages"][-1]
            time.sleep(.015)
        self.fail(item)

    def test_api_manual_selection_history_and_secret_boundary(self):
        self.clock.side_effect = lambda: int(time.time() * 1000)
        service = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), FakeAPI))
        service.calls = []
        self.serve(service)
        url = f"http://127.0.0.1:{service.server_port}/v1"
        self.api(body=self.custom("One", url, "fixture-one"))
        result = self.api(body=self.custom("Two", url + "/", "fixture-two"))
        self.assertEqual(len(result["custom"]), 1)
        self.assertNotIn("fixture-", json.dumps(result))
        model = self.api("models")["custom"][0]["id"]
        self.api(body=self.custom("Other endpoint", url + "/separate", "fixture-three"))
        self.assertEqual(len(self.api("models")["custom"]), 2)
        request = dict(request_id="first", text="Hello", model=model, provider="custom", machine="mac",
                       speed="standard", permission="read-only", effort="auto")
        for patch in [dict(permission="bypass"), dict(workflow="run"), dict(machine="pc"),
                      dict(request_id="phone_test"), dict(model="not-registered")]:
            self.api("messages", request | patch, 409 if "model" in patch else 400)
        self.assertFalse(service.calls)
        cid = self.api("messages", request)["chat_id"]
        self.assertEqual(self.wait(cid, "error")["error"], providers.ProviderError.messages["limit"])
        self.assertEqual([call[1] for call in service.calls], ["Bearer fixture-one"])
        rows = self.api()["accounts"]
        self.assertTrue(rows[2]["selected"])
        self.assertEqual(rows[2]["weekly"]["usedPct"], 100)
        self.api(body=dict(action="select", id=rows[3]["id"]))
        self.api("messages", request | dict(request_id="next", chat_id=cid, text="Again"))
        self.assertEqual(self.wait(cid)["reply"], "API reply")
        self.assertEqual(service.calls[-1][2]["messages"], [{"role": "user", "content": "Again"}])
        self.api("messages", request | dict(request_id="third", chat_id=cid, text="Third"))
        self.assertEqual(self.wait(cid)["reply"], "API reply")
        self.assertEqual([x[1] for x in service.calls], ["Bearer fixture-one", "Bearer fixture-two", "Bearer fixture-two"])
        self.assertEqual(service.calls[-1][2], {"model": "lab/model:small", "messages": [
            {"role": "user", "content": "Again"},
            {"role": "assistant", "content": "API reply"}, {"role": "user", "content": "Third"}]})
        rows = self.api()["accounts"]
        self.assertEqual(rows[2]["weekly"]["usedPct"], 100)
        self.assertTrue(rows[3]["selected"])
        with self.chat.lock:
            self.assertNotIn("fixture-", "\n".join(self.chat.db.iterdump()))
        self.api(body=dict(action="remove", id=rows[3]["id"]))
        self.api(body=dict(action="enable", id=rows[2]["id"], enabled=False))
        self.assertEqual(len(self.keys), 2)
        self.api("messages", request | dict(request_id="last"), 409)
        self.assertEqual(len(service.calls), 3)

    def test_native_quota_refusal_is_final_even_with_another_ready_profile(self):
        b = self.native("codex")
        self.api(body=dict(action="select", id=b))
        self.manager.report(b, dict(weekly=self.window(100, 8000)))
        job = core.Job("r", "c", "codex", "Question", None, {"account_id": self.choose("codex")})
        job.record = {"attempts": 1, "checks": {}}
        with patch.object(self.chat, "provider", side_effect=providers.ProviderError("limit", safe_retry=True)) as run:
            with self.assertRaises(providers.ProviderError) as caught:
                self.manager.invoke(job, job.text, [("before", "after")], {})
        self.assertEqual(caught.exception.reason, "limit")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[:3], ("codex", "Question", [("before", "after")]))
        self.assertEqual(run.call_args.kwargs["options"]["account_env"], {"CODEX_HOME": str(self.root / "Profiles" / b)})
        self.assertNotIn("account_switches", job.record)

    def test_never_replay_unknown_auth_or_work_in_progress(self):
        self.native()
        for code, safe, additions in [("auth", False, []), ("failed", False, []),
                                      ("limit", False, []), ("limit", True, ["follow-up"])]:
            job = core.Job("r", "c", "claude", "Question", None, {}, additions=additions)
            job.record = {"attempts": 1, "checks": {}}
            with patch.object(self.chat, "provider", side_effect=providers.ProviderError(code, safe_retry=safe)) as run:
                with self.assertRaises(providers.ProviderError):
                    self.manager.invoke(job, job.text, [], {})
                self.assertEqual(run.call_count, 1)
            self.clock.return_value += accounts.UNKNOWN_RETRY_MS
