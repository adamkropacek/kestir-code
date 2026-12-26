"""Synthetic, in-memory checks for provider history selection."""
import json
import sqlite3
from types import SimpleNamespace
import unittest

import run_history


class History(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE turns(seq INTEGER PRIMARY KEY, request_id, chat_id,
            text, reply, options, status, started_at, plan_snapshot, image_count, has_image, run_record)""")
        self.job = SimpleNamespace(cid="chat", rid="now", merged=(),
                                   options=dict(machine="mac", workspace_id="default"))
        self.seq = 0

    def add(self, user, reply="ok", status="done", *, options=None, snapshot=None,
            images=0, started=1, cid="chat"):
        self.seq += 1
        rid = str(self.seq)
        raw = json.dumps(self.job.options if options is None else options)
        self.db.execute("INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                        (self.seq, rid, cid, user, reply, raw, status, started, snapshot, images, bool(images)))
        return rid

    def build(self):
        changes = self.db.total_changes
        pairs, stats = run_history.build(self.db, self.job, sent_together="merged")
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(sum(len(u) + len(a) for u, a in pairs), stats["characters"])
        self.assertLessEqual(stats["characters"], 64000)
        self.assertTrue(all(type(n) is int for n in stats.values()))
        return pairs, stats

    def test_recorded_opt_out_applies_even_without_the_original_instruction(self):
        for field in ("options", "run_record"):
            with self.subTest(field=field):
                self.job.cid = field
                options = dict(self.job.options)
                if field == "options":
                    options["without_memory"] = True
                rid = self.add("Execute the accepted plan", cid=field, options=options)
                if field == "run_record":
                    self.db.execute("UPDATE turns SET run_record=? WHERE request_id=?",
                                    (json.dumps({"without_memory": True}), rid))
                pairs, stats = run_history.build(self.db, self.job, sent_together="merged")
                self.assertEqual(len(pairs), 1)
                self.assertTrue(stats.get("temporary_only"))

    def test_waiting_question_survives_next_turn(self):
        self.add("Make a handout", "Which format?\n1. PDF\n2. HTML", status="waiting")
        pairs,_ = self.build()
        self.assertEqual(pairs[0][0], "Make a handout")
        self.assertIn("Which format?\n1. PDF\n2. HTML", pairs[0][1])

    def test_long_thread_preserves_revisions_across_model_change(self):
        self.add("Prepare a draft only", options=dict(self.job.options, model="a"))
        for i in range(25):
            self.add(str(i))
        self.add("Correction: do not send", options=dict(self.job.options, model="b"))
        pairs, stats = self.build()
        self.assertEqual(len(pairs), 27)
        self.assertEqual(pairs[0][0], "Prepare a draft only")
        self.assertEqual(pairs[-1][0], "Correction: do not send")
        self.assertEqual(stats["omitted"], 0)

    def test_oversize_exchanges_are_reported_and_left_intact_on_disk(self):
        self.add("No publication", "x"*35000 + "[Result](</tmp/report one.pdf>)" + "y"*35000)
        self.add("Revise " + "z"*75000 + " keep private", "e"*70000 + "end")
        with self.assertRaises(run_history.LatestTooLarge):
            self.build()
        originals = self.db.execute("SELECT text,reply FROM turns ORDER BY seq").fetchall()
        self.assertIn("/tmp/report one.pdf", originals[0][1])
        self.assertTrue(originals[-1][0].endswith("keep private"))
        self.assertTrue(originals[-1][1].endswith("end"))

    def test_recovery_and_exclusions(self):
        self.add("stopped early", status="stopped", started=None)
        self.add("not sent yet", status="queued")
        self.add("separate", cid="different")
        self.add("error", "private error", "error", snapshot=json.dumps({"plan":[dict(text="check files", status="pending")]}))
        self.add("restart", None, "interrupted", images=2)
        self.add("wait", "pending review", "waiting")
        self.add("retry", "missing evidence", "incomplete")
        self.job.rid = self.add("already in current prompt", "merged")
        pairs, stats = self.build()
        self.assertEqual([u for u, _ in pairs], ["error", "restart", "wait", "retry"])
        self.assertNotIn("private error", str(pairs))
        self.assertEqual(pairs[:2], [("error", ""), ("restart", "")])
        self.assertEqual(stats["missing_images"], 2)
        self.assertEqual(stats["unfinished"], 4)
        self.assertEqual(pairs[-2:], [("wait", "pending review"), ("retry", "missing evidence")])

    def test_scope_and_imports(self):
        self.add("imported", None, "imported", options={})
        self.add("local")
        self.add("other", options=dict(machine="mac", workspace_id="other"))
        self.add("pc", options=dict(machine="pc", pc_workspace="default"))
        self.add("server", options=dict(machine="server", server_workspace="/srv"))
        self.add("invalid", options=[])
        self.db.execute("UPDATE turns SET options='{' WHERE text='invalid'")
        self.assertEqual(self.build()[0], [("imported", ""), ("local", "ok")])
        self.job.options = dict(machine="server", server_workspace="/opt")
        self.assertEqual(self.build()[0], [])
        self.job.options["server_workspace"] = "/srv"
        self.assertEqual(self.build()[0], [("server", "ok")])

    def test_plan_must_be_exact_and_in_scope(self):
        self.add("older")
        plan = "p"*63997
        source = self.add("ask", plan, options=dict(self.job.options, workflow="plan"), images=1)
        self.job.options.update(workflow="run", plan_from=source)
        self.assertEqual(self.build()[0], [("ask", plan)])
        self.job.options["workspace_id"] = "elsewhere"
        with self.assertRaises(ValueError):
            self.build()

    def test_count_bound_keeps_complete_recent_messages_in_order(self):
        self.add("original")
        self.add("plan", "steps", options=dict(self.job.options, workflow="plan"))
        self.add("partial", None, "interrupted", snapshot="checkpoint")
        for i in range(200):
            self.add(str(i))
        pairs, stats = self.build()
        self.assertEqual(len(pairs), run_history.MAX_TURNS)
        self.assertEqual(stats["omitted"], 203 - len(pairs))
        self.assertEqual([u for u, a in pairs], ["original"] + [str(i) for i in range(201 - run_history.MAX_TURNS, 200)])
        self.assertEqual(pairs[-1][0], "199")

    def test_revision_in_middle_and_malformed_snapshot(self):
        for i in range(160):
            self.add({42: "Earlier restriction", 110: "Do not publish this draft"}.get(i, "Note " + str(i)))
        self.add("keep", None, "interrupted", snapshot="corrupt_private_text")
        pairs, stats = self.build()
        self.add("x " * 39000 + "Never send before review. " + "z " * 39000)
        with self.assertRaises(run_history.LatestTooLarge):
            self.build()
        self.assertIn("Do not publish this draft", str(pairs))
        self.assertNotIn("Earlier restriction", str(pairs))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM turns WHERE text='Earlier restriction'").fetchone()[0], 1)
        self.assertEqual(pairs[-1], ("keep", ""))
        self.assertIn("Never send", self.db.execute("SELECT text FROM turns ORDER BY seq DESC LIMIT 1").fetchone()[0])
        self.assertEqual(stats["truncated"], 0)
        self.assertNotIn("corrupt_private_text", str(pairs))
        self.assertTrue(stats["omitted"])
