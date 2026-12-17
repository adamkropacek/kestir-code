"""Automatic chat titles and user overrides in isolated local databases."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import core
import test_browser


class AutomaticNaming(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("providers.WORKSPACE", self.base / "workspace"))
        self.enterContext(patch("providers.codex_models", return_value=[]))
        self.enterContext(patch("providers.claude_models", return_value=[]))

    def open(self):
        return core.Chat(self.base, lambda *args, **kwargs:"OK")

    def send(self, chat, key, text, cid=None, **extra):
        data = dict(request_id=key,provider="codex",text=text,**extra)
        if cid:
            data["chat_id"] = cid
        return chat.submit(data)["chat_id"]

    def test_follow_up_manual_override_and_restart(self):
        chat = self.open()
        try:
            cid = self.send(chat,"one","Hi")
            self.send(chat,"two","Orion - review search filters",cid)
            self.assertEqual(chat.detail(cid)["title"],"Orion - review search filters")
            self.assertNotIn("generated_title",chat.detail(cid))
            self.send(chat,"three","Beacon - check budget",cid)
            self.assertEqual(chat.detail(cid)["title"],"Orion - review search filters")
            chat.edit(cid,dict(title="My notes"))
        finally:
            chat.close()
        chat = self.open()
        self.addCleanup(chat.close)
        self.send(chat,"four","Atlas - test export",cid)
        self.assertEqual(chat.detail(cid)["title"],"My notes")
        self.assertEqual(chat.edit(cid,dict(auto_title=True))["title"],"Atlas - test export")
        self.send(chat,"five","Continue",cid)
        self.assertEqual(chat.detail(cid)["title"],"Atlas - test export")
        child = self.send(chat,"child","Comet - review installer",cid,delivery="parallel")
        self.assertEqual(chat.detail(child)["title"],"Comet - review installer")
        self.assertEqual(chat.detail(cid)["title"],"Atlas - test export")
        with self.assertRaises(core.Problem):
            chat.edit(cid,{"auto_title":True,"title":"Do not apply"})
        with self.assertRaises(core.Problem):
            chat.edit(cid,{"auto_title":1})

    def test_upgrade_clipped_and_image_chats_only(self):
        db = sqlite3.connect(self.base / "chat.sqlite3")
        with db:
            db.executescript("""CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,provider TEXT NOT NULL,updated_at INTEGER NOT NULL);
              CREATE TABLE turns(seq INTEGER PRIMARY KEY,request_id TEXT UNIQUE NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id),
                digest BLOB NOT NULL,text TEXT NOT NULL,has_image INTEGER NOT NULL,created_at INTEGER NOT NULL,status TEXT NOT NULL,reply TEXT,error TEXT);""")
            for key, title, first in [("old","Orion - review sea…","Orion - review search filters"),
                                      ("pic","Screenshot",""),("custom","Important notes…","First question")]:
                db.execute("INSERT INTO chats VALUES(?,?,'codex',100)",(key,title))
                for i,text in enumerate((first,"Beacon - release notes")):
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                               VALUES (?,?,randomblob(32),?,?,?,'done','OK')""",(key+str(i),key,text,not text,i+1))
        db.close()
        chat = self.open()
        self.addCleanup(chat.close)
        self.assertEqual(chat.detail("old")["title"],"Orion - review search filters")
        self.assertEqual(chat.detail("old")["updated_at"],100)
        self.assertEqual(chat.detail("pic")["title"],"Beacon - release notes")
        self.assertEqual(chat.detail("custom")["title"],"Important notes…")


class AutomaticNamingUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append((model, text, history, image, dict(options)))
        return ("Which part of the project should I check?" if text=="Hi" else
                "I checked the search filters. **Clear all** resets both the date and the status.")
    site = test_browser.BrowserTest.site

    def test_real_messages_header_sidebar_and_restart(self):
        with self.site(self.playwright.webkit, 1320, 800) as (page, server):
            q=page.locator
            for number, body in enumerate(("Hi", "Orion - review search filters"),1):
                q("#message").fill(body)
                q("#message").press("Enter")
                expect(q("#thread .reply")).to_have_count(number)
            name="Orion - review search filters"
            expect(q("#title")).to_have_text(name)
            expect(q("#chats .chat")).to_contain_text(name)
            q("#title").click()
            q("#title-input").fill("Orion - filter review")
            q("#title-input").press("Enter")
            expect(q("#title")).to_have_text("Orion - filter review")
            q("#title").click()
            if folder:=os.environ.get("KESTIR_ACTIONS_QA"):
                page.evaluate("theme('dark')")
                page.screenshot(path=Path(folder)/"auto-name.png", animations="disabled")
            q("#title-auto").click()
            expect(q("#title")).to_have_text(name)
            expect(q("#chats .chat")).to_contain_text(name)
            self.assertEqual(len(self.calls),2)
            page.reload()
            expect(q("#chats .chat")).to_contain_text(name)
