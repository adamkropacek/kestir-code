"""Observed limits are display data. They cannot change the chosen model or account."""
import unittest
from unittest.mock import patch
import accounts, core, providers, test_accounts

class ClaudeWindows(unittest.TestCase):
    setUp = test_accounts.RoutingTest.setUp
    serve = test_accounts.RoutingTest.serve

    def display(self, model):
        return next(r for r in self.manager.rows(claude_model=model) if r["id"]=="claude")

    def refuse(self, model, period):
        def fake(*args, options):
            self.assertEqual(options["model"],model)
            if period:
                providers._claude_limits(options, dict(status="rejected", rateLimitType=period,
                    resetsAt=accounts.now()+900000, unifiedWindows={"seven_day":dict(
                        utilization=.59, resetsAt=accounts.now()+900000)}))
            raise providers.ProviderError("limit")
        job=core.Job("r","c","claude","Question",None,{})
        job.record={"attempts":1,"checks":{}}
        with patch.object(self.chat,"provider",side_effect=fake) as run:
            with self.assertRaises(providers.ProviderError):
                self.manager.invoke(job,job.text,[],dict(model=model))
            self.assertEqual(run.call_count,1)
        self.assertEqual(self.manager.selection("claude",model),"claude")

    def test_separate_models(self):
        first,second="claude-fable-5-2","claude-opus-5-5"
        self.refuse(first,"seven_day_fable")
        self.assertEqual(self.display(first)["other"]["usedPct"],100)
        self.assertNotIn("other",self.display(second))
        self.assertEqual(self.display(second)["weekly"]["usedPct"],59)
        self.refuse(second,None)
        self.assertNotIn("other",self.display(second))
        self.assertIn("other",self.display(first))
        self.clock.return_value += 900000
        self.assertNotIn("other",self.display(first))

    def test_shared(self):
        for period,key in (("five_hour","session"),("seven_day","weekly")):
            self.refuse("claude-fable-5-2",period)
            self.assertEqual(self.display("claude-opus-5-5")[key]["usedPct"],100)
            self.refuse("claude-opus-5-5",None)
            self.clock.return_value += 900000
            self.assertNotIn(key,self.display("claude-opus-5-5"))

    def test_legacy_unclassified_is_not_global(self):
        self.manager.report("claude",dict(other=dict(usedPct=100,resetAtMs=accounts.now()+900000)))
        self.assertNotIn("other", self.display("claude-opus-5-5"))
        self.refuse("claude-opus-5-5",None)
