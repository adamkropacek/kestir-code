import unittest

from completion import decide


class CompletionTests(unittest.TestCase):
    def test_choice_after_question(self):
        for question in ("Which format should I use?\n\n1. PDF\n2. HTML", "Which do you prefer?\n- A\n- B",
                         "Which option do you want?\nA) first\nB) second", "Where should I save the file?"):
            self.assertEqual(decide(question), ("waiting", "user_decision"))
        for answer in ("How does this work?\n1. Step one\n2. Step two",
                       "> Where should I save the file?", "~~~\nWhere should I save the file?\n~~~"):
            self.assertEqual(decide(answer)[0], "done")

    def test_agent_state_is_not_implied_by_parent_exit(self):
        for state, summary, reason in [
                ("running", "partial", "agent_open"), ("unknown", "", "agent_open"),
                ("done", " ", "agent_no_result"), ("error", "diagnostic", "agent_failed"),
                ("stopped", "partial", "agent_failed")]:
            with self.subTest(state=state):
                self.assertEqual(decide("Done.", agents=[{"status": state, "summary": summary}]),
                                 ("incomplete", reason))

    def test_unfinished_handoffs(self):
        agents = [{"status": "done", "summary": "OK"}] * 10
        for reply, reason in [
                ("I am waiting for the reviewer.", "awaiting_review"),
                ("After testing, I'll share the results.", "promised_result")]:
            self.assertEqual(decide("Step one is done. " + reply, agents=agents), ("incomplete", reason))
        self.assertEqual(decide("The report is attached.", agents=agents), ("done", "complete"))

    def test_examples_are_not_claims(self):
        for reply in ['"I am waiting for the result."', "> After testing, I will report back.",
                      "before\n```\nI opened the website.\n```", "Example: `I opened the page.`",
                      "I am waiting for review. The review is complete.", "What happened?",
                      "I opened website.py.", "Tests passed according to the log."]:
            self.assertEqual(decide(reply, evidence={"tools_available": False}), ("done", "complete"))

    def test_open_needs_observation(self):
        for reply in ("I opened the browser.", "I launched Chrome.", "I have opened the page."):
            with self.subTest(reply=reply):
                self.assertEqual(decide(reply), ("incomplete", "open_unverified"))
                self.assertEqual(decide(reply, evidence={"verified": True, "opened": False}),
                                 ("incomplete", "open_failed"))
                self.assertEqual(decide(reply, evidence={"tools_available": False}),
                                 ("incomplete", "tools_unavailable"))
                self.assertEqual(decide(reply, permission="read-only", evidence={"opened": True}),
                                 ("done", "complete"))
        self.assertEqual(decide("I opened it.", prompt="Open the page."), ("incomplete", "open_unverified"))

    def test_verification(self):
        for reply in ("I verified the app.", "Tests passed.", "All tests passed."):
            with self.subTest(reply=reply):
                self.assertEqual(decide(reply), ("incomplete", "verification_missing"))
                self.assertEqual(decide(reply, evidence={"verified": False}), ("incomplete", "verification_failed"))
                self.assertEqual(decide(reply, evidence={"verified": True}), ("done", "complete"))

    def test_observed_errors_and_recovery(self):
        for key, value in [("missing_file", True), ("server_unavailable", True),
                           ("pending_changes", True), ("pending_tools", 2)]:
            with self.subTest(key=key):
                self.assertEqual(decide("Done.", evidence={key: value}), ("incomplete", key))
                self.assertEqual(decide("Done.", evidence={key: False}), ("done", "complete"))
        self.assertEqual(decide("  "), ("incomplete", "empty_reply"))

    def test_plan_and_question(self):
        trace = {"plan": [{"status": "in_progress", "text": "Test"}]}
        self.assertEqual(decide("Done.", workflow="run", plan=trace), ("incomplete", "plan_open"))
        self.assertEqual(decide("After testing, I'll share the results.", workflow="plan", plan=trace), ("done", "complete"))
        self.assertEqual(decide("After testing, I'll share the results.", prompt="Plan only."), ("done", "complete"))
        for question in ("Should I deploy?", "Which option do you prefer?", "I need your approval.",
                         "I am waiting for your answer."):
            self.assertEqual(decide(question, workflow="run", plan=trace), ("waiting", "user_decision"))
