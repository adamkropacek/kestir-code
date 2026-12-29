"""Duplex CLI sessions. One process and one immutable execution scope per run.

Only public assistant commentary, reply deltas and structured tool events reach the
UI. A receipt belongs to a specific turn. An ambiguous write is never replayed.
"""
import base64
import io
import selectors
import json
import queue
import re
import threading
import time
import uuid

import completion
import events
import providers


# A background shell may still be running when Codex has finished writing.
# This is a single deadline from the turn boundary, never a retry or a new turn.
COMMAND_GRACE_SECONDS = 60
OTHER_TOOL_GRACE_SECONDS = 2
CHILD_GRACE_SECONDS = 60


def _input(text, image):
    images = providers.image_parts(image)
    return ([{"type": "text", "text": text}] if text else []) + [
        {"type": "image", "url": "data:image/png;base64," + base64.b64encode(i).decode("ascii")}
        for i in images]


def _require_id(value):
    if not isinstance(value, str) or not value:
        raise providers.ProviderError("output")
    return value


def _input_question(params):
    """Project public questions only. Never copy IDs, hidden fields or secret prompts."""
    questions = params.get("questions")
    if not isinstance(questions, list) or not 1 <= len(questions) <= 3:
        return
    def line(value, limit):
        if not isinstance(value, str) or len(value) > limit or not value.strip():
            raise ValueError()
        return " ".join(value.split())
    blocks = []
    try:
        for question in questions:
            if not isinstance(question, dict) or question.get("isSecret", False) is not False:
                return
            rows = [line(question.get("question"), 800)]
            options = question.get("options")
            if options is not None:
                if not isinstance(options, list) or len(options) > 8:
                    return
                for index, option in enumerate(options, 1):
                    if not isinstance(option, dict):
                        return
                    label = line(option.get("label"), 140)
                    detail = option.get("description")
                    rows.append(f"{index}. {label}" + (" - " + line(detail, 500) if detail else ""))
            blocks.append("\n".join(rows))
    except ValueError:
        return
    return "\n\n".join(blocks)


