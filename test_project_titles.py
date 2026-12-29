"""Automatic chat titles are derived locally from synthetic prompts."""
from pathlib import Path
import tempfile
import unicodedata
import unittest

from unittest.mock import patch

import core
from sources import conversation_title, title_for


class ProjectTitles(unittest.TestCase):
    def test_first_concrete_request_wins(self):
        intro = ["", "Hi there!", "https://example.test/hidden?value=x", "Could you take a look?"]
        prompts = intro + ["Please fix search in Kestir Code."]
        self.assertEqual(conversation_title(prompts, project="Orion"), "Search Kestir Code")
        self.assertEqual(conversation_title(["Fix filters.", "Add search in Kestir Code."], project="Orion"),
                         "Orion Filters")
        self.assertEqual(conversation_title(["Kestir Code", "Update the sidebar."]), "Kestir Code Sidebar")
        self.assertEqual(conversation_title(intro + ["OK", "Fix search in Kestir Code."]), "Search Kestir Code")
        self.assertEqual(conversation_title([]), "Chat")

    def test_spoken_requests_and_project_context(self):
        for prompt, expected in (
            ("Hello! I need your help with something. Could you fix search in Kestir Code?", "Search Kestir Code"),
            ("I have a quick question. Why are no campaigns running for GREEN TREE?", "GREEN TREE No running campaigns"),
            ("Hey, please fix automatic chat naming in Kestir Code.", "Kestir Code Automatic chat titles"),
            ("Please prepare a presentation about ocean currents, with notes.", "Ocean currents Presentation"),
            ("Could you add token analytics to Kestir Code?", "Token analytics Kestir Code"),
            ("Project Orion. Fix the sidebar.", "Orion Sidebar"),
            ("Hey, how are you? I have a question, can you fix search in Kestir Code?", "Search Kestir Code"),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(title_for(prompt, project="Other"), expected)
                self.assertEqual(conversation_title(["[Image attached]", prompt], project="Other"), expected)

    def test_token_metrics_are_not_credentials(self):
        self.assertEqual(title_for("Check token usage.", project="Orion"), "Orion Token usage")
        self.assertEqual(title_for("Review token analytics."), "Review token analytics.")
        for secret in ("token: sample", "token=sample", "token sample", "API_TOKEN analytics-hidden",
                       "token analytics-hidden", "Bearer sample", "https://example.test/hidden"):
            with self.subTest(secret=secret):
                self.assertEqual(title_for("Check " + secret), "Check")
                self.assertEqual(conversation_title([secret, "Fix search in Kestir Code."]), "Search Kestir Code")
                self.assertEqual(conversation_title(["Add token analytics " + secret], project="Orion"),
                                 "Orion Token analytics")

    def test_project_and_topic(self):
        for prompt, expected in (
            ("Prepare a presentation on water on Mars.", "Water on Mars Presentation"),
            ("Please review the contract for Project Orion.", "Orion Contract"),
            ("Fix search in KESTIR CODE.", "Search KESTIR CODE"),
            ("Orion: budget for May. More details later.", "Orion Budget for May"),
            ("Check documents for Café Luna.", "Documents Café Luna"),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(title_for(unicodedata.normalize("NFD", prompt), project="Other"), expected)

    def test_folder_is_only_a_fallback(self):
        self.assertEqual(title_for("Prepare proposal.", project="Orion"), "Orion Proposal")
        self.assertEqual(title_for("Fix filters.", project="kestir-code"), "Kestir Code Filters")
        for value in (None, "workspace", "/tmp/example", "1234567890abcdef", "API_TOKEN"):
            with self.subTest(value=value):
                self.assertEqual(title_for("Please update filters.", project=value), "Update filters.")
        self.assertEqual(title_for("", project="Orion"), "Screenshot")

    def test_private_context_is_excluded_before_detecting_names(self):
        for fragment in ("https://user:pass@example.test/a?q=b", "www.example.test", "foo@example.test",
                         "/tmp/EXAMPLE/private.txt", '"~/My Files/EXAMPLE.txt"', r"C:\Example\File.txt",
                         "API_TOKEN: example", "OPENAI_API_KEY = sample", "Bearer example", "sk-fake-token",
                         "password: example", "ghp_example", "x" * 50):
            with self.subTest(fragment=fragment):
                self.assertEqual(title_for("Check " + fragment), "Check")
                self.assertEqual(title_for(fragment), "Code")

    def test_generic_acronyms_do_not_become_projects(self):
        for prompt in ("Message from QA", "Fix UI", "Update PDF"):
            self.assertEqual(title_for(prompt), prompt)

    def test_compact_topics_and_explicit_heading(self):
        for prompt, expected in (
            ("Please configure account sync for BLUE SKY, then review the docs.", "Account sync BLUE SKY"),
            ("Please review the contract for Project Orion.", "Orion Contract"),
            ("Run research for UX ORBIT.", "UX ORBIT research"),
            ("Add iPhone backup for Nova.", "iPhone backup Nova"),
            ("Review API errors for LUMEN, then send me a detailed report.", "API errors LUMEN"),
            ("Help me write a blog article for ORION.", "Blog article ORION"),
            ("Please prepare RELEASE NOTES ORION", "RELEASE NOTES ORION"),
            ("Orion - Keep this exact heading!", "Orion - Keep this exact heading!"),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(title_for(prompt, project="Other"), expected)
                self.assertEqual(conversation_title(["Hi", prompt]), expected)

    def test_spoken_topic_after_an_introductory_clause(self):
        for prompt, expected in (
            ("Připadalo mi, že se pokazilo pojmenování sessions, oprav to.", "Názvy chatů"),
            ("mam pocit ze nefunguje automaticke pojmenovani relaci", "Automatické názvy chatů"),
            ("Ahoj! Zdá se mi, že se mi pokazilo vyhledávání zpráv, oprav to.", "Vyhledávání zpráv"),
            ("Přijde mi, že se v Kestir Code rozbilo ukládání obrázků.", "Kestir Code Ukládání obrázků"),
            ("Mám dojem, že to nefunguje. Oprav vyhledávání v Kestir Code.", "Vyhledávání Kestir Code"),
            ("I noticed that session names are broken.", "Chat titles"),
            ("It looks like automatic thread naming stopped working.", "Automatic chat titles"),
            ("Kde jsme skončili s tou opravou tiskárny, co ještě chybí?", "Opravou tiskárny"),
            ("Do CV bych chtěl přidat pracovní zkušenosti.", "CV Pracovní zkušenosti"),
        ):
            with self.subTest(prompt=prompt):
                self.assertEqual(title_for(prompt), expected)
                self.assertEqual(conversation_title(["Ahoj", unicodedata.normalize("NFD", prompt), "Other task"]), expected)

    def test_intro_does_not_override_real_subject_heading_or_privacy(self):
        self.assertEqual(title_for("Přišlo mi vyúčtování."), "Přišlo mi vyúčtování.")
        self.assertEqual(title_for("Přišlo mi - Vlastní název"), "Přišlo mi - Vlastní název")
        self.assertEqual(title_for("Chybí název souboru v chatu"), "Chybí název souboru v chatu")
        self.assertEqual(title_for("Show file names in chat"), "Show file names in chat")
        self.assertEqual(title_for("Přišlo mi, že se rozbilo to pojmenování Sessions heslo: sample"), "Názvy chatů")
        self.assertEqual(conversation_title(["Něco se rozbilo.", "Oprav filtry."], project="Orion"), "Orion Filtry")

    def test_title_limit(self):
        title = title_for("Orion - " + "check exports " * 4000, limit=32)
        self.assertTrue(title.startswith("Orion - "))
        self.assertTrue(title.endswith("…"))
        self.assertLessEqual(len(title), 32)
        self.assertLessEqual(len(title_for(("A" * 75 + " ") * 6000)), 48)

    def test_title_formatter_failure_does_not_expose_prompt(self):
        with patch("sources.title_for", side_effect=ValueError):
            self.assertEqual(core.initial_title("Fix /tmp/hidden/file"), "Chat")
            self.assertEqual(core.initial_title(""), "Screenshot")

    def test_new_parallel_and_renamed_chat(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        project = base / "Orion"
        project.mkdir()
        self.enterContext(patch("providers.WORKSPACE", base / "Workspace"))
        self.enterContext(patch("providers.codex_models", return_value=[]))
        self.enterContext(patch("providers.claude_models", return_value=[]))
        chat = core.Chat(base / "state", lambda *args, **kwargs: "ok")
        self.addCleanup(chat.close)
        wid = chat.register_workspace(project)["id"]
        request = dict(provider="codex", workspace_id=wid, request_id="first", text="Prepare proposal.")
        cid = chat.submit(request)["chat_id"]
        self.assertEqual(chat.detail(cid)["title"], "Orion Proposal")
        chat.edit(cid, {"title": "Custom title"})
        self.assertEqual(chat.submit(request)["chat_id"], cid)
        chat.submit(dict(provider="codex", chat_id=cid, request_id="again", text="Fix filters."))
        child = chat.submit(dict(provider="codex", chat_id=cid, request_id="parallel",
                                 text="Review contract.", delivery="parallel"))["chat_id"]
        self.assertEqual(chat.detail(child)["title"], "Orion Contract")
        self.assertEqual(chat.detail(cid)["title"], "Custom title")
        self.assertEqual(len(chat.list_chats()["chats"]), 2)
