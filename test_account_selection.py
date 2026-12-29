"""One local submission, one explicitly selected profile, no account access."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import accounts
import core
import providers
import provider_setup


class AccountSelection(unittest.TestCase):
    def setUp(self):
        # These checks count the calls that answer a message, not the request that names the chat.
        self.enterContext(patch.object(core.Chat, "_name_later"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch.object(providers, "_command", side_effect=lambda name: [name]))
        self.login = self.enterContext(patch.object(provider_setup, "subscription_login", return_value=True))
        self.invoke = self.enterContext(patch.object(providers, "_invoke", return_value="OK"))
        self.chat = core.Chat(self.root, providers.native_provider)
        self.addCleanup(self.chat.close)
        self.manager = self.chat.accounts
        self.extra = {"codex": "a" * 32, "claude": "b" * 32}
        with self.chat.lock, self.chat.db:
            for provider, aid in self.extra.items():
                self.chat.db.execute("INSERT INTO provider_accounts(id,provider,name) VALUES(?,?,?)",
                                     (aid, provider, "Second " + provider))

    def submit(self, name, rid):
        return self.chat.submit(dict(provider=name, request_id=rid, text="Only this message",
                                     permission="bypass"))["chat_id"]

    def finish(self, cid, status):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))
        message = self.chat.detail(cid)["messages"][-1]
        self.assertEqual(message["status"], status, message)
        self.assertNotIn(str(self.root / "Profiles"), repr(message))
        return message

    def env(self, name):
        return {accounts.NATIVE[name]: str(self.root / "Profiles" / self.extra[name])}

    def test_limit_is_display_only_and_queue_freezes_both_choices(self):
        for name, aid in self.extra.items():
            for selected, later in ((aid, name), (name, aid)):
                with self.subTest(name=name, selected=selected):
                    self.login.reset_mock()
                    self.invoke.reset_mock()
                    self.manager.change(dict(action="select", id=selected))
                    self.manager.report(selected, dict(weekly=dict(usedPct=100, resetAtMs=accounts.now()+60000)))
                    row = next(r for r in self.manager.rows() if r["id"] == selected)
                    self.assertEqual(row["weekly"]["usedPct"], 100)
                    with self.chat.lock:
                        cid = self.submit(name, "frozen-" + selected)
                        self.manager.change(dict(action="select", id=later))
                    self.assertEqual(self.finish(cid, "done")["reply"], "OK")
                    expected = {} if selected == name else self.env(name)
                    self.login.assert_called_once_with(name, expected)
                    self.invoke.assert_called_once()
                    self.assertEqual(self.invoke.call_args.args[4]["account_env"], expected)

    def test_native_error_never_switches_account(self):
        for name, aid in self.extra.items():
            self.manager.change(dict(action="select", id=aid))
            for reason in ("limit", "auth", "failed", "unavailable"):
                with self.subTest(name=name, reason=reason):
                    self.login.reset_mock()
                    self.invoke.reset_mock()
                    self.invoke.side_effect = providers.ProviderError(reason, safe_retry=True)
                    message = self.finish(self.submit(name, name + "-" + reason), "error")
                    self.assertEqual(message["error"], providers.ProviderError.messages[reason])
                    self.login.assert_called_once_with(name, self.env(name))
                    self.invoke.assert_called_once()
                    self.assertEqual(self.invoke.call_args.args[4]["account_env"], self.env(name))

    def test_disabled_or_signed_out_profile_does_not_fall_back(self):
        for name, aid in self.extra.items():
            self.login.reset_mock()
            self.manager.change(dict(action="select", id=aid))
            self.login.return_value = False
            self.finish(self.submit(name, "signed-out-" + name), "error")
            self.login.assert_called_once_with(name, self.env(name))
            self.manager.change(dict(action="enable", id=aid, enabled=False))
            self.finish(self.submit(name, "disabled-" + name), "error")
            self.login.assert_called_once()
            self.invoke.assert_not_called()

    def test_outage_and_recovery_use_only_the_same_profile(self):
        self.manager.change(dict(action="select", id=self.extra["codex"]))
        self.login.side_effect = [provider_setup.SetupError(provider_setup.CHECK_UNAVAILABLE), True]
        failed = self.finish(self.submit("codex", "unavailable"), "error")
        self.assertEqual(failed["error"], provider_setup.CHECK_UNAVAILABLE)
        self.invoke.assert_not_called()
        self.finish(self.submit("codex", "retry"), "done")
        self.invoke.assert_called_once()
        self.assertEqual(self.invoke.call_args.args[4]["account_env"], self.env("codex"))

    def test_account_changed_during_verification_blocks_the_send(self):
        def verify(name, env):
            self.manager.login_started(name)
            return True
        self.login.side_effect = verify
        failed = self.finish(self.submit("codex", "changed"), "error")
        self.assertIn("account changed", failed["error"])
        self.invoke.assert_not_called()

    def test_failed_manual_check_preserves_the_last_known_login(self):
        with patch.object(provider_setup, "_state", return_value="unknown"):
            with self.assertRaisesRegex(accounts.AccountError, "Could not verify"):
                self.manager.change(dict(action="check", id="codex"))
        self.assertTrue(self.manager.rows()[0]["ready"])


class AccountIdentity(unittest.TestCase):
    @patch.object(provider_setup, "account_probe")
    @patch.object(provider_setup, "_state")
    def test_inconclusive_status_only_queries_same_identity(self, status, probe):
        for name, key in accounts.NATIVE.items():
            env = {key: "/selected"}
            for state in ("unknown", "ready"):
                status.return_value = state
                for result, reason in (("local", None), ("signed_out", None), ("api", "API credentials"),
                                       ("inactive", "plan does not include"), ("unknown", "Could not verify"),
                                       ("missing", "CLI is missing")):
                    probe.return_value = dict(state=result)
                    if reason:
                        with self.assertRaisesRegex(provider_setup.SetupError, reason):
                            provider_setup.subscription_login(name, env)
                    else:
                        self.assertIs(provider_setup.subscription_login(name, env), result == "local")
                    probe.assert_called_once_with(name, env, identity_only=True)
                    probe.reset_mock()
            status.return_value = "signed_out"
            self.assertFalse(provider_setup.subscription_login(name, env))
            probe.assert_not_called()
            status.return_value = "unknown"
            probe.side_effect = TimeoutError("private diagnostic")
            with self.assertRaises(provider_setup.SetupError) as caught:
                provider_setup.subscription_login(name, env)
            self.assertEqual(str(caught.exception), provider_setup.CHECK_UNAVAILABLE)
            probe.side_effect = None
            probe.reset_mock()
