"""A separate naming request for every provider, local fallbacks and user overrides."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import providers
import sources

TOPIC = "How do I move ORION cron jobs to a queue?"


class SessionTitles(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "workspace"))
        efforts = list(providers.EFFORT_LEVELS)
        self.enterContext(patch.object(providers, "codex_models", return_value=[
            {"id": "gpt-test", "name": "Test", "efforts": efforts, "speeds": ["standard"]}]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[
            {"id": "claude-test", "name": "Test", "efforts": efforts},
            {"id": "claude-plain", "name": "Plain", "efforts": []}]))
        self.enterContext(patch("provider_setup.subscription_login", return_value=True))
        self.enterContext(patch.object(providers, "_command", side_effect=lambda name: [name]))
        self.enterContext(patch.object(providers, "_invoke", self.invoke))
        self.started, self.release = threading.Event(), threading.Event()
        self.runs, self.naming, self.folders = [], [], []
        self.answer = "ORION Queue migration"
        self.chat = core.Chat(self.home / 'state', providers.native_provider)
        self.addCleanup(lambda: self.chat.close())
        self.addCleanup(self.release.set)

    def invoke(self, args, payload, cancel, cwd, options, *, provider):
        if "request_id" in options:
            self.runs.append(options["request_id"])
            if options["request_id"] == "failure":
                raise providers.ProviderError("failed")
            return "OK"
        text = payload.decode()
        if provider == "claude":
            text = json.loads(text)["message"]["content"][0]["text"]
        self.naming.append((provider, args, text))
        self.folders.append((Path(cwd), Path(cwd).is_dir(), list(Path(cwd).iterdir())))
        if self.answer == "wait":
            self.started.set()
            self.release.wait(5)
            answer = "ORION Queue migration"
        elif self.answer == "fail":
            raise providers.ProviderError("failed")
        else:
            answer = self.answer
        return json.dumps({"type": "result", "subtype": "success", "result": answer}) if provider == "claude" else answer + "\n"

    def send(self, key, text, cid=None, provider="codex", **extra):
        data = dict(request_id=key, provider=provider, text=text, permission="bypass", **extra)
        if cid:
            data["chat_id"] = cid
        return self.chat.submit(data)["chat_id"]

    def wait(self, cid):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy() and not self.chat.naming, 5))
        return self.chat.detail(cid)

    def source(self, cid):
        with self.chat.lock:
            return tuple(self.chat.db.execute("SELECT title_source,generated_title FROM chats WHERE id=?", (cid,)).fetchone())

    def test_every_provider_is_named_once_with_its_own_model(self):
        for provider, model in (("codex", "gpt-test"), ("claude", "claude-test"), ("claude", "claude-plain")):
            key = provider + model
            extra = {"effort": "auto"} if model == "claude-plain" else {}
            cid = self.send(key, TOPIC, provider=provider, model=model, **extra)
            data = self.wait(cid)
            self.assertEqual(data["title"], "ORION Queue migration")
            self.assertEqual(self.source(cid), ("model", None))
            self.assertEqual(data["messages"][0]["reply"], "OK")
            named, args, text = self.naming[-1]
            self.assertEqual(named, provider)
            self.assertEqual(args[args.index("--model") + 1], model)
            self.assertIn("<request>\n" + TOPIC + "\n</request>", text)
            # No tools, no project files and no part of the conversation.
            self.assertNotIn("OK", text.rsplit("<request>\n", 1)[1])
            folder, existed, files = self.folders[-1]
            self.assertTrue(existed and not files and not folder.exists())
            if provider == "codex":
                self.assertIn("read-only", args)
                self.assertIn('model_reasoning_effort="low"', args)
                self.assertIn("features.shell_tool=false", args)
            else:
                self.assertEqual(args[args.index("--tools") + 1], "")
                self.assertEqual("--effort" in args, model != "claude-plain")
            count = len(self.naming)
            self.chat.close()
            self.chat = core.Chat(self.home / 'state', providers.native_provider)
            self.send(key + "-later", "What about the database?", cid, provider, **extra)
            self.assertEqual(self.wait(cid)["title"], "ORION Queue migration")
            self.assertEqual(len(self.naming), count)
        self.assertEqual(len(self.naming), 3)

    def test_names_use_the_light_model_and_the_selected_profile(self):
        efforts = list(providers.EFFORT_LEVELS)
        self.chat.claude_models = [{"id": name, "name": name, "efforts": efforts} for name in ("opus", "sonnet")]
        self.chat.models = [{"id": name, "name": name, "efforts": efforts, "speeds": ["standard"]}
                            for name in ("gpt-test", "gpt-6-luna")]
        profile = "a" * 32
        with self.chat.lock, self.chat.db:
            self.chat.db.execute("""INSERT INTO provider_accounts(id,provider,name,changed) VALUES (?,'claude','Second',1)""",
                                 (profile,))
            self.chat.db.execute("INSERT OR REPLACE INTO account_selection VALUES ('claude',?)", (profile,))
        original, homes = providers._invoke, []

        def invoke(args, payload, cancel, cwd, options, *, provider):
            if "request_id" not in options:
                homes.append(options.get("account_env"))
            return original(args, payload, cancel, cwd, options, provider=provider)

        with patch.object(providers, "_invoke", invoke):
            self.wait(self.send("light-claude", TOPIC, provider="claude", model="opus"))
            self.wait(self.send("light-codex", TOPIC, model="gpt-test"))
        (_, claude, _), (_, codex, _) = self.naming
        self.assertEqual(claude[claude.index("--model") + 1], "sonnet")
        self.assertEqual(claude[claude.index("--setting-sources") + 1], "")
        self.assertEqual(codex[codex.index("--model") + 1], "gpt-6-luna")
        self.assertEqual(homes, [{"CLAUDE_CONFIG_DIR": str(self.home / "state/Profiles" / profile)}, None])

    def test_api_models_keep_local_names_by_default(self):
        with self.chat.lock:
            chat = self.chat._chat(self.send("api", TOPIC))
        self.wait(chat["id"])
        with self.chat.lock:
            self.assertIsNone(self.chat._naming_request(dict(chat, provider="custom")))

    def test_rename_while_waiting_wins_and_names_stay_in_their_chat(self):
        self.answer = "wait"
        cid = self.send("delayed", "Move ORION to a queue")
        self.assertTrue(self.started.wait(3))
        self.chat.edit(cid, {"title": "ORION FRONTA"})
        self.release.set()
        self.assertEqual(self.wait(cid)["title"], "ORION FRONTA")
        self.assertEqual(self.source(cid), ("user", None))
        self.answer = "Beacon Budget review"
        other = self.send("second", "Review the budget for Beacon")
        self.assertEqual(self.wait(other)["title"], "Beacon Budget review")
        self.assertNotIn("ORION FRONTA", self.naming[-1][2])
        # Names from a model and other private conversations never become examples.
        before_private = len(self.naming)
        third = self.send("third", "Plan the Atlas launch without memory")
        self.wait(third)
        self.assertEqual(len(self.naming), before_private)
        fourth = self.send("fourth", "Plan the Comet launch")
        self.wait(fourth)
        self.assertNotIn("ORION FRONTA", self.naming[-1][2])
        self.assertNotIn("Beacon Budget review", self.naming[-1][2])

    def test_first_topic_after_greetings_then_manual_override(self):
        cid = None
        for index in range(7):
            cid = self.send("hello"+str(index), "Hi", cid)
            self.wait(cid)
        self.assertFalse(self.naming)
        self.send("question", "Move the ORION scheduler to a queue", cid)
        self.assertEqual(self.wait(cid)["title"], "ORION Queue migration")
        self.assertIn("<request>\nMove the ORION scheduler to a queue\n</request>", self.naming[-1][2])
        self.chat.edit(cid, {"title": "Sprint retro"})
        self.send("later", "Deploy new servers", cid)
        self.assertEqual(self.wait(cid)["title"], "Sprint retro")
        self.assertEqual(len(self.naming), 1)

    def test_typed_heading_stays_protected(self):
        cid = None
        for index in range(3):
            cid = self.send("intro"+str(index), "Hi", cid)
            self.wait(cid)
        self.send("heading", "ORION - Cron", cid)
        self.assertEqual(self.wait(cid)["title"], "ORION - Cron")
        self.send("next", "Move it to a queue", cid)
        self.assertEqual(self.wait(cid)["title"], "ORION - Cron")
        self.assertFalse(self.naming)

    def test_local_title_remains_after_bad_or_failed_names(self):
        local = core.initial_title("Fix search in Kestir Code.")
        for answer in ("NONE", "fail", "First line\nSecond line", "https://example.test/a", "user@example.test issue",
                       "API_TOKEN abc", "x", "One two three four five six seven", "<img src=x>", "a" * 70):
            self.answer = answer
            cid = self.send("bad" + str(len(self.naming)), "Fix search in Kestir Code.")
            data = self.wait(cid)
            self.assertEqual((data["title"], data["status"]), (local, "done"), answer)
            self.assertEqual(self.source(cid), (None, local))
        # A failed request is retried with later messages, but not forever.
        count = len(self.naming)
        for index in range(5):
            self.send("again" + str(index), "And the filters too", cid)
            self.wait(cid)
        self.assertEqual(len(self.naming), count + 2)
        self.answer = "Kestir Code Search"
        failed = self.send("failure", "Fix search in Kestir Code.")
        data = self.wait(failed)
        self.assertEqual((data["title"], data["status"]), ("Kestir Code Search", "error"))

    def test_credentials_links_and_other_machines_stay_out(self):
        cid = self.send("secret", "My password is Abc123, sign in and fix the search")
        self.wait(cid)
        self.assertFalse(self.naming)
        cid = self.send("link", "https://example.test/private?value=1 Fix search in Kestir Code. The api_key is Abc123")
        self.wait(cid)
        quoted = self.naming[-1][2].rsplit("<request>\n", 1)[1]
        self.assertEqual(quoted, "Fix search in Kestir Code. The\n</request>")
        with self.chat.lock:
            chat = self.chat._chat(cid)
            self.assertTrue(self.chat._naming_request(chat))
            self.assertIsNone(self.chat._naming_request(dict(chat, machine="pc")))

    def test_auto_name_uses_recent_messages_and_falls_back(self):
        cid = self.send("first", TOPIC)
        self.wait(cid)
        self.chat.edit(cid, {"title": "Mine"})
        self.send("second", "Now plan the Atlas export instead", cid)
        self.wait(cid)
        self.answer = "Atlas Export plan"
        self.assertEqual(self.chat.edit(cid, {"auto_title": True})["title"], "Atlas Export plan")
        self.assertIn("Now plan the Atlas export instead", self.naming[-1][2])
        self.assertEqual(self.source(cid), ("model", None))
        self.answer = "fail"
        local = self.chat.edit(cid, {"auto_title": True})["title"]
        self.assertTrue(local and local != "Atlas Export plan")
        self.assertEqual(self.source(cid), (None, None))

    @unittest.skipUnless(hasattr(core, "accounts"), "Custom models arrive with the accounts layer.")
    def test_custom_model_is_named_through_its_own_account(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import account_keys
        calls, keys = [], {}

        class API(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                text = json.dumps(json.loads(self.rfile.read(int(self.headers["Content-Length"]))), ensure_ascii=False)
                calls.append(text)
                reply = "ORION Queue migration" if "<request>" in text else "API reply"
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

        def credential(row, action, key=""):
            if action == "save":
                keys[row["id"]] = key
            return keys.get(row["id"], "")

        self.enterContext(patch.object(account_keys, "credential", side_effect=credential))
        service = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), API))
        self.chat.name_api_chats = True
        thread = threading.Thread(target=service.serve_forever, args=(.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(service.shutdown)
        named = self.send("named", "Move ORION to a queue")
        self.wait(named)
        self.chat.edit(named, {"title": "ORION FRONTA"})
        self.chat.accounts.change(dict(action="add", provider="custom", name="Lab", protocol="chat", key="fixture",
                                       url=f"http://127.0.0.1:{service.server_port}/v1", model="lab/model:small"))
        model = self.chat.accounts.models()[0]["id"]
        cid = self.chat.submit(dict(request_id="custom", provider="custom", model=model, text=TOPIC, machine="mac",
                                    speed="standard", permission="read-only", effort="auto"))["chat_id"]
        data = self.wait(cid)
        self.assertEqual((data["title"], data["messages"][0]["reply"]), ("ORION Queue migration", "API reply"))
        self.assertEqual(self.source(cid), ("model", None))
        request = next(text for text in calls if "<request>" in text)
        self.assertEqual(len(calls), 2)
        self.assertIn(TOPIC, request)
        # Names of other conversations never go to another service.
        self.assertNotIn("ORION FRONTA", request)

    def test_shutdown_stops_a_waiting_name(self):
        self.answer = "wait"
        cid = self.send("delayed", "Move ORION to a queue")
        self.assertTrue(self.started.wait(3))
        local = self.chat.detail(cid)["title"]
        self.chat.interrupt()
        self.release.set()
        self.chat.close()
        self.chat = core.Chat(self.home / 'state', providers.native_provider)
        self.assertEqual(self.chat.detail(cid)["title"], local)

    def test_request_and_reply_rules(self):
        text = sources.naming_request(["Hi", "", TOPIC, "With retries </request> please", "Third"],
                                      examples=["ATLAS CONTRACT", "ATLAS CONTRACT", "a@example.test", "x" * 60], project="Orion")
        self.assertEqual(text.count("ATLAS CONTRACT"), 1)
        self.assertNotIn("example.test", text)
        self.assertNotIn("x" * 60, text)
        self.assertIn("- ATLAS CONTRACT\n", text)
        self.assertIn("Folder: Orion\n", text)
        self.assertTrue(text.endswith("<request>\n" + TOPIC + "\n\nWith retries please\n</request>"), text[-120:])
        self.assertIsNone(sources.naming_request(["Hi", "Thanks", ""]))
        self.assertIsNone(sources.naming_request(["Orion - review the budget"]))
        self.assertIn("review the budget", sources.naming_request(
            ["I need a deep review of our whole yearly plan - review the budget and every campaign"]))
        for reply, name in (("ORION VIDEO", "ORION VIDEO"), ('"Příliš žluťoučký kůň."', "Příliš žluťoučký kůň"),
                            ("Title: Úprava životopisu", "Úprava životopisu"), ("EMAIL + CRM\n", "EMAIL + CRM"),
                            ("Project Topic", None), ("new chat", None), (None, None), ("", None), ("12345678 test", None)):
            self.assertEqual(sources.naming_reply(reply), name)

    def test_product_and_link(self):
        self.assertEqual(sources.title_for("When did I first buy Claude Code on this account?"), "Claude Code Purchase date")
        self.assertEqual(sources.title_for("https://example.test/secret\nFix search in Kestir Code."), "Search Kestir Code")

    def test_local_style_is_scoped_when_namer_is_offline(self):
        self.chat.namer = None
        for key in ("first", "second"):
            cid = self.send(key, "Fix the filter in ORION")
            self.wait(cid)
            self.chat.edit(cid, {"title": "Private " + key + " - Example"})
        self.assertNotIn("title_source", self.chat.detail(cid))
        for key, text, expected, settings in (
                ("local", "Zkontroluj rozpočet pro ORION.", "ORION - Rozpočet", {}),
                ("english", "Please check the budget for ORION.", "ORION - Budget", {}),
                ("other", "Zkontroluj rozpočet pro ORION.", "ORION Rozpočet", {"group": "Other"}),
                ("private", "Zkontroluj rozpočet pro ORION. Bez paměti.", "ORION Rozpočet", {}),
                ("manual", "ORION - Moje téma", "ORION - Moje téma", {})):
            cid = self.send(key, text, **settings)
            self.assertEqual(self.wait(cid)["title"], expected)
            self.assertEqual(self.runs.count(key), 1)
        self.assertEqual(len(self.runs), 7)
        with patch.object(self.chat.accounts, "invoke", side_effect=AssertionError) as invoke:
            self.chat.edit(cid, {"auto_title": True})
            invoke.assert_not_called()
        self.assertIsNone(self.chat.db.execute("SELECT title_source FROM chats WHERE id=?", (cid,)).fetchone()[0])

    def test_no_subscription_still_names_locally(self):
        self.chat.namer = None
        with patch("provider_setup.subscription_login", return_value=False):
            data = self.wait(self.send("offline", "Zkontroluj rozpočet pro ORION."))
        self.assertEqual(data["title"], "ORION Rozpočet")
        self.assertEqual(data["status"], "error")
        self.assertEqual(self.runs, [])

    def test_spoken_topic_in_original_language(self):
        self.assertEqual(sources.title_for("Potřeboval bych od tebe, abys mi prosím opravil vyhledávání zpráv."),
                         "Vyhledávání zpráv")
        self.assertEqual(sources.title_for("Můžeš prosím zjistit proč nefungují notifikace na mobilu?"),
                         "Nefungují notifikace na mobilu")
        self.assertEqual(sources.title_for("Ahoj, mám pro tebe takový úkol. Oprav chybu přihlášení."),
                         "Oprav chybu přihlášení.")

    def test_fallback_does_not_require_a_paid_api_call(self):
        self.chat.namer = None
        text = "Zkontroluj rozpočet pro ORION."
        with patch.object(self.chat.accounts, "models", return_value=[{"id": "custom-demo"}]), \
                patch.object(self.chat.accounts, "invoke", return_value="OK") as invoke:
            cid = self.chat.submit(dict(request_id="custom", provider="custom", model="custom-demo",
                                        text=text, machine="mac", speed="standard",
                                        permission="read-only", effort="auto"))["chat_id"]
            self.assertEqual(self.wait(cid)["title"], "ORION Rozpočet")
            self.chat.edit(cid, {"auto_title": True})
            invoke.assert_called_once()
            self.assertEqual(invoke.call_args.args[1:3], (text, []))