class Codex:
    def __init__(self, send, payload, options):
        self.send, self.options, self.payload = send, options, payload
        self.cancel = None
        self.inbox = options["live_input"]
        self.status = providers.TurnStatus(options)
        self.thread = self.turn = self.steer_id = self.end = None
        self.phase, self.answer, self.current = {}, "", None
        self.writing = self.declined = False
        self.started = False
        self.sequence = 0
        self.state = options.get("native_thread", {})
        self.open_id = self.probe_id = None
        self.resuming = False
        self.inject_id = None
        self.start_id = None
        self.open_tools = {}
        self.finished_tools = set()
        self.final_item = None
        self.confirmed_answer = None
        self.settled = False
        self.rpc("initialize", {"clientInfo": {"name": "kestir_local", "title": "KESTIR CODE", "version": "1.0"}})

    def rpc(self, method, params):
        self.sequence += 1
        self.send({"method": method, "id": self.sequence, "params": params})
        return self.sequence

    def offer(self):
        if (not self.started or not self.turn or self.writing or self.declined or self.steer_id
                or self.end or self.status.reason):
            return
        if follow := self.inbox.take():
            self.status.activity = True
            self.steer_id = self.rpc("turn/steer", {
                "threadId": self.thread, "expectedTurnId": self.turn, "clientUserMessageId": follow.rid,
                "input": _input(follow.text, follow.image)})

    def result(self):
        if self.end and not self.steer_id:
            if self.end.get("status") == "interrupted":
                raise InterruptedError()
            if self.end.get("status") == "failed":
                if self.start_id is None or any(not isinstance(item, dict) or item.get("type") != "userMessage"
                                                for item in self.end.get("items") or ()):
                    self.status.activity = True
                raise self.status.failure(self.end)
            if self.end.get("status") != "completed":
                raise providers.ProviderError("failed")
            answer = self.confirmed_answer or self.answer
            if self.state and answer and self.turn:
                self.state["confirmed"] = self.thread, self.turn
            return answer

    def snapshot_answer(self):
        if self.confirmed_answer is not None:
            return
        # If item/completed was lost, the turn snapshot can be the first event
        # labelling the streamed text as a progress note rather than an answer.
        finals = []
        for item in self.end.get("items") or ():
            if not isinstance(item, dict) or item.get("type") != "agentMessage":
                continue
            key, phase, text = item.get("id"), item.get("phase"), item.get("text")
            if (phase in ("commentary", "partial_answer") and key is not None and key == self.current
                    and self.phase.get(key) != "final_answer"):
                self.phase[key] = phase
                self.message(key, text if isinstance(text, str) and text.strip() else self.answer, True)
            elif phase == "final_answer" and isinstance(text, str) and text.strip():
                finals.append((key, text))
        if len(finals) != 1:
            return
        key, text = finals[0]
        if key is not None and not isinstance(key, str):
            return
        self.phase[key] = "final_answer"
        self.message(key, text, True)

    def settle(self):
        # Keep activity IDs live until the last matching result or the bounded drain.
        if self.settled or not self.end:
            return
        self.settled = True
        receipt = self.options.get("run_receipt")
        if receipt is not None:
            receipt["checks"]["pending_tools"] = len(self.open_tools)
            missing = sum(kind == "commandExecution" for kind in self.open_tools.values())
            if missing:
                receipt["checks"]["unconfirmed_commands"] = missing
        events.progress(self.options, {"type": "turn.completed" if self.end.get("status") == "completed" else "turn.failed"})

    def late_tool(self, item, *, snapshot=False):
        if self.settled or not isinstance(item, dict):
            return
        key, kind = item.get("id"), item.get("type")
        if not isinstance(key, str) or not kind or self.open_tools.get(key) != kind:
            return
        status = item.get("status")
        if status not in ("completed", "failed", "declined", "success", "error", "errored"):
            # A snapshot can include running items. Only the completion event
            # itself is authoritative for kinds without a status field.
            if snapshot or status is not None:
                return
        self.open_tools.pop(key)
        tool = _tool(item)
        receipt = self.options.get("run_receipt")
        if receipt is not None:
            checks = receipt["checks"]
            checks["late_tools"] = checks.get("late_tools", 0) + 1
            if not events.empty_search(tool) and (
                    tool.get("status") in ("failed", "declined", "error", "errored") or tool.get("exit_code") not in (0, None)):
                checks["late_tool_failed"] = True
        events.progress(self.options, {"type": "item.completed", "item": tool})

    def interrupt(self, incoming):
        """Stop the exact turn. Only a terminal event authorizes a later resume."""
        if not (self.thread and self.turn and not self.end and self.state.get("persist")
                and self.start_id is not None and not self.steer_id):
            return
        self.rpc("turn/interrupt", {"threadId": self.thread, "turnId": self.turn})
        until = time.monotonic() + 1.5
        while (remaining := until - time.monotonic()) > 0:
            try:
                msg = incoming.get(timeout=remaining)
            except queue.Empty:
                return
            if not isinstance(msg, dict):
                return
            params = msg.get("params")
            if (msg.get("method") != "turn/completed" or not isinstance(params, dict)
                    or params.get("threadId") != self.thread):
                continue
            turn = params.get("turn")
            if isinstance(turn, dict) and turn.get("id") == self.turn:
                if turn.get("status") == "interrupted":
                    self.state["interrupted"] = self.thread, self.turn
                return

    def open_thread(self, resume=False):
        self.resuming = resume
        params = dict(self.params)
        if resume:
            params.update(threadId=self.state["resume"], excludeTurns=True)
        else:
            params["ephemeral"] = not bool(self.state)
        self.open_id = self.rpc("thread/resume" if resume else "thread/start", params)

    def probe(self):
        self.probe_id = self.rpc("thread/turns/list", {"threadId": self.state["resume"],
                                   "limit": 1, "sortDirection": "desc", "itemsView": "notLoaded"})

    def fresh(self, reason):
        # Falling back to a new thread would silently discard the conversation.
        if self.options.get("run_receipt") is not None:
            self.options["run_receipt"]["continuation"] = reason
        raise providers.ProviderError("history")

    def response(self, msg):
        key, value = msg["id"], msg.get("result") or {}
        if key == "profile-check":
            import hashlib
            profile = value.get("account") if isinstance(value, dict) else None
            email = profile.get("email") if isinstance(profile, dict) and profile.get("type") == "chatgpt" else None
            if (msg.get("error") or not isinstance(email, str) or not email.strip()
                    or hashlib.sha256(email.encode()).hexdigest() != self.state.get("expected_account")):
                raise providers.ProviderError("auth")
            if self.state.get("resume"):
                return self.probe()
            return self.open_thread()
        if key == "hook-inventory":
            # Advisory only. Older CLIs may not support this query. Never persist commands or paths.
            data = value.get("data") if isinstance(value, dict) else None
            if (not msg.get("error") and isinstance(data, list) and len(data) == 1
                    and isinstance(data[0], dict) and isinstance(data[0].get("hooks"), list)):
                enabled = [h for h in data[0]["hooks"] if isinstance(h, dict) and h.get("enabled") is True]
                ready = sum(h.get("trustStatus") in ("trusted", "managed") for h in enabled)
                self.options["run_receipt"]["hooks"] = {"enabled": len(enabled), "trusted": ready}
            return
        if key == self.steer_id and self.steer_id is not None:
            self.steer_id = None
            if msg.get("error"):
                # The provider explicitly refused the addition. Keep it at the head of the queue.
                self.declined = True
                self.inbox.resolve(False)
            elif value.get("turnId") == self.turn:
                self.inbox.resolve(True)
            else:
                self.declined = True
                self.inbox.resolve(None)
            return self.result()
        if key != self.sequence:
            return
        if msg.get("error") and providers._failure_reason(msg):
            if "result" in msg or self.started:
                self.status.activity = True
            raise self.status.failure(msg)
        if self.inject_id is not None and key == self.inject_id:
            # Unsupported or ambiguous context delivery must never change the user prompt.
            if "error" in msg or not isinstance(msg.get("result"), dict):
                raise providers.ProviderError("history")
            if self.options.get("role_history") and self.options.get("run_receipt") is not None:
                self.options["run_receipt"]["history_mode"] = "native"
            self.start_turn()
            return
        opts = self.options
        if key == self.probe_id:
            rows = value.get("data") if isinstance(value, dict) else None
            if self.state.get("manual_followup") and not self.resuming:
                # The CLI may have closed a turn after the transport was lost.
                # Pin the terminal status for the second probe before sending.
                last = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
                if (msg.get("error") or not isinstance(last, dict) or last.get("id") != self.state["previous"]
                        or last.get("status") not in ("interrupted", "failed", "completed")):
                    self.fresh("unavailable" if msg.get("error") else "diverged")
                self.state["previous_status"] = last["status"]
            if (not msg.get("error") and isinstance(rows, list) and len(rows) == 1
                    and isinstance(rows[0], dict) and rows[0].get("id") == self.state["previous"]
                    and rows[0].get("status") == self.state.get("previous_status", "completed")):
                if self.resuming:
                    self.send_context()
                else:
                    self.open_thread(True)
            elif self.resuming:
                # The loaded thread changed between inspection and resume. Do not send anything.
                raise providers.ProviderError("history")
            else:
                self.fresh("unavailable" if msg.get("error") else "diverged")
            return
        if msg.get("error"):
            if key == self.open_id and self.resuming and "result" not in msg and not providers._failure_reason(msg):
                self.fresh("unavailable")
                return
            raise providers.ProviderError(providers._failure_reason(msg) or "failed")
        if key == 1:
            if opts.get("run_receipt") is not None:
                version = re.search(r"/(\d+\.\d+\.\d+)(?:\s|$)", str(value.get("userAgent", "")))
                if version:
                    opts["run_receipt"]["cli_version"] = version[1]
            self.send({"method": "initialized"})
            params = {
                "cwd": opts["workspace"], "approvalPolicy": "never",
                "sandbox": "danger-full-access", "model": opts.get("model") or None,
                "serviceTier": providers.SPEED_TIERS.get(opts.get("speed")),
                "config": {"analytics.enabled": False}}
            if opts.get("private_turn") or not opts.get("native_codex"):
                params["config"].update({"hooks": {}, "features.hooks": False, "features.memories": False})
            self.params = params
            if self.state.get("expected_account"):
                return self.send({"method": "account/read", "id": "profile-check", "params": {"refreshToken": False}})
            if self.state.get("resume"):
                self.probe()
            else:
                self.open_thread()
        elif key == self.open_id:
            thread = value.get("thread") or {}
            self.thread = _require_id(thread.get("id"))
            if self.state.get("manual_followup") and (thread.get("status") or {}).get("type") != "idle":
                raise providers.ProviderError("history")
            if self.resuming and (self.thread != self.state["resume"]
                    or (self.state.get("previous_model") and value.get("model") != self.state["previous_model"])
                    or (thread.get("status") or {}).get("type") == "active"):
                raise providers.ProviderError("history")
            expected_ephemeral = not self.state
            if opts.get("native_codex") and (value.get("cwd") != opts["workspace"]
                    or (opts.get("model") and value.get("model") != opts["model"])
                    or (value.get("sandbox") or {}).get("type") != "dangerFullAccess"
                    or value.get("approvalPolicy") != self.params["approvalPolicy"]
                    or thread.get("ephemeral") is not expected_ephemeral):
                raise providers.ProviderError("history")
            if opts.get("native_codex"):
                receipt = opts["run_receipt"]
                receipt["history_mode"] = "resumed" if self.resuming else "new" if self.state else "ephemeral"
                receipt["temporary"] = expected_ephemeral
                receipt["native_hooks"] = not opts.get("private_turn")
                if receipt["native_hooks"]:
                    self.send({"method": "hooks/list", "id": "hook-inventory", "params": {"threadId": self.thread}})
            self.model = value.get("model")
            if opts.get("run_receipt") is not None:
                receipt = opts["run_receipt"]
                receipt["sources_reported"] = len(value.get("instructionSources") or [])
                if providers.valid_model_id(self.model):
                    receipt["actual_model"] = self.model
            self.effort = providers.effective_effort(opts["effort"])
            if self.resuming:
                self.probe()
            else:
                self.send_context()
        elif key == self.start_id:
            self.turn = _require_id(value["turn"]["id"])
            self.started = True
            if self.state.get("persist"):
                # Acknowledged by turn/start, not inferred from a stream event.
                self.state["accepted"] = self.thread, self.turn

    def send_context(self):
        opts = self.options
        if not opts.get("plan_from"):
            return self.start_turn()
        transcript = opts.get("role_history", ())
        if self.resuming or [row["role"] for row in transcript] != ["user", "assistant"]:
            raise providers.ProviderError("history")
        items = []
        items.extend({"type": "message", "role": row["role"],
                      "content": [{"type": "output_text" if row["role"] == "assistant" else "input_text",
                                   "text": row["content"]}]} for row in transcript)
        if items:
            self.inject_id = self.rpc("thread/inject_items", {"threadId": self.thread, "items": items})
        else:
            self.start_turn()

    def start_turn(self):
        if self.cancel is not None and self.cancel.is_set():
            raise InterruptedError()
        opts = self.options
        params = {"threadId": self.thread, "input": _input(*self.payload),
                  "clientUserMessageId": opts["request_id"]}
        if self.effort in providers.CODEX_EFFORTS:
            params["effort"] = self.effort
        if opts.get("speed") in providers.SPEED_TIERS:
            params["serviceTier"] = providers.SPEED_TIERS[opts["speed"]]
        self.start_id = self.rpc("turn/start", params)
        self.payload = None

    def event(self, msg):
        method = msg.get("method")
        if "id" in msg:
            if method:
                self.status.activity = True
                if method == "item/tool/requestUserInput":
                    p = msg.get("params")
                    receipt = self.options.get("run_receipt")
                    if (isinstance(p, dict) and self.thread and self.turn and not self.end
                            and p.get("threadId") == self.thread and p.get("turnId") == self.turn
                            and receipt is not None and not self.steer_id and not self.status.reason):
                        question = _input_question(p)
                        if question:
                            # End this CLI process without answering the RPC. Only a confirmed
                            # interruption can bind the reply. Never replay a UI transcript.
                            receipt["checks"]["input_question"] = True
                            receipt["checks"]["pending_tools"] = len(self.open_tools)
                            return question
                # Never grant permissions or session-wide rules from the model.
                self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported client request"}})
                return
            return self.response(msg)
        p = msg.get("params") or {}
        if method == "account/rateLimits/updated":
            # Account events are global and may arrive before the first thread exists.
            providers._codex_limits(self.options, p.get("rateLimits"))
            return
        if not isinstance(method, str) or (method.startswith(("hook/", "turn/", "command/"))
                                           and method not in ("turn/started", "turn/completed")):
            self.status.activity = True
        if isinstance(method, str) and method.startswith("item/"):
            item = p.get("item")
            if not isinstance(item, dict) or item.get("type") != "userMessage":
                self.status.activity = True
        if method == "hook/completed" and self.thread and p.get("threadId") == self.thread:
            receipt = self.options.get("run_receipt")
            if receipt is not None:
                key = "hooks_ok" if (p.get("run") or {}).get("status") == "completed" else "hooks_other"
                receipt[key] = receipt.get(key, 0) + 1
            return
        if self.thread and method == "thread/started":
            child = p.get("thread")
            if isinstance(child, dict) and child.get("parentThreadId") == self.thread and child.get("id") != self.thread:
                self.status.activity = True
                source = child.get("source")
                agent = source.get("subAgent") if isinstance(source, dict) else None
                spawn = agent.get("thread_spawn") if isinstance(agent, dict) else None
                events.progress(self.options, {"type": "item.started", "item": {
                    "type": "sub_agent_activity", "kind": "started", "agent_thread_id": child.get("id"),
                    "nickname": child.get("agentNickname"), "title": child.get("name"),
                    "agent_path": spawn.get("agent_path") if isinstance(spawn, dict) else None}})
            return
        if not self.thread:
            return
        if p.get("threadId") != self.thread:
            if method in ("thread/name/updated", "turn/started", "turn/plan/updated",
                          "item/started", "item/completed", "turn/completed"):
                events.codex_child(self.options, p.get("threadId"), method, p)
            return
        if method == "turn/started" and not self.turn:
            self.turn = _require_id(p["turn"]["id"])
        if not self.turn or p.get("turnId", self.turn) != self.turn:
            return
        if method == "error":
            if p.get("willRetry") is False and p.get("turnId") == self.turn:
                self.status.reason = providers._failure_reason(p)
            return
        opts = self.options
        if self.end:
            if method == "item/completed" and p.get("turnId") == self.turn:
                self.late_tool(p.get("item"))
            return
        if method == "turn/completed" and p["turn"]["id"] == self.turn:
            self.end = p["turn"]
            for item in self.end.get("items") or ():
                # The CLI may omit item/started. An unfinished command in its last
                # snapshot must still block recovery until a matching result arrives.
                if (isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
                        and isinstance(item.get("type"), str) and item["type"] in _TOOLS
                        and item.get("status") in ("inProgress", "in_progress", "running", "pending")
                        and item["id"] not in self.finished_tools):
                    self.open_tools.setdefault(item["id"], item["type"])
                self.late_tool(item, snapshot=True)
            if self.end.get("status") == "completed":
                self.snapshot_answer()
            if self.end.get("status") != "completed" or opts.get("run_receipt") is None:
                self.settle()
            return self.result()
        if method == "item/commandExecution/outputDelta":
            # Signal activity only. Keep command output out of notes and receipts.
            key = p.get("itemId")
            if (p.get("turnId") == self.turn and isinstance(key, str)
                    and self.open_tools.get(key) == "commandExecution"
                    and isinstance(p.get("delta"), str) and p["delta"]):
                events.progress(opts, {"type": "command.output"})
            return
        if method == "turn/plan/updated":
            steps = [{"text": s.get("step"), "status": "in_progress" if s.get("status") == "inProgress"
                      else s.get("status")} for s in p.get("plan", []) if isinstance(s, dict)]
            events.progress(opts, {"type": "item.updated", "item": {"type": "todo_list", "items": steps,
                                                                    "explanation": p.get("explanation")}})
        elif method == "thread/tokenUsage/updated":
            usage = p.get("tokenUsage") or {}
            total = usage.get("total")
            outputs = total.get("outputTokens") if isinstance(total, dict) else None
            if ((usage.get("last") or {}).get("outputTokens")
                    or outputs is not None and outputs != self.state.get("base", (0, 0))[1]):
                self.status.activity = True
            if self.state and isinstance(total, dict):
                keys = ("inputTokens", "outputTokens")
                counts = tuple(total.get(k) for k in keys)
                if all(type(n) is int and 0 <= n <= 10**12 for n in counts):
                    base = self.state.get("base", (0, 0))
                    self.state["total"] = counts
                    if all(n >= old for n, old in zip(counts, base)):
                        total = dict(zip(keys, (n - old for n, old in zip(counts, base))))
            events.progress(opts, {"type": "usage", "model": getattr(self, "model", None),
                                   "total": total, "usage": {
                "input_tokens": (usage.get("last") or {}).get("inputTokens", 0),
                "model_context_window": usage.get("modelContextWindow")}})
        elif method == "item/agentMessage/delta":
            self.message(p["itemId"], p["delta"], False)
        elif method in ("item/started", "item/completed"):
            item = p["item"]
            kind, key = item.get("type"), item.get("id")
            if kind == "agentMessage":
                if item.get("phase"):
                    self.phase[key] = item["phase"]
                text = item.get("text")
                if method == "item/completed" and (not isinstance(text, str) or not text.strip()):
                    # An envelope without a body does not confirm the streamed text.
                    if key != self.current or self.phase.get(key) not in ("commentary", "partial_answer"):
                        return
                    text = self.answer
                self.message(key, text if text is not None else "", method == "item/completed")
            elif kind == "subAgentActivity":
                events.progress(opts, {"type": method.replace("/", "."), "item": {
                    "type": "sub_agent_activity", "kind": item.get("kind"),
                    "agent_thread_id": item.get("agentThreadId"), "agent_path": item.get("agentPath")}})
            elif kind in _TOOLS:
                if isinstance(key, str) and key:
                    if method == "item/started" and key in self.finished_tools:
                        return
                    if method == "item/started":
                        self.open_tools[key] = kind
                    elif self.open_tools.get(key, kind) != kind:
                        return
                    else:
                        self.open_tools.pop(key, None)
                        self.finished_tools.add(key)
                self.writing = False
                if self.answer and self.phase.get(self.current) is None:
                    events.progress(opts, {"type": "commentary", "text": self.answer, "complete": True})
                    events.progress(opts, {"type": "reply", "text": ""})
                    self.answer = ""
                events.progress(opts, {"type": method.replace("/", "."), "item": _tool(item)})
            # Private reasoning, tool contents and provider metadata never become assistant messages.

    def message(self, key, text, complete):
        if not isinstance(text, str) or (not complete and key is not None and key == self.final_item):
            return
        # A late start, delta or unlabelled item cannot demote an explicit
        # completed final. Still accept a subsequent explicit final and notes.
        if self.confirmed_answer is not None and not (complete and self.phase.get(key) == "final_answer"):
            if key != self.final_item and self.phase.get(key) in ("commentary", "partial_answer"):
                events.progress(self.options, {"type": "commentary", "text": text, "complete": complete})
            return
        if self.phase.get(key) in ("commentary", "partial_answer"):
            # Some streams declare the phase only at item/completed. Retract
            # just this provisional answer and allow steering again.
            if key is not None and key == self.current:
                self.answer, self.current, self.writing = "", None, False
                events.progress(self.options, {"type": "reply", "text": ""})
            events.progress(self.options, {"type": "commentary", "text": text, "complete": complete})
            return
        self.writing = True
        if key != self.current:
            self.answer, self.current = "", key
        if complete:
            self.final_item = key
        self.answer = text if complete else self.answer + text
        if len(self.answer) > 1_000_000:
            raise providers.ProviderError("output")
        if complete and self.phase.get(key) == "final_answer" and self.answer.strip():
            self.confirmed_answer = self.answer
        events.progress(self.options, {"type": "reply", "text": self.answer, "complete": complete})


