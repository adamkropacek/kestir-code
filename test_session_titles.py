"""One-turn title metadata, real dispatcher, local fallbacks and user overrides."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import events
import providers
import sources


class SessionTitles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch.object(providers, "_command", side_effect=lambda name: [name]))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.started, self.release = threading.Event(), threading.Event()
        self.requests = []
        self.chat = core.Chat(self.home / 'state', providers.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.addCleanup(self.release.set)

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        rid = options['request_id']
        self.requests.append((rid, "title_hint" in options))
        if rid == "delayed":
            self.started.set()
            self.release.wait(5)
        if rid == "failure":
            raise providers.ProviderError("failed")
        if "title_hint" not in options or rid == "omitted":
            return "OK"
        tag = "<chat-title>ORION Queue migration</chat-title>"
        if provider == "claude":
            for char in tag + "\nOK":
                events.progress(options, {"type": "stream_event", "event": {
                    "delta": {"type": "text_delta", "text": char}}})
            return tag + "\nOK"
        events.progress(options, {"type": "commentary", "text": tag[:7]})
        events.progress(options, {"type": "commentary", "text": tag[7:] + "\nReady"})
        events.progress(options, {"type": "commentary", "text": tag + "\nReady", "complete": True})
        return "OK"

    def send(self, key, text, cid=None, provider="codex", **extra):
        data = dict(request_id=key, provider=provider, text=text, permission="bypass", **extra)
        if cid:
            data["chat_id"] = cid
        return self.chat.submit(data)["chat_id"]

    def wait(self, cid):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), 5))
        return self.chat.detail(cid)

    def test_title_and_clean_history_across_restart(self):
        for provider in ("codex", "claude"):
            cid = self.send(provider, "How do I move ORION cron jobs to a queue?", provider=provider)
            data = self.wait(cid)
            expected = core.initial_title("How do I move ORION cron jobs to a queue?")
            self.assertEqual(data["title"], expected)
            self.assertEqual(data["messages"][0]["reply"], "OK")
            self.assertNotIn("chat-title", repr(events.read(provider)))
            self.assertNotIn("chat-title", repr(data))
            self.chat.close()
            self.chat = core.Chat(self.home / 'state', providers.native_provider)
            self.send(provider+"-later", "What about the database?", cid, provider)
            self.assertEqual(self.wait(cid)["title"], expected)
            self.assertEqual(self.requests[-1], (provider+"-later", False))

    def test_rename_while_waiting_wins_even_for_same_text(self):
        cid = self.send("delayed", "Move ORION to a queue")
        self.assertTrue(self.started.wait(3))
        original = self.chat.detail(cid)["title"]
        self.chat.edit(cid, {"title": original})
        self.release.set()
        self.assertEqual(self.wait(cid)["title"], original)

    def test_first_topic_after_many_greetings_then_manual_override(self):
        cid = None
        for index in range(7):
            cid = self.send("hello"+str(index), "Hi", cid)
            self.wait(cid)
        self.assertFalse(any(flag for _,flag in self.requests))
        self.send("question", "Move the ORION scheduler to a queue", cid)
        self.assertEqual(self.wait(cid)["title"], core.initial_title("Move the ORION scheduler to a queue"))
        self.chat.edit(cid, {"title": "Sprint retro"})
        self.send("later", "Deploy new servers", cid)
        self.assertEqual(self.wait(cid)["title"], "Sprint retro")
        self.assertFalse(self.requests[-1][1])

    def test_late_explicit_heading_stays_protected(self):
        cid = None
        for index in range(6):
            cid = self.send("intro"+str(index), "Hi", cid)
            self.wait(cid)
        self.send("heading", "ORION - Cron", cid)
        self.assertEqual(self.wait(cid)["title"], "ORION - Cron")
        self.send("next", "Move it to a queue", cid)
        self.assertEqual(self.wait(cid)["title"], "ORION - Cron")
        self.assertFalse(any(flag for _,flag in self.requests))

    def test_fallbacks_and_protected_headings(self):
        for key, text, expected, requested in (
            ("heading", "Orion - review the budget", "Orion - review the budget", False),
            ("secret", "Check /tmp/sample.txt", "Check", False),
            ("omitted", "Fix search in Kestir Code.", "Search Kestir Code", False),
            ("failure", "Fix search in Kestir Code.", "Search Kestir Code", False),
        ):
            data = self.wait(self.send(key, text))
            self.assertEqual(data["title"], expected)
            self.assertEqual(self.requests[-1], (key, requested))
            self.assertEqual(data["status"], "error" if key == "failure" else "done")

    def test_provider_output_cannot_rename_a_local_chat(self):
        for provider in ("codex", "claude"):
            key = "metadata-" + provider
            reply = "<chat-title>Do not use this</chat-title>\nOK"
            with patch.object(providers, "_invoke", return_value=reply) as invoke:
                data = self.wait(self.send(key, "Fix search in Kestir Code.", provider=provider))
            self.assertEqual(data["title"], "Search Kestir Code")
            self.assertEqual(data["messages"][0]["reply"], reply)
            self.assertNotIn("title_hint", invoke.call_args.args[4])

    def test_product_and_link(self):
        self.assertEqual(sources.title_for("When did I first buy Claude Code on this account?"), "Claude Code Purchase date")
        self.assertEqual(sources.title_for("https://example.test/secret\nFix search in Kestir Code."), "Search Kestir Code")

    def test_local_style_is_scoped_and_never_asks_another_model(self):
        for key in ("first", "second"):
            cid = self.send(key, "Fix the filter in ORION")
            self.wait(cid)
            self.chat.edit(cid, {"title": "Private " + key + " - Example"})
        self.assertNotIn("title_source", self.chat.detail(cid))
        for key, text, expected, settings in (
                ("local", "Check the budget for ORION.", "ORION - Budget", {}),
                ("english", "Please check the budget for ORION.", "ORION - Budget", {}),
                ("other", "Check the budget for ORION.", "ORION Budget", {"group": "Other"}),
                ("private", "Check the budget for ORION. Without memory.", "ORION Budget", {}),
                ("manual", "ORION - My topic", "ORION - My topic", {})):
            cid = self.send(key, text, **settings)
            self.assertEqual(self.wait(cid)["title"], expected)
            self.assertEqual(self.requests.count((key, False)), 1)
        self.assertEqual(len(self.requests), 7)
        with patch.object(self.chat.accounts, "invoke", side_effect=AssertionError) as invoke:
            self.chat.edit(cid, {"auto_title": True})
            invoke.assert_not_called()
        self.assertIsNone(self.chat.db.execute("SELECT title_source FROM chats WHERE id=?", (cid,)).fetchone()[0])

    def test_no_subscription_still_names_locally(self):
        with patch("provider_setup.subscription_login", return_value=False):
            data = self.wait(self.send("offline", "Check the budget for ORION."))
        self.assertEqual(data["title"], "ORION Budget")
        self.assertEqual(data["status"], "error")
        self.assertEqual(self.requests, [])

    def test_spoken_topic_in_original_language(self):
        self.assertEqual(sources.title_for("Potřeboval bych od tebe, abys mi prosím opravil vyhledávání zpráv."),
                         "Vyhledávání zpráv")
        self.assertEqual(sources.title_for("Můžeš prosím zjistit proč nefungují notifikace na mobilu?"),
                         "Nefungují notifikace na mobilu")
        self.assertEqual(sources.title_for("Ahoj, mám pro tebe takový úkol. Oprav chybu přihlášení."),
                         "Oprav chybu přihlášení.")

    def test_paid_api_receives_only_the_user_turn(self):
        text = "Check the budget for ORION."
        with patch.object(self.chat.accounts, "models", return_value=[{"id": "custom-demo"}]), \
                patch.object(self.chat.accounts, "invoke", return_value="OK") as invoke:
            cid = self.chat.submit(dict(request_id="custom", provider="custom", model="custom-demo",
                                        text=text, machine="mac", speed="standard",
                                        permission="read-only", effort="auto"))["chat_id"]
            self.assertEqual(self.wait(cid)["title"], "ORION Budget")
            self.chat.edit(cid, {"auto_title": True})
            invoke.assert_called_once()
            self.assertEqual(invoke.call_args.args[1:3], (text, []))
