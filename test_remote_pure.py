"""Simulate native sessions using only temporary files and local pipes."""
import base64
import gzip
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core
import pc
import providers
import server_host as host
import server_worker as worker
from test_server_host import MESSAGE, ONLINE, fixture


CODEX = "019308fd-8549-7ee1-b9e3-48ca24edab42"
TEXT = "   Exact input\n\nSecond line\n"
FAKE = r"""
from datetime import datetime
import json, os, re, sys
from pathlib import Path
cwd = Path.cwd()
args = sys.argv
body = sys.stdin.buffer.read()
if 'exec' in args:
    assert body.decode() == TEXT
    assert args[args.index('--sandbox') + 1] == 'read-only'
    assert '--ignore-user-config' in args and args.count('features.hooks=false') == 1
    assert '--ephemeral' not in args and '--json' in args
    sid = CODEX
    day = datetime.fromtimestamp(int(sid.replace('-', '')[:12], 16) / 1000)
    transcript = cwd / '.codex/sessions' / day.strftime('%Y/%m/%d') / ('rollout-fake-' + sid + '.jsonl')
    if transcript.exists():
        assert args[args.index('resume') + 1] == sid
    else:
        assert 'resume' not in args
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps(dict(type='session_meta', payload=dict(cwd=str(cwd), id=sid))) + '\n')
    with transcript.open('a') as f:
        print(json.dumps(dict(type='event_msg', payload=dict(type='task_complete'))), file=f)
    print(json.dumps(dict(type='thread.started', thread_id=sid)))
    print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text='OK'))))
    print(json.dumps(dict(type='turn.completed')))
else:
    assert json.loads(body)['message']['content'] == [dict(type='text', text=TEXT)]
    assert '--no-session-persistence' not in args and 'dontAsk' in args
    assert '--strict-mcp-config' in args and '--disable-slash-commands' in args
    assert json.loads(args[args.index('--settings') + 1])['disableAllHooks']
    key = '--resume' if '--resume' in args else '--session-id'
    sid = args[args.index(key)+1]
    transcript = cwd / '.claude/projects' / re.sub('[^a-zA-Z0-9]', '-', str(cwd)) / (sid + '.jsonl')
    assert transcript.exists() == (key == '--resume')
    transcript.parent.mkdir(parents=True, exist_ok=True)
    with transcript.open('a') as f:
        print(json.dumps(dict(type='assistant', sessionId=sid, cwd=str(cwd))), file=f)
    print(json.dumps(dict(type='system', subtype='init', session_id=sid)))
    print(json.dumps(dict(type='result', subtype='success', result='OK', session_id=sid)))
"""


