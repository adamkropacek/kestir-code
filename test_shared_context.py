"""Native messages and retired sharing settings. No CLI, network or live chat data."""
from http.client import HTTPMessage
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

import core
import ecosystem
import model_api
import providers


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


class AutomaticContext(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "state"
        self.ws = self.root / "Workspace"
        self.ws.mkdir(parents=True)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME":"", "CLAUDE_CONFIG_DIR":"", "PAMET_VKLADANI":"1"}))
        self.enterContext(patch.object(providers, "WORKSPACE", self.ws))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch.dict(os.environ, {"CLAUDE_CODE_SKIP_PROMPT_HISTORY": ""}))
        self.enterContext(patch("provider_setup.account_probe", return_value=dict(state="local", identity="f"*64)))
        self.enterContext(patch.object(providers, "_command", side_effect=lambda name: [name]))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.payloads = {}
        self.chat = core.Chat(self.root, providers.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.calls = []
        self.ready, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        self.folder = self.home / ".claude/projects" / re.sub("[^a-zA-Z0-9]", "-", str(self.ws)) / "memory"

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        state = options.get("native_thread") or options.get("claude_thread", {})
        rid = options["request_id"]
        self.payloads[rid] = payload
        self.calls.append((rid, state.get("resume"), options.get("ecosystem_rules"), options.get("role_history"),
                           options.get("reference_data"), options.get("private_turn")))
        if rid == "hold":
            self.input = options["live_input"]
            self.ready.set()
            self.release.wait(5)
        if state.get("claude"):
            sid, previous = state["claude"], str(uuid.uuid4())
            transcript = self.home/".claude/projects"/re.sub("[^a-zA-Z0-9]", "-", str(cwd))/(sid+".jsonl")
            transcript.parent.mkdir(parents=True, exist_ok=True)
            with transcript.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(type="assistant", sessionId=sid, uuid=previous,
                                             cwd=str(cwd), isSidechain=False))+"\n")
            state["confirmed"] = sid, previous
        elif state:
            state["confirmed"] = state.get("resume", "thread-" + rid), rid
        if provider == "claude" and not options.get("live_input"):
            return json.dumps(dict(type="result", subtype="success", result="Reply " + rid))
        return "Reply " + rid

    def wait(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))

    def send(self, rid, cid=None, wait=True, status="done", **extra):
        data = dict(provider="codex", text=rid, permission="bypass", chat_id=cid, request_id=rid)
        cid = self.chat.submit(data | extra)["chat_id"]
        if wait:
            self.wait()
            last = self.chat.detail(cid)["messages"][-1]
            self.assertEqual(last["status"], status, last.get("error"))
        return cid

    def test_restart_and_rule_changes_keep_the_native_thread(self):
        cid = self.send("first")
        self.assertFalse(self.chat.db.execute("SELECT 1 FROM sqlite_master WHERE name='shared_context'").fetchone())
        write(self.home/".codex/AGENTS.md", "Identical")
        write(self.home/".claude/CLAUDE.md", "Identical")
        a = write(self.ws/"AGENTS.md", "Native")
        c = write(self.ws/"CLAUDE.md", "Different")
        self.send("new", cid)
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.send("same", cid)
        write(a, "New native")
        write(c, "New other")
        self.send("change", cid)
        for rid, resume, rules, history, references, private in self.calls[1:]:
            self.assertEqual(resume, "thread-first")
            self.assertEqual(self.payloads[rid], (rid, None))
            self.assertFalse(rules or history or references or private)
        raw = str([tuple(row) for row in self.chat.db.execute("SELECT text,options,run_record FROM turns")])
        self.assertNotIn("Different", raw)
        self.assertNotIn(str(self.home), raw)
        self.send("other")
        self.assertIsNone(self.calls[-1][1])

    def test_file_changes_do_not_trigger_lookup_and_folder_changes_isolate(self):
        p = write(self.folder/"orchid.md", "Original reference")
        write(self.ws/"notes/orchid.md", "Guide reference")
        write(self.ws/".agents/skills/orchid/SKILL.md", "Skill reference")
        original_read = Path.read_text
        def guard(path, *args, **kwargs):
            if path == p or path == self.ws / "notes/orchid.md":
                raise AssertionError("Unexpected note lookup")
            return original_read(path, *args, **kwargs)
        with patch.object(Path, "read_text", guard):
            cid = self.send("first", text="Orchid")
            write(p, "Changed reference")
            self.send("two", cid, text="Orchid and Cedar")
            self.assertEqual(self.calls[-1][1], "thread-first")
            self.assertFalse(self.calls[-1][5])
            self.assertNotIn("Changed reference", str(self.chat.detail(cid)))
            other = self.home / "Cedar"
            other.mkdir()
            self.send("three", cid, text="Orchid", workspace_id=self.chat.register_workspace(other)["id"])
            self.assertIsNone(self.calls[-1][1])
            self.assertEqual(self.payloads["three"], ("Orchid", None))
        for call in self.calls:
            self.assertFalse(any(call[2:5]))

    def test_only_explicit_private_command_affects_memory(self):
        cid = self.send("start", text="Orchid")
        for i, t in enumerate(["Continue without memory", "Proceed without memory", "Memo\u0301ry",
                               "no memory", "explain /private", "/privateer", "  /private example"]):
            rid = "ordinary" + str(i)
            self.send(rid, cid, text=t)
            self.assertEqual(self.payloads[rid], (t, None))
            self.assertEqual(self.calls[-1][1], "thread-start")
            self.assertFalse(self.calls[-1][5])
        with self.assertRaises(core.Problem) as denied:
            self.send("empty", cid, text="/private")
        self.assertEqual(denied.exception.status, 400)
        self.send("quiet", cid, text="/private   Orchid\n")
        self.assertEqual(self.payloads["quiet"], ("  Orchid\n", None))
        self.assertTrue(self.calls[-1][5])
        self.assertIsNone(self.calls[-1][1])
        self.send("recover", cid)
        self.assertFalse(self.calls[-1][5])
        self.assertIsNone(self.calls[-1][1])

    def test_file_change_cannot_modify_or_block_a_live_followup(self):
        doc = write(self.ws/"CLAUDE.md", "Initial")
        cid = self.send("hold", wait=False)
        self.assertTrue(self.ready.wait(3))
        self.send("queued", cid, wait=False, text="  Original\n")
        write(doc, "Updated")
        item = self.input.take()
        self.assertEqual((item.rid, item.text), ("queued", "  Original\n"))
        self.input.resolve(True)
        self.release.set()
        self.wait()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.chat.receipt("queued")["status"], "done")

    def test_restart_recovers_queued_opt_out_without_old_history(self):
        write(self.folder/"orchid.md", "Never pass this")
        cid = self.send("earlier", text="Orchid")
        with self.chat.lock:
            self.send("restore", cid, wait=False, text="/private Orchid")
            self.chat.interrupt(updating=True)
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.wait()
        self.assertEqual(self.chat.detail(cid)["messages"][-1]["status"], "done")
        self.assertEqual([row[0] for row in self.calls], ["earlier", "restore"])
        self.assertTrue(self.calls[-1][5])
        self.assertFalse(self.calls[-1][4])
        self.assertFalse(self.calls[-1][3])

    def test_declined_live_delivery_stays_runnable(self):
        write(self.ws/"CLAUDE.md", "Stable")
        cid = self.send("hold", wait=False)
        self.assertTrue(self.ready.wait(3))
        self.send("queued", cid, wait=False)
        self.assertEqual(self.input.take().rid, "queued")
        self.input.resolve(False)
        self.release.set()
        self.wait()
        self.assertEqual(len(self.calls), 2)

    def test_native_resume_does_not_depend_on_ui_transcript_size(self):
        write(self.ws/"CLAUDE.md", "Current rules")
        first = self.send("oldest")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET reply=? WHERE request_id='oldest'", ("x"*70000,))
        self.send("handoff", first)
        self.assertEqual(self.calls[-1][1], "thread-oldest")
        self.assertFalse(any(self.calls[-1][2:5]))
        self.assertEqual(self.payloads["handoff"], ("handoff", None))
        self.assertEqual(self.chat.db.execute("SELECT length(reply) FROM turns WHERE request_id='oldest'").fetchone()[0], 70000)

    def test_switch_and_return_never_replay_another_model(self):
        write(self.ws/"CLAUDE.md", "First rules")
        write(self.ws/"AGENTS.md", "Second rules")
        cid = self.send("codexfirst")
        self.send("claudesecond", cid, provider="claude", permission="read-only")
        self.send("codexthird", cid)
        self.assertEqual(json.loads(self.payloads["claudesecond"])["message"]["content"],
                         [dict(type="text", text="claudesecond")])
        self.assertEqual(self.payloads["codexthird"], ("codexthird", None))
        for call in self.calls:
            self.assertFalse(any(call[1:5]))

    def test_schedule_phone_and_plan_contain_only_the_user_text(self):
        write(self.ws/"CLAUDE.md", "Scoped rules")
        for rid in ("schedule_daily", "phone_followup", "plan"):
            self.send(rid, **({"workflow":"plan"} if rid=="plan" else {}))
            self.assertFalse(any(self.calls[-1][1:5]))
            payload = self.payloads[rid]
            self.assertEqual(payload[0] if isinstance(payload, tuple) else payload.decode(), rid)

    def test_invalid_source_does_not_block_delivery(self):
        path = write(self.ws/"CLAUDE.md", "bad\x00file")
        cid = self.send("one")
        write(path, "Fixed file")
        self.send("retry", cid)
        self.assertEqual(self.calls[-1][1], "thread-one")
        self.assertFalse(any(self.calls[-1][2:5]))

    def test_chat_does_not_read_archived_notes(self):
        for topic in ["orchid", "orchid-next", "other"]:
            write(self.folder/("handoffs/session_handoff_2026-01-01_"+topic+"_123.md"), topic+"-only")
        query = "load handoff orchid"
        self.send("load", text=query)
        self.assertEqual(self.payloads["load"], (query, None))
        self.assertFalse(self.calls[-1][4])

    def test_legacy_notes_preserved_but_never_attached(self):
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("CREATE TABLE shared_context(rules,external)")
            self.chat.db.execute("INSERT INTO shared_context VALUES('legacy private text',1)")
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.send("hello")
        self.assertNotIn("legacy private text", str(self.calls))
        self.assertEqual(self.chat.db.execute("SELECT rules FROM shared_context").fetchone()[0], "legacy private text")