_TOOLS = events.CODEX_TOOLS
_tool = events.codex_tool


class Claude:
    """A stream-json session accepts new user messages at tool boundaries.

    Only matching replays of our own UUID acknowledge delivery. Tool results
    also use role=user, but are never receipts or instructions from a person.
    """
    def __init__(self, send, payload, options):
        self.send, self.options = send, options
        self.inbox = options["live_input"]
        self.phone = bool(options.get("phone_context")) or (options.get("request_id") or "").startswith("phone_")
        self.status = providers.TurnStatus(options)
        self.waiting = None
        self.tools = set()
        self.writing = False
        self.ready = False
        self.end = None
        self.previous = []
        # A stream-json result ends one model turn, not necessarily this request.
        # Only local work owned by this CLI can keep the session open.
        self.background = {}
        # A completion can reach stdout before the async launch receipt.
        self.finished_tasks = set()
        self.notified = False
        self.candidate = None
        self.initial_id = str(uuid.uuid4())
        # A resumed CLI first reports commands left over from its previous process.
        self.delivered = False
        self.final_text = None
        self.resume_blocked = False
        self.send(dict(json.loads(payload), uuid=self.initial_id))

    def offer(self):
        if self.phone or not self.ready or self.waiting or self.writing or self.end or self.status.reason:
            return
        if follow := self.inbox.take():
            self.status.activity = True
            _, payload = providers.provider_request("claude", follow.text, [], follow.image, self.options)
            self.waiting = str(uuid.uuid4())
            self.send(dict(json.loads(payload), uuid=self.waiting))

    def _task(self, msg):
        subtype = msg.get("subtype")
        if subtype == "init":
            self.ready = True
            self.notified = False
            self.candidate = None
            return
        task, tool = msg.get("task_id"), msg.get("tool_use_id")
        if subtype == "task_notification" and task is None and isinstance(tool, str) and tool:
            task = next((key for key, value in self.background.items() if value == tool), None)
        if not isinstance(task, str) or not 0 < len(task) <= 256:
            return
        if task in self.finished_tasks:
            return
        if subtype == "task_started":
            if (msg.get("task_type") == "local_workflow" or
                    (msg.get("task_type") == "local_agent" and msg.get("is_backgrounded") is True)):
                self.background.setdefault(task, tool)
        elif (subtype == "task_notification" and task in self.background
              and events.claude_task_status(msg)
              and (not tool or not self.background[task] or tool == self.background[task])):
            self.background.pop(task)
            self.finished_tasks.add(task)
            self.notified = True

    def _launched(self, msg, content):
        # Older CLIs may only identify the async task in a tool receipt.
        meta = msg.get("tool_use_result")
        if not isinstance(meta, dict) or meta.get("status") != "async_launched":
            return
        task = meta.get("taskId") if meta.get("taskType") == "local_workflow" else meta.get("agentId")
        if not isinstance(task, str) or not 0 < len(task) <= 256 or not isinstance(content, list):
            return
        results = [p for p in content if isinstance(p, dict) and p.get("type") == "tool_result"]
        if len(results) == 1 and not results[0].get("is_error"):
            tool = results[0].get("tool_use_id")
            if (isinstance(tool, str) and tool in self.tools and task not in self.finished_tasks
                    and tool not in self.background.values()):
                self.background.setdefault(task, tool)

    def _finish(self, msg):
        events.progress(self.options, msg)
        state = self.options.get("claude_thread")
        try:
            self.end = providers.claude_result(json.dumps(msg))
        except providers.ProviderError as exc:
            if (exc.reason != "empty" or not state or not self.final_text or self.tools or self.waiting
                    or self.background or self.resume_blocked or msg.get("session_id") != state.get("init")):
                raise
            # A matching end_turn text can survive an empty success envelope.
            self.end = self.final_text
            self.options["run_receipt"]["checks"]["restored_answer"] = True
        if state:
            if (state.get("init") != state["claude"] or msg.get("session_id") != state["claude"]
                    or not state.get("assistant") or state["assistant"] == state.get("last")):
                # The CLI already received this request. Do not retry or bind
                # a result to an unconfirmed session or a replayed answer.
                raise providers.ProviderError("output")
            state["confirmed"] = state["claude"], state["assistant"]
        if not self.waiting:
            return self.result()

    def _leftover_result(self, msg):
        origin = msg.get("origin")
        return (msg.get("type") == "result" and not self.delivered
                and msg.get("subtype") == "success" and not msg.get("is_error")
                and isinstance(origin, dict) and origin.get("kind") == "task-notification")

    @staticmethod
    def _user_replay(msg):
        message = msg.get("message")
        if (msg.get("isReplay") is not True or msg.get("parent_tool_use_id")
                or msg.get("tool_use_result") is not None or not isinstance(message, dict)
                or message.get("role") != "user"):
            return False
        content = message.get("content")
        return isinstance(content, list) and bool(content) and all(
            isinstance(part, dict) and part.get("type") in ("text", "image") for part in content)

    def event(self, msg):
        kind = msg.get("type")
        replay = kind == "user" and self._user_replay(msg)
        if replay and msg.get("uuid") == self.initial_id:
            self.delivered = True
            return
        if kind == "command_lifecycle":
            if msg.get("command_uuid") == self.initial_id and msg.get("state") == "started":
                self.delivered = True
        elif self._leftover_result(msg):
            # This turn answered an old task notice. Our message is still queued in the CLI.
            self.writing, self.final_text = False, None
            events.progress(self.options, dict(msg, type="claude_intermediate"))
            receipt = self.options.get("run_receipt")
            if receipt is not None:
                receipt["checks"]["leftover_notices"] = receipt["checks"].get("leftover_notices", 0) + 1
            return
        if kind != "result":
            self.status.observe(msg)
        if kind == "control_request":
            # A declined or unsupported request leaves the outcome of this turn uncertain.
            self.resume_blocked = True
            request_id, request = msg.get("request_id"), msg.get("request")
            if not isinstance(request_id, str) or not request_id.strip():
                return  # Cannot correlate a response. Activity still prevents a retry.
            response = {"request_id": request_id}
            if (isinstance(request, dict) and request.get("subtype") == "can_use_tool"
                    and isinstance(request.get("tool_name"), str) and request["tool_name"].strip()
                    and isinstance(request.get("input"), dict)):
                response.update(subtype="success", response={"behavior":"deny", "message":"Approvals unavailable"})
            else:
                response.update(subtype="error", error="Unsupported client request")
            self.send({"type":"control_response", "response":response})
            return
        if msg.get("parent_tool_use_id"):
            if msg.get("type") in ("assistant", "user"):
                events.progress(self.options, msg)
            return
        state = self.options.get("claude_thread")
        if state and not msg.get("isReplay"):
            if kind == "system" and msg.get("subtype") == "init":
                if (msg.get("session_id") != state["claude"] or
                        msg.get("cwd", self.options["workspace"]) != self.options["workspace"]):
                    raise providers.ProviderError("output")
                state["init"] = msg["session_id"]
                state.pop("assistant", None)
            elif kind == "assistant" and state.get("init"):
                if msg.get("session_id") != state["claude"]:
                    raise providers.ProviderError("output")
                state["assistant"] = msg.get("uuid")
        if kind == "system":
            self._task(msg)
        if replay and self.waiting and msg.get("uuid") == self.waiting:
            self.inbox.resolve(True)
            self.waiting = None
            if self.end:
                self.previous.append(self.end)
                self.end = None
            return
        if kind == "stream_event":
            entry = msg.get("event") or {}
            delta = entry.get("delta") or {}
            if delta.get("type") == "text_delta" and not self.tools:
                self.writing = True
        if kind in ("assistant", "user"):
            message = msg.get("message")
            if not isinstance(message, dict):
                return
            content = message.get("content")
            self.final_text = None
            if (kind == "assistant" and state and state.get("init") and not msg.get("isReplay")
                    and message.get("role") == "assistant" and message.get("stop_reason") == "end_turn"
                    and isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
                    and content[0].get("type") == "text" and isinstance(content[0].get("text"), str)
                    and content[0]["text"].strip()):
                self.final_text = content[0]["text"]
            if kind == "user":
                self._launched(msg, content)
            for part in content if isinstance(content, list) else ():
                if not isinstance(part, dict):
                    continue
                if kind == "assistant" and part.get("type") == "tool_use":
                    self.tools.add(part.get("id"))
                    self.writing = False
                elif kind == "user" and part.get("type") == "tool_result":
                    if part.get("is_error") or part.get("tool_use_id") not in self.tools:
                        self.resume_blocked = True
                    self.tools.discard(part.get("tool_use_id"))
                elif kind == "assistant" and part.get("type") == "text" and not self.tools:
                    self.writing = True
        if kind == "result":
            self.status.observe(msg)
            if (msg.get("subtype") == "success" and not msg.get("is_error")
                    and (self.background or self.notified)):
                # Leave stdin open for the CLI's own task notification turn. Never
                # resend the prompt, promote a child summary or repeat tool calls.
                self.writing = False
                events.progress(self.options, dict(msg, type="claude_intermediate"))
                if not self.background:
                    # Notification overtook the parent's result. The next init
                    # normally follows immediately, even with queued_turn_count=0.
                    self.candidate = (time.monotonic(), msg)
                self.notified = False
                receipt = self.options.get("run_receipt")
                if receipt is not None:
                    checks = receipt["checks"]
                    checks["intermediate_results"] = checks.get("intermediate_results", 0) + 1
                return
            return self._finish(msg)
        events.progress(self.options, msg)

    def result(self):
        if self.end is not None:
            if self.options.get("run_receipt") is not None:
                self.options["run_receipt"]["checks"]["pending_tools"] = len(self.tools)
            # A second turn on the same stream may repeat the initial reply verbatim.
            parts = []
            for value in [*self.previous, self.end]:
                if not parts or parts[-1] != value:
                    parts.append(value)
            return "\n\n".join(parts)


