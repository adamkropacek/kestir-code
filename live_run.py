"""Duplex CLI sessions. One process and one immutable execution scope per run.

Only public assistant commentary, reply deltas and structured tool events reach the
UI. A receipt belongs to a specific turn. An ambiguous write is never replayed.
"""
import base64
import json
import queue
import re
import threading
import time
import uuid

import events
import providers


def _input(text, image):
    images = providers.image_parts(image)
    text = text.strip() or ("Describe the attached screenshots." if len(images) > 1 else "Describe the attached screenshot.")
    return [{"type": "text", "text": text}] + [
        {"type": "image", "url": "data:image/png;base64," + base64.b64encode(i).decode("ascii")}
        for i in images]


def _followup(text):
    return ("Additional user message while work is in progress. Preserve the original task and include this update. "
            "Change the task only where the user asks you to.\n\n" + text)


def _require_id(value):
    if not isinstance(value, str) or not value:
        raise providers.ProviderError("output")
    return value


class Codex:
    def __init__(self, send, payload, options):
        self.send, self.options, self.payload = send, options, payload
        self.inbox = options["live_input"]
        self.thread = self.turn = self.steer_id = self.end = None
        self.phase, self.answer, self.current = {}, "", None
        self.writing = self.declined = False
        self.started = False
        self.sequence = 0
        self.inject_id = None
        self.start_id = None
        self.open_tools = set()
        self.rpc("initialize", {"clientInfo": {"name": "kestir_local", "title": "KESTIR CODE", "version": "1.0"}})

    def rpc(self, method, params):
        self.sequence += 1
        self.send({"method": method, "id": self.sequence, "params": params})
        return self.sequence

    def offer(self):
        if not self.started or not self.turn or self.writing or self.declined or self.steer_id or self.end:
            return
        if follow := self.inbox.take():
            self.steer_id = self.rpc("turn/steer", {
                "threadId": self.thread, "expectedTurnId": self.turn, "clientUserMessageId": follow.rid,
                "input": _input(_followup(follow.text), follow.image)})

    def result(self):
        if self.end and not self.steer_id:
            if self.end.get("status") == "interrupted":
                raise InterruptedError()
            if self.end.get("status") != "completed":
                raise providers.ProviderError(providers._failure_reason(self.end) or "failed")
            return self.answer

    def response(self, msg):
        key, value = msg["id"], msg.get("result") or {}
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
        if self.inject_id is not None and key == self.inject_id:
            # Unknown method is a definite non-write. Never replay ambiguous requests.
            err = msg.get("error")
            if "error" in msg:
                if "result" in msg or not isinstance(err, dict) or err.get("code") != -32601:
                    raise providers.ProviderError("history")
                text, image = self.payload
                self.payload = (providers.history_prompt(self.options["role_history"], text), image)
            elif not isinstance(msg.get("result"), dict):
                raise providers.ProviderError("history")
            if self.options.get("run_receipt") is not None:
                self.options["run_receipt"]["history_mode"] = "labelled" if err else "native"
            self.start_turn()
            return
        if msg.get("error"):
            raise providers.ProviderError(providers._failure_reason(msg) or "failed")
        opts = self.options
        if key == 1:
            if opts.get("run_receipt") is not None:
                version = re.search(r"/(\d+\.\d+\.\d+)(?:\s|$)", str(value.get("userAgent", "")))
                if version:
                    opts["run_receipt"]["cli_version"] = version[1]
            self.send({"method": "initialized"})
            params = {
                "ephemeral": True, "cwd": opts["workspace"], "approvalPolicy": "never",
                "sandbox": "danger-full-access", "model": opts.get("model") or None,
                "developerInstructions": ("For multi-step work, use update_plan to show the user a short checklist "
                                          "and keep it up to date as steps finish. Use public commentary for brief progress updates. "
                                          "When delegating, name each subagent after its topic in one or two words. "
                                          "Use underscores for task paths. Ask each for a concise public "
                                          "summary of its result without private paths or credentials."),
                "serviceTier": providers.SPEED_TIERS.get(opts.get("speed")),
                "config": {"hooks": {}, "features.hooks": False, "analytics.enabled": False}}
            if providers.persistent_run("codex", opts):
                params["config"]["model_reasoning_effort"] = "persistent"
            params["developerInstructions"] += "\n" + opts.get("work_instructions", "")
            self.rpc("thread/start", params)
        elif key == 2:
            self.thread = _require_id(value["thread"]["id"])
            self.model = value.get("model")
            if opts.get("run_receipt") is not None:
                receipt = opts["run_receipt"]
                receipt["sources_reported"] = len(value.get("instructionSources") or [])
                if providers.valid_model_id(self.model):
                    receipt["actual_model"] = self.model
            self.effort = providers.effective_effort(opts["effort"])
            if providers.persistent_run("codex", opts):
                if self.model != opts["model"] or value.get("reasoningEffort") != "persistent":
                    raise providers.ProviderError("persistent")
                self.effort = "persistent"
            if opts.get("role_history"):
                items = [{"type": "message", "role": row["role"],
                          "content": [{"type": "input_text" if row["role"] == "user" else "output_text",
                                       "text": row["content"]}]} for row in opts["role_history"]]
                self.inject_id = self.rpc("thread/inject_items", {"threadId": self.thread, "items": items})
            else:
                self.start_turn()
        elif key == self.start_id:
            self.turn = _require_id(value["turn"]["id"])
            self.started = True

    def start_turn(self):
        opts = self.options
        self.start_id = self.rpc("turn/start", {"threadId": self.thread, "input": _input(*self.payload),
                                  "clientUserMessageId": opts["request_id"], "effort": self.effort,
                                  "serviceTier": providers.SPEED_TIERS.get(opts.get("speed"))})
        self.payload = None

    def event(self, msg):
        method = msg.get("method")
        if "id" in msg:
            if method:
                # Never grant permissions or session-wide rules from the model.
                self.send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported client request"}})
                return
            return self.response(msg)
        p = msg.get("params") or {}
        if self.thread and method == "thread/started":
            child = p.get("thread")
            if isinstance(child, dict) and child.get("parentThreadId") == self.thread and child.get("id") != self.thread:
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
        opts = self.options
        if method == "turn/completed" and p["turn"]["id"] == self.turn:
            self.end = p["turn"]
            if self.options.get("run_receipt") is not None:
                self.options["run_receipt"]["checks"]["pending_tools"] = len(self.open_tools)
            events.progress(opts, {"type": "turn.completed" if self.end.get("status") == "completed" else "turn.failed"})
            return self.result()
        if method == "turn/plan/updated":
            steps = [{"text": s.get("step"), "status": "in_progress" if s.get("status") == "inProgress"
                      else s.get("status")} for s in p.get("plan", []) if isinstance(s, dict)]
            events.progress(opts, {"type": "item.updated", "item": {"type": "todo_list", "items": steps,
                                                                    "explanation": p.get("explanation")}})
        elif method == "thread/tokenUsage/updated":
            usage = p.get("tokenUsage") or {}
            events.progress(opts, {"type": "usage", "model": getattr(self, "model", None),
                                   "total": usage.get("total"), "usage": {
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
                self.message(key, item.get("text", ""), method == "item/completed")
            elif kind == "subAgentActivity":
                events.progress(opts, {"type": method.replace("/", "."), "item": {
                    "type": "sub_agent_activity", "kind": item.get("kind"),
                    "agent_thread_id": item.get("agentThreadId"), "agent_path": item.get("agentPath")}})
            elif kind in _TOOLS:
                if key:
                    (self.open_tools.add if method == "item/started" else self.open_tools.discard)(key)
                self.writing = False
                if self.answer and self.phase.get(self.current) is None:
                    events.progress(opts, {"type": "commentary", "text": self.answer, "complete": True})
                    events.progress(opts, {"type": "reply", "text": ""})
                    self.answer = ""
                events.progress(opts, {"type": method.replace("/", "."), "item": _tool(item)})
            # Private reasoning, tool contents and provider metadata never become assistant messages.

    def message(self, key, text, complete):
        if not isinstance(text, str):
            return
        if self.phase.get(key) == "commentary":
            events.progress(self.options, {"type": "commentary", "text": text, "complete": complete})
            return
        self.writing = True
        if key != self.current:
            self.answer, self.current = "", key
        self.answer = text if complete else self.answer + text
        if len(self.answer) > 1_000_000:
            raise providers.ProviderError("output")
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
        self.waiting = None
        self.tools = set()
        self.writing = False
        self.ready = False
        self.end = None
        self.previous = []
        self.send(dict(json.loads(payload), uuid=str(uuid.uuid4())))

    def offer(self):
        if not self.ready or self.waiting or self.writing or self.end:
            return
        if follow := self.inbox.take():
            _, payload = providers.provider_request("claude", _followup(follow.text), [], follow.image, self.options)
            self.waiting = str(uuid.uuid4())
            self.send(dict(json.loads(payload), uuid=self.waiting))

    def event(self, msg):
        if msg.get("parent_tool_use_id"):
            if msg.get("type") in ("assistant", "user"):
                events.progress(self.options, msg)
            return
        kind = msg.get("type")
        if kind == "rate_limit_event" and self.options.get("on_limits"):
            self.options["on_limits"](msg.get("rate_limit_info"))
        if kind == "system" and msg.get("subtype") == "init":
            self.ready = True
        if kind == "user" and self.waiting and msg.get("uuid") == self.waiting:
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
            content = (msg.get("message") or {}).get("content")
            for part in content if isinstance(content, list) else ():
                if not isinstance(part, dict):
                    continue
                if kind == "assistant" and part.get("type") == "tool_use":
                    self.tools.add(part.get("id"))
                    self.writing = False
                elif kind == "user" and part.get("type") == "tool_result":
                    self.tools.discard(part.get("tool_use_id"))
                elif kind == "assistant" and part.get("type") == "text" and not self.tools:
                    self.writing = True
        events.progress(self.options, msg)
        if kind == "result":
            self.end = providers.claude_result(json.dumps(msg))
            if not self.waiting:
                return self.result()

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


def run(process, provider, payload, options, cancel):
    """Read, write and accept follow-ups independently, including while a tool is blocked."""
    incoming, outgoing = queue.Queue(maxsize=32), queue.Queue()
    done = threading.Event()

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
            while not done.is_set():
                raw = process.stdout.readline(limit + 1)
                if not raw:
                    break
                if len(raw) > limit:
                    receive(providers.ProviderError("output"))
                    return
                try:
                    record = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(record, dict):
                    receive(record)
        except (ValueError, OSError):
            pass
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
    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=write, daemon=True).start()
    last, ended = time.monotonic(), None
    deferred = None

    def awaiting_children():
        return any(row["request_id"] == options["request_id"] and
                   (row["status"] in ("running", "unknown") or
                    row["status"] == "done" and not row.get("summary"))
                   for row in events.subagents(options["chat_id"]))
    try:
        while not cancel.is_set():
            providers._check_timeout(last, providers.LOCAL_IDLE_TIMEOUT)
            try:
                msg = incoming.get(timeout=.07)
            except queue.Empty:
                msg = {}
            if isinstance(msg, Exception):
                raise msg
            if deferred is not None:
                # The child result can be queued immediately after the parent ends.
                # Drain only existing reports, never authorize new work or replay the turn.
                if msg and "id" not in msg and (msg.get("params") or {}).get("threadId") != session.thread:
                    session.event(msg)
                if msg is None or time.monotonic() - ended >= .65 or not awaiting_children():
                    return deferred
                continue
            if msg is None or (ended is not None and time.monotonic() - ended > 4):
                if session.end:
                    # An ambiguous final addition is marked explicitly by Chat._work.
                    if provider == "codex":
                        session.steer_id = None
                    return session.result()
                raise providers.ProviderError("failed")
            if msg:
                last = time.monotonic()
                result = session.event(msg)
                if result is not None:
                    if provider == "codex" and options.get("run_receipt") is not None and awaiting_children():
                        deferred, ended = result, last
                        options["run_receipt"]["checks"]["late_agent_check"] = True
                        continue
                    return result
                if session.end and ended is None:
                    ended = last
                elif not session.end:
                    ended = None
            if not cancel.is_set():
                session.offer()
        raise InterruptedError()
    finally:
        done.set()
        outgoing.put(None)
