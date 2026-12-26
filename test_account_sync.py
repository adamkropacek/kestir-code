import unittest
from unittest.mock import patch
import accounts, providers, provider_setup, test_accounts

class AccountSync(unittest.TestCase):
    setUp = test_accounts.RoutingTest.setUp
    serve = test_accounts.RoutingTest.serve
    api = test_accounts.RoutingTest.api

    def test_change_outage_reset_and_catalog(self):
        data = dict(state="live", identity="first", plan="pro",
                    models=[dict(id="new-123", name="New", efforts=["high"])],
                    windows=dict(weekly=dict(usedPct=100,resetAtMs=accounts.now()+1000)))
        def probe(name,*args):
            if name=="claude":
                return dict(state="inactive")
            return data
        with patch.object(provider_setup,"account_probe",side_effect=probe):
            def sync():
                return self.api(body=dict(action="catalog"))["accounts"][0]
            self.assertEqual(sync()["access"]["plan"],"pro")
            self.assertEqual(self.api("models")["models"][0]["id"],"new-123")
            self.assertFalse(self.manager.snapshot()["accounts"][1]["ready"])
            self.assertEqual(self.manager.selection("codex", "new-123"), "codex")
            self.assertEqual(self.manager.snapshot()["accounts"][0]["weekly"]["usedPct"], 100)
            data.update(state="unknown")
            self.assertEqual(sync()["access"]["plan"],"pro")
            self.clock.return_value += 1100
            data.update(state="live",plan="plus",windows={})
            self.assertEqual(sync()["access"]["plan"],"plus")
            self.assertEqual(self.manager.selection("codex", "new-123"), "codex")
            self.assertNotIn("weekly", self.manager.snapshot()["accounts"][0])
            self.manager.report("codex",dict(session=dict(usedPct=56,resetAtMs=accounts.now()+4000)))
            self.clock.return_value += 1
            data.update(identity="second")
            self.assertNotIn("session",sync())
            data.update(state="api")
            self.assertFalse(sync()["ready"])
            self.assertFalse(self.api("models")["models"])

    def test_usage_keeps_access_reason_without_previous_account_limits(self):
        import mobile
        self.meter["claude"] = dict(observedAtMs=accounts.now(), plan="stale",
                                     weekly=dict(usedPct=90,resetAtMs=accounts.now()+60000))
        for state, plan, label in (("signed_out", None, "signed_out"), ("inactive", "free", "free"),
                                   ("inactive", "none", "inactive"), ("api", None, "api"),
                                   ("missing", None, "missing"), ("local", "max", "local"),
                                   ("unknown", None, "unknown")):
            with self.subTest(state=state, plan=plan), patch.object(provider_setup, "account_probe",
                    side_effect=lambda name,*a: dict(state=state, plan=plan) if name=="claude" else dict(state="unknown")):
                self.api(body=dict(action="sync"))
                data = self.api("usage")["claude"]
                self.assertEqual(data["access"], label)
                self.assertIsNone(data.get("plan"))
                if label not in ("local","unknown"):
                    self.assertEqual(data, {"access":label})
                remote = mobile.phone_usage({"claude":data})["claude"]
                self.assertEqual(remote["access"], "inactive" if label=="free" else label)
                self.assertNotIn("plan", remote)
                self.clock.return_value += 1
        self.api(body=dict(action="enable", id="claude", enabled=False))
        self.assertEqual(self.api("usage")["claude"], {"access":"disabled"})
        self.assertEqual(mobile.phone_usage({"claude":{"access":"private","plan":"max"}}), {})

    def test_fable_and_extra(self):
        reset = accounts.now()+5000
        providers._claude_limits(dict(account_limits=lambda w:self.manager.report(
            "claude",w,claude_model="claude-fable-new")),dict(rateLimitType="seven_day_fable",
            status="rejected",resetsAt=reset,unifiedWindows=dict(extra_usage=dict(utilization=.37,resetsAt=reset))))
        row = self.manager.snapshot()["accounts"][1]
        self.assertEqual(row["model:claude-fable-new"]["usedPct"],100)
        self.assertEqual(row["limit:extra_usage"]["usedPct"],37)
        self.assertEqual(self.manager.selection("claude", "opus"), "claude")

    def test_api_only_never_starts_native_model(self):
        import core
        job=core.Job("r","c","claude","Question",None,{})
        job.record={"attempts":1,"checks":{}}
        with patch.object(provider_setup,"subscription_login",return_value=False), patch.object(providers,"_invoke") as run:
            with self.assertRaises(accounts.AccountError):
                self.manager.invoke(job,job.text,[],dict(model="opus"))
            run.assert_not_called()