def _live_lines(stream, done, limit):
    """Avoid holding stdout's buffered lock across an idle pipe on POSIX.

    A service launched by a successful turn can inherit stdout. Popen's
    context manager must be able to close our pipe without waiting for that
    service to exit. Only the reader thread owns the extra line buffer.
    """
    if providers.WINDOWS or not isinstance(stream, io.BufferedReader):
        while not done.is_set() and (raw := stream.readline(limit + 1)):
            yield raw
        return

    class Pipe(io.RawIOBase):
        def readable(self):
            return True

        def readinto(self, buffer):
            while not done.is_set():
                if selector.select(.1):
                    # The selector sees only the kernel pipe. A buffered
                    # read can hide the final frame until a later write or
                    # EOF. This reader owns stdout from the first byte.
                    return stream.raw.readinto(buffer)
            return 0

    with selectors.DefaultSelector() as selector, io.BufferedReader(Pipe()) as lines:
        selector.register(stream, selectors.EVENT_READ)
        while not done.is_set() and (raw := lines.readline(limit + 1)):
            yield raw


def run(process, provider, payload, options, cancel):
    """Read, write and accept follow-ups independently, including while a tool is blocked."""
    incoming, outgoing = queue.Queue(maxsize=32), queue.Queue()
    done = threading.Event()
    malformed = object()

    def receive(value):
        while not done.is_set():
            try:
                incoming.put(value, timeout=.1)
                return
            except queue.Full:
                continue

    def read():
        try:
            # stdin replay can include the base64 encoding of up to 20 MiB of PNGs.
            limit = 32 * 1024 * 1024
            for raw in _live_lines(process.stdout, done, limit):
                if len(raw) > limit:
                    receive(providers.ProviderError("output"))
                    return
                try:
                    record = json.loads(raw)
                except (ValueError, UnicodeError):
                    if raw.strip():
                        receive(malformed)
                    continue
                receive(record if isinstance(record, dict) and record else malformed)
        except (ValueError, OSError):
            receive(providers.ProviderError("failed"))
        finally:
            receive(None)

    def write():
        try:
            while not done.is_set():
                msg = outgoing.get()
                if msg is None:
                    return
                process.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())
                process.stdin.flush()
                del msg
        except (OSError, ValueError):
            receive(providers.ProviderError("failed"))

    session = (Codex if provider == "codex" else Claude)(outgoing.put, payload, options)
    if provider == "codex":
        session.cancel = cancel
    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=write, daemon=True).start()
    last, ended = time.monotonic(), None
    deferred = None

    def awaiting_children(elapsed=0):
        # Wait for an active child, but only drain queued messages briefly
        # for a terminal status with no result. Never restart a child.
        return any(row["request_id"] == options["request_id"] and
                   ((elapsed < CHILD_GRACE_SECONDS and row["status"] == "running") or
                    (elapsed < .65 and (row["status"] == "unknown" or
                     row["status"] == "done" and not completion.has_agent_result(row))))
                   for row in events.subagents(options["chat_id"]))
    try:
        while not cancel.is_set():
            providers._check_timeout(last, providers.LOCAL_IDLE_TIMEOUT)
            try:
                msg = incoming.get(timeout=.07)
            except queue.Empty:
                msg = {}
            if cancel.is_set():
                break
            if deferred is not None and (isinstance(msg, providers.ProviderError) or msg is malformed):
                # The CLI already acknowledged this turn. A damaged report
                # during the bounded drain is separate from pending tool IDs.
                checks = options["run_receipt"]["checks"]
                checks["late_transport_error"] = "output" if msg is malformed else msg.reason
                msg = {} if msg is malformed else None
            if isinstance(msg, Exception):
                raise msg
            if msg is malformed:
                session.status.activity = True
                continue
            if provider == "claude" and session.candidate:
                since, candidate = session.candidate
                if msg is None or (not msg and time.monotonic() - since >= 1):
                    session.candidate = None
                    result = session._finish(candidate)
                    if result is not None:
                        return result
                    ended = time.monotonic()
            if deferred is not None:
                # A background command may finish after the final answer. Accept
                # only reports, never replay the turn or grant new permissions.
                elapsed = time.monotonic() - ended
                grace = (COMMAND_GRACE_SECONDS if "commandExecution" in session.open_tools.values()
                         else OTHER_TOOL_GRACE_SECONDS)
                if msg and "id" not in msg:
                    params = msg.get("params") or {}
                    if params.get("threadId") != session.thread:
                        if elapsed < CHILD_GRACE_SECONDS and msg.get("method") != "thread/started":
                            session.event(msg)
                    elif (elapsed < grace and msg.get("method") == "item/completed"
                          and params.get("turnId") == session.turn):
                        session.late_tool(params.get("item"))
                if msg is None or not ((session.open_tools and elapsed < grace) or awaiting_children(elapsed)):
                    session.settle()
                    return deferred
                continue
            if msg is None or (ended is not None and time.monotonic() - ended > 4):
                if session.end:
                    # An ambiguous final addition is marked explicitly by Chat._work.
                    if provider == "codex":
                        session.steer_id = None
                        session.settle()
                    return session.result()
                # EOF is not a terminal acknowledgement, even after a structured error.
                raise providers.ProviderError(session.status.reason or "failed")
            if msg:
                last = time.monotonic()
                result = session.event(msg)
                if result is not None:
                    if provider == "codex" and options.get("run_receipt") is not None:
                        if options["run_receipt"]["checks"].get("input_question"):
                            session.interrupt(incoming)
                            return result
                        children = awaiting_children()
                        if children:
                            options["run_receipt"]["checks"]["late_agent_check"] = True
                        if children or session.open_tools:
                            events.progress(options, {"type": "waiting_for_tools" if session.open_tools
                                                       else "waiting_for_agents"})
                            deferred, ended = result, ended if ended is not None else last
                            continue
                        session.settle()
                    return result
                if session.end and ended is None:
                    ended = last
                elif not session.end:
                    ended = None
            if not cancel.is_set():
                session.offer()
        if provider == "codex":
            session.interrupt(incoming)
        raise InterruptedError()
    finally:
        done.set()
        outgoing.put(None)
