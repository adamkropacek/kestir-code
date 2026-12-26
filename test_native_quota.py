"""Quota notifications and replay boundaries using synthetic local CLI transports."""
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import events
import live_run
import providers


def encode(*records):
    return b"".join((json.dumps(row) + "\n").encode() for row in records)


def limit_event(**info):
    return {"type": "rate_limit_event", "rate_limit_info": info}


CODEX_REFUSAL = {"codexErrorInfo": "usageLimitExceeded", "message": "private"}
RESULT = {"type": "result", "subtype": "success", "is_error": True, "result": "private"}


class NativeQuota(unittest.TestCase):
    def setUp(self):
        self.sent, self.limits, self.legacy = [], [], []
        self.inbox = Mock()
        self.inbox.take.return_value = None
        self.options = dict(request_id="r", chat_id="c", live_input=self.inbox, permission="bypass",
                            effort="medium", workspace="/project", account_limits=self.limits.append,
                            on_limits=self.legacy.append)
        self.enterContext(patch.object(events, "progress"))
        self.enterContext(patch.object(providers, "progress"))

    def codex(self):
        session = live_run.Codex(self.sent.append, ("Hello", None), self.options)
        for key, result in enumerate(({}, {"thread": {"id": "a"}}, {"turn": {"id": "b"}}), 1):
            session.event(dict(id=key, result=result))
        return session

    def claude(self):
        _, payload = providers.provider_request("claude", "Hello", [], None, self.options)
        session = live_run.Claude(self.sent.append, payload, self.options)
        session.event(dict(type="system", subtype="init"))
        return session

    @staticmethod
    def notify(session, method, **params):
        return session.event({"method": method, "params": {"threadId": "a", "turnId": "b", **params}})

    def rejected(self, function, reason="limit", safe=False):
        with self.assertRaises(providers.ProviderError) as raised:
            function()
        self.assertEqual((raised.exception.reason, raised.exception.safe_retry), (reason, safe))
        self.assertNotIn("private", str(raised.exception))

    def fail_codex(self, session, error=CODEX_REFUSAL, items=(), safe=False, reason="limit"):
        turn = {"id": "b", "status": "failed", "error": error, "items": list(items)}
        self.rejected(lambda: self.notify(session, "turn/completed", turn=turn), reason, safe)

    def stream(self, *records):
        process = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(encode(*records)))
        process.wait.return_value = 0
        return providers._stream(process, b"request", self.options, threading.Event(), idle_timeout=2)

    def test_account_env_is_local_to_each_child_and_provider(self):
        paths = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}
        with tempfile.TemporaryDirectory() as folder, patch.object(providers, "WORKSPACE", Path(folder)), \
                patch.object(providers, "_command", side_effect=lambda n: [n]), \
                patch.object(providers, "cli_environment", return_value={"PATH": "fixed"}):
            spawn = self.enterContext(patch.object(providers.win_provider, "spawn") if providers.WINDOWS
                                      else patch.object(providers.subprocess, "Popen"))
            proc = spawn.return_value.__enter__.return_value
            proc.wait.return_value = proc.poll.return_value = 0
            before = dict(os.environ)
            for name in paths:
                for scoped in (True, False):
                    env = {"PATH": "wrong", "CODEX_HOME": folder, "CLAUDE_CONFIG_DIR": folder} if scoped else {}
                    answer = (dict(type="item.completed", item=dict(type="agent_message", text="ok"))
                              if name == "codex" else dict(type="result", subtype="success", result="ok"))
                    proc.stdin, proc.stdout = io.BytesIO(), io.BytesIO(encode(answer))
                    opts = {"account_env": env, "account_limits": self.limits.append}
                    reply = providers.native_provider(name, "Hello", [], None, threading.Event(), options=opts)
                    self.assertEqual(reply, "ok")
                    actual = spawn.call_args.args[2] if providers.WINDOWS else spawn.call_args.kwargs["env"]
                    self.assertEqual(actual, {"PATH": "fixed", **({paths[name]: folder} if scoped else {})})
            self.assertEqual(dict(os.environ), before)
            for invalid in ({"PATH": "wrong"}, {"CODEX_HOME": "relative"}, {"CODEX_HOME": 3}):
                self.rejected(lambda: providers.native_provider("codex", "Hello", [], None, threading.Event(),
                                                               options={"account_env": invalid}), "launch")
            self.assertEqual(spawn.call_count, 4)

    def test_codex_global_update_before_thread_and_failed_turn(self):
        session = live_run.Codex(self.sent.append, ("Hello", None), self.options)
        snapshot = dict(limitId="codex", primary=dict(usedPercent=72, resetsAt=1800000000, windowDurationMins=300),
                        secondary=dict(usedPercent=100, windowDurationMins=10080), planType="private")
        session.event(dict(method="account/rateLimits/updated", params=dict(rateLimits=snapshot)))
        self.assertEqual(self.limits, [{"session": {"usedPct": 72, "resetAtMs": 1800000000000},
                                        "weekly": {"usedPct": 100, "resetAtMs": None}}])
        self.fail_codex(self.codex(), safe=True)
        self.fail_codex(self.codex(), error={"message": "usageLimitExceeded"}, reason="failed")

    def test_codex_app_server_errors_must_match_and_be_terminal(self):
        session = self.codex()
        self.notify(session, "error", error=CODEX_REFUSAL, willRetry=False)
        self.fail_codex(session, error=None, safe=True)
        for params in ({"willRetry": True}, {"threadId": "foreign"}, {"turnId": "old"}):
            session = self.codex()
            self.notify(session, "error", **{"error": CODEX_REFUSAL, "willRetry": False, **params})
            self.fail_codex(session, error=None, reason="failed")
        session = live_run.Codex(self.sent.append, ("Hello", None), self.options)
        session.event(dict(id=1, result={}))
        session.event(dict(id=2, result={"thread": {"id": "a"}}))
        error = dict(code=-32000, data={"codexErrorInfo": "rateLimitExceeded"})
        self.rejected(lambda: session.event(dict(id=3, error=error)), safe=True)

    def test_codex_activity_and_steering_are_never_replayed(self):
        for method, params in (
                ("item/started", {"item": {"type": "commandExecution", "id": "cmd"}}),
                ("item/agentMessage/delta", {"itemId": "m", "delta": "answer"}),
                ("hook/completed", {"run": {"status": "completed"}}),
                ("turn/plan/updated", {"plan": []})):
            with self.subTest(method=method):
                session = self.codex()
                self.notify(session, method, **params)
                self.fail_codex(session)
        self.fail_codex(self.codex(), items=[{"type": "fileChange"}])
        session = self.codex()
        self.inbox.take.return_value = SimpleNamespace(text="Correction", image=None, rid="next")
        session.offer()
        session.event(dict(id=self.sent[-1]["id"], result={"turnId": "b"}))
        self.fail_codex(session)

    def test_claude_updates_and_filters_windows_without_changing_legacy_event(self):
        session = self.claude()
        update = limit_event(status="allowed_warning", unifiedWindows={
            "five_hour": {"utilization": .29, "resetsAt": 1800000000},
            "seven_day": {"utilization": .74, "resetsAt": 1800123456789},
            "extra": {"label": "private"}})
        session.event(update)
        self.assertEqual(self.legacy, [update["rate_limit_info"]])
        self.assertEqual(self.limits, [{"session": {"usedPct": 29, "resetAtMs": 1800000000000},
                                        "weekly": {"usedPct": 74, "resetAtMs": 1800123456789}}])
        self.rejected(lambda: session.event(RESULT), "failed")
        self.assertEqual(self.stream(limit_event(status="allowed", rateLimitType="five_hour", utilization=False,
                                                 resetsAt=float("inf")), dict(type="result", subtype="success",
                                                 result="rate_limit")).strip(), json.dumps(
                                                     dict(type="result", subtype="success", result="rate_limit")))
        self.assertEqual(len(self.legacy), 2)
        self.assertEqual(len(self.limits), 1)

    def test_claude_rejection_auth_and_success(self):
        session = self.claude()
        event = limit_event(status="rejected", rateLimitType="seven_day", resetsAt=1800000000)
        session.event(event)
        self.rejected(lambda: session.event(RESULT), safe=True)
        self.assertEqual(self.limits, [{"weekly": {"usedPct": 100, "resetAtMs": 1800000000000}}])
        self.rejected(lambda: self.claude().event(RESULT | {"api_error_status": 429}), safe=True)
        self.rejected(lambda: self.claude().event(RESULT | {"api_error_status": 401}), "auth")
        self.rejected(lambda: self.stream(event, RESULT | {"api_error_status": 529}), "unavailable")
        self.rejected(lambda: self.stream(event, RESULT | {"subtype": "error_max_turns"}), "failed")
        self.rejected(lambda: self.stream({"type": "assistant", "error": "authentication_failed"}, RESULT), "auth")
        self.rejected(lambda: self.stream({"type": "assistant", "error": "rate_limit"}, RESULT), safe=True)
        self.rejected(lambda: self.stream(RESULT | {"result": "rate_limit"}), "failed")
        self.assertEqual(self.claude().event(dict(type="result", subtype="success", result="rate_limit")), "rate_limit")

    def test_claude_partial_tool_subagent_or_steering_prevents_replay(self):
        for record in (dict(type="assistant", message=dict(content=[dict(type="tool_use", id="tool")])),
                       dict(type="stream_event", event={"delta": {"type": "text_delta", "text": "Hi"}}),
                       dict(type="assistant", parent_tool_use_id="sub", message={}),
                       dict(type="system", subtype="task_started")):
            session = self.claude()
            session.event(record)
            self.rejected(lambda: session.event(RESULT | {"error": "rate_limit"}))
        session = self.claude()
        self.inbox.take.return_value = SimpleNamespace(text="Correction", image=None)
        session.offer()
        self.rejected(lambda: session.event(RESULT | {"error": "rate_limit"}))
        self.rejected(lambda: self.stream(RESULT | {"api_error_status": 429, "usage": {"output_tokens": 1}}))

    def test_initial_replay_is_not_steering_but_real_assistant_text_blocks_retry(self):
        session = self.claude()
        session.event(dict(self.sent[-1], isReplay=True))
        session.event(dict(type="assistant", error="rate_limit", message=dict(model="<synthetic>",
                           content=[dict(type="text", text="private")])))
        self.rejected(lambda: session.event(RESULT), safe=True)
        for record in (dict(type="assistant", error="rate_limit", message=dict(
                           model="real", content=[dict(type="text", text="answer")])),
                       dict(type="control_request"), dict(type="unknown")):
            session = self.claude()
            session.event(record)
            self.rejected(lambda: session.event(RESULT | {"error": "rate_limit"}))

    def test_malformed_stream_or_eof_cannot_authorize_replay(self):
        _, payload = providers.provider_request("claude", "Hello", [], None, self.options)
        refusal = limit_event(status="rejected", rateLimitType="five_hour", resetsAt=1800000000)
        data = encode(refusal)
        for raw in (data, b"not-json\n" + data + encode(RESULT)):
            proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(raw))
            self.rejected(lambda: live_run.run(proc, "claude", payload, self.options, threading.Event()))
        proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(b"noise\n" + data + encode(RESULT)))
        self.rejected(lambda: providers._stream(proc, b"hello", self.options, threading.Event(), idle_timeout=2))

    def test_nonlive_limits_and_conflicting_reasons(self):
        token = dict(type="event_msg", payload=dict(type="token_count", rate_limits=dict(limit_id="codex",
                     primary=dict(used_percent=5, window_minutes=300, resets_at=1800000000))))
        self.assertEqual(self.stream(token, dict(type="item.completed", item=dict(type="agent_message",
                                     text="rate_limit"))), "rate_limit")
        self.assertEqual(self.limits, [{"session": {"usedPct": 5, "resetAtMs": 1800000000000}}])
        self.rejected(lambda: self.stream(RESULT | {"error": "rate_limit", "api_error_status": 400}), "failed")
        self.rejected(lambda: self.stream(limit_event(status="rejected"), RESULT | {"error": "invalid_request"}),
                      "failed")
        self.rejected(lambda: self.stream(limit_event(status="rejected"),
                                          limit_event(status="allowed"), RESULT), "failed")
        session = self.codex()
        self.notify(session, "thread/tokenUsage/updated", tokenUsage={"total": {"outputTokens": 1}})
        self.fail_codex(session)

    def test_nonlive_exec_and_incomplete_transport(self):
        failure = dict(type="turn.failed", error=dict(type="rate_limit_error"))
        self.rejected(lambda: self.stream(failure), safe=True)
        self.rejected(lambda: self.stream(dict(type="item.started", item={"type": "command_execution"}), failure))
        self.rejected(lambda: self.stream(dict(type="turn.failed", error={"message": "rate_limit"})), "failed")
        self.rejected(lambda: self.stream(limit_event(status="rejected", resetsAt=1800000000)))
        self.assertEqual(self.limits, [{"other": {"usedPct": 100, "resetAtMs": 1800000000000}}])
        self.assertFalse(providers.ProviderError("limit").safe_retry)