class RemoteTurns(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(host, "REMOTES", {
            "server": {"host": "server.example.invalid", "user": "tester"},
            "pc": {"host": "pc.example.invalid", "user": "tester"},
        }))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE turns(seq INTEGER PRIMARY KEY,request_id,chat_id,options,status,
                         turn_provider,run_record,context_scope,started_at)""")
        self.machine = "server"
        self.path = str(self.home)

    def options(self, rid, name="codex", client="local", revision="fixed", **extra):
        opts = {"machine": self.machine, self.machine + "_workspace": self.path,
                "permission": "read-only", "model": "", **extra}
        job = SimpleNamespace(cid="chat", rid=rid, provider=name, options=opts, context_scope=client,
                              record={"events": 0, "checks": {}})
        self.db.execute("INSERT INTO turns VALUES(NULL,?,?,?,?,?,?,?,1)",
                        (rid, job.cid, json.dumps(opts), "running", name, "{}", client))
        state = host.thread_for(self.db, job, self.path, revision)
        return dict(opts, ui_only=True, request_id=rid, chat_id=job.cid, run_receipt=job.record,
                    remote_thread=state, workspace=self.path)

    def finish(self, opts, status="done"):
        self.db.execute("UPDATE turns SET status=?,run_record=? WHERE request_id=?",
                        (status, json.dumps(opts["run_receipt"]), opts["request_id"]))

    def send(self, opts, name="codex"):
        mod = pc if self.machine == "pc" else host
        return mod.run(name, TEXT, [("FOREIGN", "SECRET")], None, threading.Event(),
                       options=dict(opts, shared_context="PRIVATE", ecosystem_rules="PRIVATE",
                                    native_thread={"resume": "LOCAL"}, reference_data="PRIVATE"))

    def local_pipe(self):
        command = fixture(f"CODEX={CODEX!r}\nTEXT={TEXT!r}\n" + FAKE)
        command[-1] = command[-1].replace("HOME = Path.home()", f"HOME = Path({self.path!r})")
        self.enterContext(patch.object(host, "_command", return_value=command))

    def test_native_roundtrip_and_external_change(self):
        self.local_pipe()
        for name in ("codex", "claude"):
            with self.subTest(name=name):
                first = self.options(name, name)
                self.assertEqual(self.send(first, name), "OK")
                self.finish(first)
                binding = first["run_receipt"]["remote_native"]
                self.assertNotIn(self.path, repr(binding))
                repeat = self.options(name + "2", name)
                self.assertEqual(repeat["remote_thread"].sid, binding["id"])
                self.assertEqual(self.send(repeat, name), "OK")
                self.finish(repeat)
                self.assertNotEqual(binding["digest"], repeat["run_receipt"]["remote_native"]["digest"])
                path, = self.home.rglob("*" + binding["id"] + ".jsonl")
                with path.open("ab") as stream:
                    stream.write(b'{"changed":true}\n')
                changed = self.options(name + "3", name)
                with self.assertRaisesRegex(host.ServerError, "Nothing was sent"):
                    self.send(changed, name)
                self.finish(changed, "error")

    def test_missing_proof_prevents_launch_but_legacy_is_marked(self):
        first = self.options("one")
        self.finish(first)
        with patch.object(host, "_invoke") as launch, self.assertRaisesRegex(host.ServerError, "Nothing was sent"):
            self.send(self.options("two"))
        launch.assert_not_called()
        self.db.execute("UPDATE turns SET run_record='{}'")
        fresh = self.options("legacy")
        self.assertEqual(fresh["run_receipt"]["continuity"], "legacy")
        self.assertFalse(fresh["remote_thread"].sid)

    def test_chat_restart_retains_only_the_internal_binding(self):
        self.local_pipe()
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "Local"))
        cid = None
        for rid, mode in (("initial", "new"), ("repeat", "resumed")):
            chat = core.Chat(self.home / "db", core.native_provider)
            try:
                chat.server_info = ONLINE
                message = dict(MESSAGE, text=TEXT, request_id=rid, server_workspace=self.path, chat_id=cid)
                cid = chat.submit(message)["chat_id"]
                with chat.lock:
                    self.assertTrue(chat.lock.wait_for(lambda: not chat.busy(), timeout=5))
                turn = chat.detail(cid)["messages"][-1]
                self.assertEqual(turn["status"], "done", turn.get("error"))
                self.assertEqual(turn["run_info"]["history_mode"], mode)
                self.assertNotIn("remote_native", turn["run_info"])
                self.assertNotIn(CODEX, json.dumps(turn))
            finally:
                chat.close()

    def test_phone_and_explicit_private_mode_do_not_add_guidance(self):
        for name in ("claude", "codex"):
            args, data, _ = host.remote_request("pc", name, TEXT, [("old", "private")], None,
                    dict(request_id="phone_example", permission="bypass", without_memory=True))
            if name == "codex":
                self.assertEqual(data, TEXT.encode())
                self.assertIn("--ephemeral", args)
                self.assertIn("features.memories=false", args)
            else:
                self.assertEqual(json.loads(data)["message"]["content"], [dict(type="text", text=TEXT)])
                self.assertIn("--no-session-persistence", args)
                settings = json.loads(args[args.index("--settings") + 1])
                self.assertFalse(settings["autoMemoryEnabled"])
                self.assertTrue(settings["disableAllHooks"])

    def test_mismatched_event_never_authorizes_another_turn(self):
        first = self.options("one")
        first["run_receipt"]["remote_native"] = dict(id=CODEX, binding=first["remote_thread"].binding("one"),
                                                     digest="f" * 64)
        self.finish(first)
        second = self.options("two")
        def fake(payload, cancel, options):
            options["on_remote_event"](dict(type="thread.started", thread_id=CODEX[:-1] + "3"))
            options["on_remote_event"](dict(type="turn.completed"))
            return "OK"
        with patch.object(host, "_invoke", side_effect=fake) as send, patch.object(host, "_query") as check:
            with self.assertRaisesRegex(host.ServerError, "did not confirm"):
                self.send(second)
            send.assert_called_once()
            check.assert_not_called()
        self.assertNotIn("remote_native", second["run_receipt"])

    def test_guarded_model_switch_and_private_boundary(self):
        one = self.options("one")
        one["run_receipt"]["remote_native"] = dict(id=CODEX, binding=one["remote_thread"].binding("one"),
                                                    digest="a" * 64)
        self.finish(one)
        other = self.options("other", model="codex-other")
        self.assertFalse(other["remote_thread"].sid)
        self.finish(other)
        back = self.options("back")
        self.assertEqual(back["remote_thread"].sid, CODEX)
        self.finish(back, "error")
        self.assertTrue(self.options("changed", revision="other")["remote_thread"].blocked)
        for key, params in (("client", dict(client="other")), ("private", dict(without_memory=True)),
                            ("access", dict(permission="workspace-write")), ("folder", dict(server_workspace="/srv"))):
            other = self.options(key, **params)
            self.finish(other)
            returned = self.options("after-" + key)
            self.assertFalse(returned["remote_thread"].sid)
            self.assertIn(returned["run_receipt"]["continuity"], ("legacy", "boundary"))
            self.finish(returned, "error")

    def test_windows_packet_resume_and_disconnect(self):
        self.machine, self.path = "pc", r"C:\Test"
        for name in ("codex", "claude"):
            def fake(payload, cancel, options):
                header, body, _, end = payload.splitlines()
                packet = json.loads(header)
                args = packet["args"]
                self.assertEqual(end, b"END")
                self.assertNotIn(b"PRIVATE", payload)
                observe = options["on_remote_event"]
                if name == "codex":
                    self.assertEqual(base64.b64decode(body).decode(), TEXT)
                    self.assertIn("--sandbox read-only", args)
                    self.assertNotIn("--ephemeral", args)
                    observe(dict(type="thread.started", thread_id=CODEX))
                    observe(dict(type="turn.completed"))
                    return "OK"
                self.assertEqual(json.loads(base64.b64decode(body))["message"]["content"],
                                 [dict(type="text", text=TEXT)])
                self.assertNotIn("--no-session-persistence", args)
                sid = args.split()[-1]
                observe(dict(type="system", subtype="init", session_id=sid))
                event = dict(type="result", subtype="success", result="OK", session_id=sid)
                observe(event)
                return json.dumps(event)

            with patch.object(pc, "_invoke", side_effect=fake) as invoke, \
                    patch.object(pc, "_query", side_effect=["b" * 64, pc.PCError("offline")]):
                first = self.options(name, name)
                self.assertEqual(self.send(first, name), "OK")
                self.finish(first)
                second = self.options(name + "2", name)
                self.assertEqual(self.send(second, name), "OK")
                header = json.loads(invoke.call_args.args[0].splitlines()[0])
                self.assertEqual(header["expected"], "b" * 64)
                self.assertIn("resume " + first["run_receipt"]["remote_native"]["id"], header["args"])
                self.assertEqual(second["run_receipt"]["continuity"], "unverified")
                self.finish(second)
                with self.assertRaisesRegex(pc.PCError, "Nothing was sent"):
                    self.send(self.options(name + "3", name), name)
                self.assertEqual(invoke.call_count, 2)

    def test_reject_injected_or_rebound_identifier_before_ssh(self):
        opts = self.options("one")
        with patch.object(host, "_invoke") as launch:
            for override in (dict(remote_thread={"sid": CODEX}), dict(chat_id="other"), dict(private_turn=True),
                             dict(permission="bypass"), dict(workspace="/srv"), dict(model="other")):
                with self.assertRaises(host.ServerError):
                    self.send(dict(opts, **override))
            launch.assert_not_called()
        for bad in ("--last", "../" + CODEX, CODEX + "\n", None):
            self.assertFalse(worker.valid_session("codex", bad))

    def test_pc_script_size_and_preflight_order(self):
        for script in (pc._RUN, pc._DIGEST):
            self.assertLess(len(pc._command(script)[-1]), 8000)
        cmd = pc._command(pc._RUN)[-1]
        encoded = re.search(r"FromBase64String\('([^']+)'\)", cmd)[1]
        inner = base64.b64decode(encoded).decode()
        packed = re.search(r"FromBase64String\('([^']+)'\)", inner)[1]
        self.assertEqual(gzip.decompress(base64.b64decode(packed)).decode(), pc._RUN)
        self.assertLess(pc._RUN.index("KESTIR_INVALID_HISTORY"), pc._RUN.index("$p.Start()"))


if __name__ == "__main__":
    unittest.main()
