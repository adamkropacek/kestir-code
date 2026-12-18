"""Only synthetic local provider events and isolated folders, no model or external requests."""
from collections import deque
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import events
import extensions
import live_run
import mobile
import providers


class WorkingFiles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home / "Project"
        (self.project / "src").mkdir(parents=True)
        for name in ("README.md", "src/a.py", "src/b.py", "src/theme.css", "src/.env", "src/token.csv"):
            (self.project / name).write_text("never returned")
        self.enterContext(patch.object(events, "_ACTIONS", deque(maxlen=150)))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "Workspace"))
        self.server = self.enterContext(core.make_server(state_dir=self.home / "state", provider=lambda *a, **k: "",
                                                         port=0, capability="synthetic"))
        self.chat = self.server.chat
        self.wid = self.chat.register_workspace(self.project)["id"]
        with self.chat.lock, self.chat.db:
            for cid in ("chat", "other"):
                self.chat.db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES (?,?,'codex',1)", (cid,cid))
            for rid, cid, machine in (("local", "chat", "mac"), ("remote", "chat", "pc"), ("second", "other", "mac")):
                options = json.dumps(dict(workspace_id=self.wid, machine=machine))
                self.chat.db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,options)
                                     VALUES (?,?,X'00','',0,1,'running',?)""", (rid,cid,options))
        self.opts = {"chat_id": "chat", "request_id": "local"}
        self.body = dict(chat_id="chat", workspace_id=self.wid)

    def files(self, **args):
        return extensions.route(self.server, "POST", "/api/working-files", self.body | args)["files"]

    def claude(self, file, key, name="Read", **scope):
        data = {"command":file} if name == "Bash" else {"file_path":file}
        events.progress(self.opts | scope, {"type":"assistant", "message":{"content":[
            dict(type="tool_use", name=name, id=key, input=data)]}})

    def done(self, key, error=False):
        events.progress(self.opts, {"type":"user", "message":{"content":[
            dict(type="tool_result", tool_use_id=key, is_error=error, content="src/b.py")]}})

    def test_reads_edits_completions_deduplication_and_scope(self):
        self.claude("src/a.py", "a")
        self.assertEqual(self.files(), [dict(path="src/a.py", operation="Read", running=True)])
        self.done("a")
        self.claude("src/a.py", "b", "Edit")
        self.done("b")
        self.claude("head -n 2 README.md", "c", "Bash")
        self.done("c")
        changes = [dict(kind={"type":"update"}, path="src/theme.css"), dict(kind={"type":"delete"}, path="src/b.py")]
        events.progress(self.opts, {"type":"item.completed", "item":live_run._tool(
            dict(type="fileChange", id="patch", status="completed", changes=changes))})
        read = dict(type="commandExecution", id="read", commandActions=[
            dict(type="read", path=str(self.project/"src/b.py")), dict(type="search", path="src/.env")])
        events.progress(self.opts, dict(type="item.started", item=live_run._tool(read)))
        self.assertEqual(self.files(), [
            dict(path="src/b.py", operation="Read", running=True),
            dict(path="src/theme.css", operation="Edit", running=False),
            dict(path="README.md", operation="Read", running=False),
            dict(path="src/a.py", operation="Edit", running=False)])
        events.progress(self.opts, dict(type="item.completed", item=live_run._tool(dict(read, status="failed"))))
        self.assertNotIn("src/b.py", repr(self.files()))
        self.assertNotIn("src/a.py", repr(events.activity()))
        self.assertNotIn("src/a.py", repr(events.read("local")))
        self.assertEqual(self.files(chat_id="other"), [])
        self.assertEqual(self.files(workspace_id="default"), [])
        other = self.home / "Other"
        (other/"src").mkdir(parents=True)
        (other/"src/a.py").write_text("unrelated")
        self.assertEqual(self.files(workspace_id=self.chat.register_workspace(other)["id"]), [])
        events.forget_chat("chat", ["local"])
        self.assertEqual(self.files(), [])

    def test_target_checks_and_unrelated_events(self):
        (self.home/"outside.txt").write_text("outside")
        (self.project/"link.txt").symlink_to(self.home/"outside.txt")
        (self.project/"alias.py").hardlink_to(self.home/"outside.txt")
        for i, bad in enumerate(("src/.env", "src/token.csv", "../outside.txt", str(self.home/"outside.txt"),
                                 "link.txt", "alias.py", "missing.txt", "src", "src/*.py", 42, {})):
            self.claude(bad, str(i))
        self.claude("src/a.py", "failed", "Edit")
        self.done("failed", error=True)
        for i, cmd in enumerate(("echo README.md", "cat src/a.py && echo test", "cat .env", "rg README.md")):
            self.claude(cmd, "shell"+str(i), "Bash")
        self.claude("src/a.py", "remote", request_id="remote")
        self.claude("src/a.py", "no_turn", request_id="missing")
        self.claude("src/a.py", "other", request_id="second")
        self.claude("src/b.py", "hidden", request_id="second", chat_id="other")
        self.assertEqual(self.files(), [])
        self.claude("README.md", "remaining")
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE turns SET status='stopped' WHERE request_id='local'")
        self.assertEqual(self.files(), [])
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("UPDATE chats SET archived=1 WHERE id='other'")
        with self.assertRaises(core.Problem):
            self.files(chat_id="other")

    def test_no_phone_or_untrusted_paths(self):
        for endpoint in ("/api/working-files", "/api/explorer-status"):
            with self.assertRaises(core.Problem) as failure:
                mobile.chat_route(self.chat, endpoint, self.body)
            self.assertEqual(failure.exception.status, 404)
            with patch.object(self.server, "capability", None), self.assertRaises(core.Problem) as failure:
                extensions.route(self.server, "POST", endpoint, self.body)
            self.assertEqual(failure.exception.status, 403)
        for body in (dict(path="README.md"), dict(chat_id=[]), dict(workspace_id="missing"), dict(chat_id="missing")):
            with self.assertRaises(core.Problem):
                self.files(**body)
