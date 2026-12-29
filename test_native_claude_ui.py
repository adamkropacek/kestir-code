"""Desktop to CLI over real pipes. A disposable Python process stands in for Claude."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import core
import live_run
import providers
from test_core import PNG


CLI = r'''
import json, os, re, sys, uuid
from pathlib import Path
home = Path(__file__).parent
assert Path.home() == home
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print(json.dumps(dict(loggedIn=True, authMethod="claude.ai", subscriptionType="pro",
                          email=(home/"account").read_text(), orgId="org")))
    sys.exit(0)

prompt = json.loads(sys.stdin.readline())
cwd = os.getcwd()
profile = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home/".claude")
persist = "--no-session-persistence" not in args
resume = "--resume" in args
sid = args[args.index("--resume" if resume else "--session-id")+1] if persist else str(uuid.uuid4())
aid = str(uuid.uuid4())
path = profile/"projects"/re.sub("[^a-zA-Z0-9]", "-", cwd)/(sid+".jsonl")
with (home/"calls").open("a") as out:
    print(json.dumps(dict(args=args, content=prompt["message"]["content"], sid=sid, path=str(path),
                          private=os.getenv("PAMET_VKLADANI"), resolved=os.getenv("KESTIR_RULES_RESOLVED"))), file=out)
if persist:
    assert path.exists() == resume
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:
        for role, key in [("user", prompt["uuid"]), ("assistant", aid)]:
            print(json.dumps(dict(type=role, uuid=key, cwd=cwd, isSidechain=False, sessionId=sid)), file=out)
print(json.dumps(dict(type="system", subtype="init", session_id=sid, cwd=cwd)))
print(json.dumps(dict(type="assistant", uuid=aid, session_id=sid,
                      message={"role":"assistant", "content":[{"type":"text", "text":"reply"}]})))
print(json.dumps(dict(type="result", subtype="success", result="reply", session_id=sid)), flush=True)
'''


@unittest.skipIf(os.name == "nt", "Disposable POSIX command")
class NativeClaudeUI(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home/"state"
        self.ws = self.root/"Workspace"
        self.ws.mkdir(parents=True)
        (self.root/"claude-native-history").write_text("on")
        (self.ws/"AGENTS.md").write_text("RULE_MARKER")
        (self.home/"account").write_text("one@example.test")
        script = self.home/"fake.py"
        script.write_text(CLI)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, CLAUDE_CONFIG_DIR="", PAMET_VKLADANI="1",
                                     CLAUDE_CODE_SKIP_PROMPT_HISTORY=""))
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(providers, "WORKSPACE", self.ws))
        self.enterContext(patch.object(providers, "cli_command", return_value=[sys.executable, "-IB", str(script)]))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.chat = core.Chat(self.root, providers.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.cid = None

    def send(self, rid, *, expect="done", **fields):
        data = dict(provider="claude", request_id=rid, text=rid, chat_id=self.cid, permission="bypass")
        self.cid = self.chat.submit(data | fields)["chat_id"]
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))
        message = self.chat.detail(self.cid)["messages"][-1]
        self.assertEqual(message["status"], expect, message.get("error"))
        return message

    def calls(self):
        return [json.loads(line) for line in (self.home/"calls").read_text().splitlines()]

    def test_empty_result_uses_only_verified_end_turn_text(self):
        script = CLI.replace('"role":"assistant",','"role":"assistant","stop_reason":"end_turn",')
        script = script.replace('result="reply"', 'result=""')
        (self.home/"fake.py").write_text(script)
        self.assertEqual(self.send("one")["reply"],"reply")
        self.assertEqual(len(self.calls()),1)

    def test_image_restart_and_desktop_resume(self):
        self.send("start", image=PNG)
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.send("next")
        self.send("third", image=PNG)
        first, second, third = self.calls()
        self.assertEqual(first["sid"], second["sid"])
        self.assertEqual(first["sid"], third["sid"])
        self.assertIn("--session-id", first["args"])
        for call in (second, third):
            self.assertIn("--resume", call["args"])
        for call in (first, second, third):
            self.assertNotIn("--append-system-prompt-file", call["args"])
            self.assertNotIn("--no-session-persistence", call["args"])
            self.assertIsNone(call["resolved"])
        self.assertEqual(second["content"], [{"type":"text", "text":"next"}])
        for call, text in ((first, "start"), (third, "third")):
            self.assertEqual(call["content"], [{"type":"text", "text":text}, {"type":"image",
                "source":{"type":"base64", "media_type":"image/png", "data":PNG.split(",")[1]}}])

    def test_phone_is_temporary_even_with_desktop_history_enabled(self):
        self.send("one")
        self.send("phone_next")
        self.send("three")
        desktop, phone, after = self.calls()
        self.assertIn("--no-session-persistence", phone["args"])
        self.assertNotIn("--resume", phone["args"])
        self.assertEqual(phone["content"], [{"type":"text", "text":"phone_next"}])
        self.assertNotEqual(desktop["sid"], after["sid"])

    def test_changed_history_blocks_retries_until_repaired(self):
        self.send("one")
        path = Path(self.calls()[0]["path"])
        original = path.read_bytes()
        path.write_bytes(original + b'{"type":"attachment"}\n')
        for rid in ("two", "three"):
            message = self.send(rid, expect="error")
            self.assertEqual(message["error"], providers.ProviderError.messages["history"])
            self.assertEqual(len(self.calls()), 1)
        path.write_bytes(original)
        self.send("four")
        self.assertIn("--resume", self.calls()[-1]["args"])
        self.assertEqual(len(self.calls()), 2)

    def test_account_changed_outside_app_fails_before_delivery(self):
        self.send("one")
        (self.home/"account").write_text("two@example.test")
        self.send("two", expect="error")
        self.assertEqual(len(self.calls()), 1)

    def test_missing_binding_blocks_retries_across_restart(self):
        self.send("one")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("DELETE FROM claude_threads WHERE chat_id=?", (self.cid,))
        self.send("two", expect="error")
        self.chat.close()
        self.chat = core.Chat(self.root, providers.native_provider)
        self.send("three", expect="error")
        self.assertEqual(len(self.calls()), 1)

    def test_changed_client_scope_or_account_generation_starts_clean(self):
        self.send("one")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET context_scope='other' WHERE request_id='one'")
        self.send("two")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE provider_accounts SET changed=changed+1 WHERE id='claude'")
        self.send("three")
        self.assertEqual(len({call["sid"] for call in self.calls()}), 3)
        for rid, call in zip(("one", "two", "three"), self.calls()):
            self.assertEqual(call["content"], [{"type":"text", "text":rid}])

    def test_profile_workspace_permissions_and_legacy_do_not_cross(self):
        self.send("first")
        aid = "b" * 32
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("INSERT INTO provider_accounts(id,provider,name) VALUES(?,'claude','Two')", (aid,))
        self.chat.accounts.change(dict(action="select", id=aid))
        self.send("other")
        self.send("again")
        self.send("readonly", permission="read-only")
        folder = self.home/"Another project"
        folder.mkdir()
        self.send("folder", permission="read-only", workspace_id=self.chat.register_workspace(folder)["id"])
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET run_record='{}' WHERE request_id='folder'")
        self.send("legacy", permission="read-only")
        first, other, again, readonly, folder, legacy = self.calls()
        self.assertTrue(Path(other["path"]).is_relative_to(self.root/"Profiles"/aid))
        self.assertEqual(other["sid"], again["sid"])
        self.assertEqual(len({first["sid"], other["sid"], readonly["sid"], folder["sid"], legacy["sid"]}), 5)
        for call, text in ((other,"other"), (readonly,"readonly"), (folder,"folder"), (legacy,"legacy")):
            self.assertEqual(call["content"], [{"type":"text", "text":text}])

    def test_no_memory_and_disabled_storage(self):
        self.send("first")
        self.send("private", text="/private Keep this private")
        self.send("after")
        (self.root/"claude-native-history").write_text("off")
        self.send("disabled")
        first, private, after, disabled = self.calls()
        for call in (private, disabled):
            self.assertIn("--no-session-persistence", call["args"])
            self.assertNotIn("--resume", call["args"])
            self.assertFalse(Path(call["path"]).exists())
        self.assertEqual(private["private"], "0")
        self.assertIn('{"disableAllHooks":true,"autoMemoryEnabled":false}', private["args"])
        self.assertNotEqual(first["sid"], after["sid"])
        self.assertEqual(after["content"], [{"type":"text", "text":"after"}])


class ClaudeStream(unittest.TestCase):
    def session(self):
        self.sent = []
        self.state = {"claude": "session", "last": "old"}
        opts = dict(request_id="phone_test", workspace="/project", live_input=object(), claude_thread=self.state)
        self.enterContext(patch("events.progress"))
        return live_run.Claude(self.sent.append, '{"type":"user"}', opts)

    def test_phone_cannot_trigger_desktop_permission_dialog_or_accept_followups(self):
        session = self.session()
        session.event(dict(type="system", subtype="init", session_id="session"))
        for name in ("Bash", "Write", "AskUserQuestion", "ExitPlanMode"):
            session.event(dict(type="control_request", request_id="q",
                               request=dict(subtype="can_use_tool", tool_name=name, input={})))
            self.assertEqual(self.sent[-1]["response"]["response"]["behavior"], "deny")
        session.offer()

    def test_foreign_init_wrong_result_and_old_replay_do_not_bind(self):
        for change in (dict(session_id="other"), dict(cwd="/elsewhere")):
            session = self.session()
            with self.assertRaises(providers.ProviderError):
                session.event(dict(type="system", subtype="init", session_id="session") | change)
        for key, sid in (("current", "foreign"), ("old", "session")):
            session = self.session()
            session.event(dict(type="system", subtype="init", session_id="session"))
            session.event(dict(type="assistant", uuid=key, session_id="session"))
            with self.assertRaises(providers.ProviderError):
                session.event(dict(type="result", subtype="success", session_id=sid, result="OK"))
            self.assertNotIn("confirmed", self.state)