class ConnectionAccess(unittest.TestCase):
    setUp = AutomaticContext.setUp
    invoke = AutomaticContext.invoke
    send = AutomaticContext.send
    wait = AutomaticContext.wait

    def route(self, body, cookie="desktop"):
        raw = json.dumps(body).encode()
        h = core.Handler.__new__(core.Handler)
        h.path, h.command = "/api/context-access", "POST"
        h.server = SimpleNamespace(server_port=8123, capability="desktop", chat=self.chat)
        h.headers, h.rfile = HTTPMessage(), BytesIO(raw)
        for name, value in (("Host", "127.0.0.1:8123"), ("Origin", "http://127.0.0.1:8123"),
                            ("X-Kestir", "1"), ("Cookie", "kestir="+cookie),
                            ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))):
            h.headers[name] = value
        return h.route()

    def test_legacy_consent_does_not_enable_export_or_new_grants(self):
        write(self.ws/"AGENTS.md", "First file")
        write(self.ws/"CLAUDE.md", "Second file")
        write(self.ws/"notes/orchid.md", "Reference file")
        scope = {"workspace_id":"default"}
        with self.assertRaises(core.Problem) as denied:
            self.route(scope, cookie="wrong")
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(self.route(scope)["entries"], [])
        self.chat.accounts.change(dict(action="add", name="Demo", provider="custom", protocol="chat",
                                       url="http://127.0.0.1:8080", key="", model="demo"))
        row = next(r for r in self.chat.accounts.rows() if r["provider"] == "custom")
        key = ecosystem.digest("api", "default", row["id"], row["model_id"], row["protocol"], row["url"])
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("INSERT INTO context_access VALUES (?,1,'old')", (key,))
        with self.assertRaises(core.Problem) as revoked:
            self.route(scope | dict(key=key, allow=True, revision="old"))
        self.assertEqual(revoked.exception.status, 409)
        other = self.home / "other"
        write(other/"AGENTS.md", "Other folder")
        with patch.object(model_api, "_post", return_value=(200, {}, b'{"choices":[{"message":{"content":"OK"}}]}')) as post:
            for i, wid in enumerate(("default", self.chat.register_workspace(other)["id"])):
                cid = self.send("api"+str(i), text="Orchid", provider="custom", model=row["model_id"],
                                workspace_id=wid, permission="read-only", effort="auto")
                self.assertEqual(json.loads(post.call_args.args[3]), dict(model="demo", messages=[
                    dict(role="user",content="Orchid")]))
                self.assertNotIn("First file", json.dumps(self.chat.detail(cid)))
