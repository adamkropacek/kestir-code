"""Empty answers, options, failed test pipelines and later recovery."""
import unittest
import uuid
import events
import completion
import test_planned_work as setup


class Questions(unittest.TestCase):
    def test_planner_choices_are_not_execution_steps(self):
        for workflow in ("plan", "run"):
            for options in ("Choose a file. Which should I use?\n1. PDF\n2. HTML",
                            "1. Which file should I use?\n2. PDF\n3. HTML",
                            "1. Keep all records?\n2. Limit the export to 10?"):
                with self.subTest(workflow=workflow, options=options):
                    case = setup.Workflow()
                    self.addCleanup(case.doCleanups)
                    case.setUp()
                    # Decision prompts come from a scoped requestUserInput event.
                    # Plain prose is a response and must never trigger a second call.
                    case.proposal = options
                    normal = case.finish(case.send(workflow="plan")["chat_id"])
                    self.assertEqual((normal["status"],normal["reply"]),("done",options))
                    self.assertEqual(len(case.calls),1)
                    self.assertFalse(case.started.is_set())
                    self.assertEqual(case.calls[-1][-1]["permission"],"read-only")
                    self.assertTrue(completion.plan_question(options))
                    case.ask_user = True
                    reply = case.finish(case.send(workflow=workflow)["chat_id"])
                    self.assertEqual(len(case.calls), 2)
                    self.assertFalse(case.started.is_set())
                    self.assertEqual(reply["status"], "waiting")
                    self.assertEqual(reply["run_info"]["reason"], "user_decision")
                    self.assertTrue(reply["run_info"]["checks"]["input_question"])
                    self.assertFalse(reply.get("can_run_plan"))
                    self.assertEqual(reply["reply"], " ".join(options.split()))

    def test_literal_question_in_step_is_not_a_decision(self):
        self.assertEqual(completion.decide('1. Test the message "Ready?"\n2. Check results.',
                                          workflow="plan"), ("done", "complete"))


class TestEvidence(unittest.TestCase):
    """Activity records process outcomes. Receipts never interpret or store command output."""
    def setUp(self):
        self.rid = uuid.uuid4().hex
        self.receipt = {"checks": {}, "events": 0}
        self.options = dict(request_id=self.rid,chat_id=self.rid,run_receipt=self.receipt)
        self.addCleanup(events.forget_chat,self.rid,[self.rid])
        self.count = 0

    def command(self, output, code=0, command="pytest | tail -10"):
        self.count += 1
        item = dict(type="command_execution", id="cmd"+str(self.count), command=command)
        events.progress(self.options,dict(type="item.started",item=dict(item,status="in_progress")))
        status = "unknown" if code is None else "failed" if code else "completed"
        events.progress(self.options,dict(type="item.completed",item=dict(
            item,status=status,exit_code=code,aggregated_output=output)))
        facts = events.action_facts(self.rid)[self.rid]
        self.assertEqual(len(facts),self.count)
        self.assertEqual(self.receipt["events"],self.count)
        self.assertNotIn(output,repr(facts))
        self.assertNotIn(command,repr(self.receipt))
        self.assertNotIn(output,repr(self.receipt))
        self.assertNotIn("tests_passed",self.receipt["checks"])
        self.assertNotIn("test_event",self.receipt["checks"])
        self.assertNotIn("progress_reconciled",self.receipt["checks"])
        self.assertEqual(facts[-1]["status"],"error" if code else status if code is None else "done")
        if code:
            self.assertEqual(facts[-1]["exit_code"],code)
        else:
            self.assertNotIn("exit_code",facts[-1])
        return facts

    def test_zero_failures_does_not_keep_verified_plan_open(self):
        for count in (0,10):
            with self.subTest(count=count):
                self.command("25 passed in 0.3s",command="pytest")
                plan = {"plan":[dict(status="completed",text="Review"),
                                dict(status="in_progress",text="Check results")]}
                reply=f"25 passed, {count} failed."
                self.assertEqual(completion.decide(reply,workflow="run",plan=plan),("incomplete","plan_open"))
                # Only an explicit change to the last step closes the plan.
                plan["plan"][1]["status"]="completed"
                self.assertEqual(completion.decide("All tests passed.",workflow="run",plan=plan,
                    evidence={"tests_passed":count==0}),
                    ("done","complete") if count==0 else ("incomplete","verification_failed"))

    def test_failed_tests_not_masked_by_pipeline(self):
        for output,cmd in [("=== 1 failed, 12 passed in 0.1s ===", "pytest | tail -10"),
                           ("Ran 2 tests in 0.1s\n\nFAILED (failures=1)","python -m unittest 2>&1 | tail"),
                           ("3 passed, 1 error in 1.2s","pytest | tee results.log")]:
            with self.subTest(output=output):
                self.command(output,command=cmd)
                # The last pipeline command can exit 0 even when a test failed.
                self.assertEqual(completion.decide("All tests passed.",evidence=self.receipt["checks"]),
                                 ("incomplete","verification_missing"))
                self.assertEqual(completion.decide("All tests passed.",evidence={"tests_passed":False}),
                                 ("incomplete","verification_failed"))
                self.command(output,code=1,command=cmd)
        facts=self.command("13 passed in 0.3s",command="pytest")
        self.assertEqual([x["status"] for x in facts],["done","error"]*3+["done"])
        self.assertEqual(completion.decide("All tests passed.",evidence={"tests_passed":True}),("done","complete"))

    def test_shell_prefix_cannot_hide_new_failed_run(self):
        for prefix in ("  ", "CI=true ", "env LANG=C "):
            with self.subTest(prefix=prefix):
                self.command("1 passed", command="pytest -k ok")
                facts=self.command("1 failed, 1 passed", code=1, command=f"/bin/sh -c '{prefix}pytest'")
                self.assertEqual([f["status"] for f in facts[-2:]],["done","error"])

    def test_new_unverified_run_invalidates_old_success(self):
        self.command("12 passed")
        self.command("no tests ran in 0.03s")
        self.assertEqual(completion.decide("All tests passed.",evidence=self.receipt["checks"]),
                         ("incomplete","verification_missing"))

    def test_failed_suite_cannot_be_confirmed_by_other_checks(self):
        self.receipt["checks"]["verified"]=True
        self.command("1 failed",code=1)
        self.assertEqual(completion.decide("All tests passed.",evidence={"verified":True,"tests_passed":False}),
                         ("incomplete","verification_failed"))

    def test_missing_exit_cannot_inherit_success(self):
        self.command("25 passed")
        facts=self.command("connection lost",code=None)
        self.assertEqual([f["status"] for f in facts],["done","unknown"])
        self.assertEqual(completion.decide("All tests passed.",evidence=self.receipt["checks"]),
                         ("incomplete","verification_missing"))

    def test_ansi_colored_failed_pipeline(self):
        message="1 passed, \x1b[31m1\x1b[0m failed"
        self.command(message)
        facts=self.command(message,code=1)
        self.assertEqual([f["status"] for f in facts],["done","error"])
        self.assertNotIn("\x1b",str(facts))
