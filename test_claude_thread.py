"""Native binding, recovery and scope tests. No provider or credentials."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
from types import SimpleNamespace
import re
import run_history
import providers


class ClaudeHistory(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch("sys.platform", "darwin"))
        self.enterContext(patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "", "PAMET_VKLADANI": "1",
                                              "CLAUDE_CODE_SKIP_PROMPT_HISTORY": ""}))
        self.ws = str(self.home / "Project folder")
        self.sid = str(uuid.uuid4())
        self.aid = str(uuid.uuid4())
        self.profile = "a" * 64
        self.path = self.home/".claude"/"projects"/re.sub("[^a-zA-Z0-9]", "-", self.ws)/(self.sid+".jsonl")
        self.path.parent.mkdir(parents=True)
        self.row = dict(type="assistant", sessionId=self.sid, uuid=self.aid, cwd=self.ws, isSidechain=False)
        self.path.write_text(json.dumps(self.row)+"\n"+'{"type":"cost-state"}\n')

    def test_persistence_respects_privacy_and_explicit_opt_out(self):
        opts = dict(machine="mac", workspace_id="default", permission="bypass")
        job = SimpleNamespace(provider="claude", options=opts, rid="desktop", image=b"png",
                              context_scope="local", record={"ui_only": True})
        flag = self.home/"claude-native-history"
        self.assertFalse(run_history.claude_enabled(self.home, job))
        for value in ("off", "", "unexpected"):
            flag.write_text(value)
            self.assertFalse(run_history.claude_enabled(self.home, job))
        flag.write_text("on\n")
        for change in (dict(account_id="other"), dict(permission="read-only"), dict(workflow="run"),
                       dict(workspace_id="other"), dict(permission="workspace-write")):
            job.options = opts | change
            self.assertTrue(run_history.claude_enabled(self.home, job))
        for change in (dict(without_memory=True), dict(workflow="plan"), dict(plan_from="old"),
                       dict(machine="pc"), dict(machine="server"), dict(persistent=False)):
            job.options = opts | change
            self.assertFalse(run_history.claude_enabled(self.home, job))
        job.options = opts
        for key in ("ambiguous", "scope_unavailable", "private"):
            job.record["ecosystem"] = {key: True}
            self.assertFalse(run_history.claude_enabled(self.home, job))
        job.record.pop("ecosystem")
        for env in (dict(PAMET_VKLADANI="0"), dict(CLAUDE_CODE_SKIP_PROMPT_HISTORY="1")):
            with patch.dict(os.environ, env):
                self.assertFalse(run_history.claude_enabled(self.home, job))
        for job.rid in ("schedule_x", "phone_x"):
            self.assertFalse(run_history.claude_enabled(self.home, job))
        job.rid = "normal"
        job.context_scope = "private"
        self.assertFalse(run_history.claude_enabled(self.home, job))
        job.context_scope = "local"
        with patch("sys.platform", "win32"):
            self.assertTrue(run_history.claude_enabled(self.home, job))
        if os.name != "nt":
            flag.symlink_to(flag.rename(self.home/"unsafe"))
            self.assertFalse(run_history.claude_enabled(self.home, job))

    def test_last_message(self):
        def digest():
            return run_history.claude_digest(self.ws, self.sid, self.aid, self.profile)
        self.assertTrue(digest())
        for change in (dict(cwd="/elsewhere"), dict(sessionId="other"), dict(uuid=None),
                       dict(isSidechain=True), dict(type="user")):
            self.path.write_text(json.dumps(self.row | change)+"\n")
            self.assertIsNone(digest())
        self.path.write_text('{"truncated"')
        self.assertIsNone(digest())
        self.path.rename(self.path.with_suffix(".missing"))
        self.assertIsNone(digest())

    def test_windows_file_requires_trusted_local_path_and_matching_owner(self):
        import win_provider
        info = self.path.lstat()
        with patch.object(os, "name", "nt"), patch.object(win_provider, "_win32") as win, \
                patch.object(win_provider, "trusted_file", return_value=True) as trusted:
            win.return_value.owner_sid.return_value = win.return_value.user_sid.return_value = "owner"
            self.assertTrue(run_history._claude_file(self.path, info))
            win.return_value.owner_sid.return_value = "stranger"
            self.assertFalse(run_history._claude_file(self.path, info))
            win.return_value.owner_sid.return_value = "owner"
            trusted.return_value = False
            self.assertFalse(run_history._claude_file(self.path, info))

    def test_check_after_login_before_delivery(self):
        state = dict(claude=self.sid, resume=self.sid, last=self.aid,
                     expected=run_history.claude_digest(self.ws, self.sid, self.aid, self.profile))
        def options():
            return dict(claude_thread=state.copy(), workspace=self.ws, history_for_start=self.fail)
        with patch("provider_setup.account_probe",return_value=dict(state="local",identity=self.profile)) as probe:
            clean = options()
            self.assertEqual(run_history.validate_claude(clean, [("old", "reply")]), [])
            self.assertEqual(clean["claude_thread"]["resume"], self.sid)
            for original in (False, True):
                probe.return_value["identity"] = self.profile if original else "b"*64
                if original:
                    with self.path.open("a") as f:
                        f.write('{"type":"attachment"}\n')
                with self.assertRaises(providers.ProviderError) as err:
                    run_history.validate_claude(options(), [])
                self.assertEqual(err.exception.reason, "history")
            probe.side_effect = ValueError()
            with self.assertRaises(providers.ProviderError):
                run_history.validate_claude(options(), [])
            lost = dict(claude_thread={"claude": self.sid})
            self.assertEqual(run_history.validate_claude(lost, [("old", "reply")]), [])
            self.assertFalse(lost["claude_thread"])
