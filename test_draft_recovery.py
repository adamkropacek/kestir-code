"""Desktop autosave races on a temporary database, without workers or providers."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import loops
from test_core import PNG


class DraftRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "WORKERS_PER_HOST", 0))
        self.enterContext(patch.object(core.providers, "codex_models", return_value=[]))
        self.chat = core.Chat(self.root, None)
        self.addCleanup(lambda: self.chat.close())
        self.first = dict(draft_id="slot", provider="codex", text="FIRST", request_id="r1")
        self.target = dict(machine="pc", pc_workspace=r"C:\Projects\Release",
                           model="test-model", effort="medium", permission="read-only")

    def only_draft(self):
        draft, = self.chat.drafts()["drafts"]
        return draft

    def test_promoted_followup_extends_after_restart_and_keeps_settings(self):
        self.chat.save_draft(dict(self.first, **self.target, held="SECOND"))
        self.chat.submit(self.first)
        self.chat.close()
        self.chat = core.Chat(self.root, None)
        self.chat.save_draft(dict(self.first, held="SECOND\nTHIRD", permission="bypass"))
        draft = self.only_draft()
        self.assertEqual((draft["text"], draft["held"], draft["request_id"]), ("SECOND\nTHIRD", "", None))
        self.assertEqual({key: draft[key] for key in self.target}, self.target)
        for previous in ("", "SECOND", "SECOND\nTHIRD", "OTHER"):
            self.chat.save_draft(dict(self.first, held=previous))
        self.assertEqual(self.only_draft(), draft)

    def test_first_late_followup_and_independent_draft_with_same_prefix(self):
        self.chat.submit(self.first)
        self.chat.save_draft(dict(self.first, **self.target, held="SEC"))
        self.chat.save_draft(dict(self.first, held="SECOND"))
        draft = self.only_draft()
        self.assertEqual(draft["text"], "SECOND")
        self.assertEqual({key: draft[key] for key in self.target}, self.target)
        self.chat.save_draft(dict(self.first, text="SECOND", request_id=None))
        self.chat.save_draft(dict(self.first, held="SECOND\nTHIRD"))
        self.assertEqual(self.only_draft()["text"], "SECOND")
        self.chat.save_draft(dict(self.first, text="", request_id=None))
        self.chat.save_draft(dict(self.first, held="SECOND"))
        self.assertEqual(self.chat.drafts()["drafts"], [])

    def test_other_slot_provider_or_message_cannot_claim_followup(self):
        self.chat.submit(self.first)
        for change in (dict(draft_id="other"), dict(provider="claude"), dict(text="OTHER")):
            self.chat.save_draft(dict(self.first, **change, held="SECOND"))
        self.assertEqual(self.chat.drafts()["drafts"], [])

    def test_followup_to_image_only_send(self):
        image = dict(self.first, text="")
        other = dict(image, draft_id="other")
        self.chat.save_draft(dict(other, held="SECOND"))
        self.chat.save_draft(dict(image, held="SECOND"))
        self.chat.submit(dict(image, image=PNG))
        self.chat.save_draft(dict(other, held="SECOND\nTHIRD"))
        self.chat.save_draft(dict(image, held="SECOND\nTHIRD"))
        self.assertEqual({d["draft_id"]: d["text"] for d in self.chat.drafts()["drafts"]},
                         {"slot": "SECOND\nTHIRD", "other": "SECOND"})

    def test_sent_followup_cannot_return_from_an_older_snapshot(self):
        cid = self.chat.submit(self.first)["chat_id"]
        send = dict(provider="codex", chat_id=cid, text="SECOND", request_id="r2")
        self.chat.save_draft(dict(send, held="THIRD"))
        self.chat.submit(send)
        self.assertEqual(self.only_draft()["text"], "THIRD")
        self.chat.submit(dict(send, text="THIRD", request_id="r3"))
        self.chat.save_draft(dict(send, held="THIRD"))
        self.assertEqual(self.chat.drafts()["drafts"], [])

    def test_cleanup_promotes_only_committed_followup_once(self):
        self.chat.submit(self.first)
        with self.chat.lock, self.chat.db:
            db = self.chat.db
            for key, text in (("~new:slot", "FIRST"), ("~new:other", "edited")):
                db.execute("INSERT INTO drafts VALUES (?,?, 'codex', 'r1', 1)", (key, text))
                db.execute("INSERT INTO held_drafts VALUES (?, 'SECOND')", (key,))
                db.execute("INSERT INTO draft_permissions VALUES (?, 'read-only')", (key,))
        with self.chat.lock:
            self.assertEqual(loops.check_drafts(self.chat, {})[1], 1)
            self.assertEqual(loops.check_drafts(self.chat, {})[1], 0)
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM held_drafts")],
                             [("~new:other", "SECOND")])
        self.assertEqual(self.only_draft()["text"], "SECOND")
        self.chat.save_draft(dict(self.first, held="SECOND\nTHIRD"))
        draft = self.only_draft()
        self.assertEqual((draft["text"], draft["held"], draft["permission"]), ("SECOND\nTHIRD", "", "read-only"))
