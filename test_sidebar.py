"""Sidebar migration and actual interactions, isolated synthetic data only."""
import json
import time
import unittest
from unittest.mock import patch
from playwright.sync_api import expect

import extensions
import migrate_sessions
import migrate_sidebar
import schedules
import test_browser


class Sidebar(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    snap = staticmethod(test_browser.BrowserTest.snap)
    setUp = test_browser.BrowserTest.setUp

    def test_multiple_drafts_reload_discard_and_send(self):
        with self.site(self.playwright.webkit, 1320, 860) as (p,server):
            q=p.locator
            for i in range(4):
                q("#message").fill("Unsent "+str(i))
                q("#new-chat").click()
                expect(q("#message")).to_have_value("")
            p.evaluate("kestir.flushDrafts()")
            self.assertEqual(len(server.chat.drafts()["drafts"]),4)
            self.assertFalse(server.chat.list_chats()["chats"])
            p.reload()
            expect(q("#draft-section .draft-open")).to_have_count(3)
            q(".draft-expand").click()
            expect(q("#draft-section .draft-open")).to_have_count(4)
            q(".draft-open").filter(has_text="Unsent 2").click()
            expect(q("#message")).to_have_value("Unsent 2")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            expect(q(".draft-open")).to_have_count(3)
            q(".draft-delete").first.click()
            q("#keep-draft").click()
            expect(q(".draft-open")).to_have_count(3)
            q(".draft-delete").first.click()
            q("#delete-draft").click()
            expect(q(".draft-open")).to_have_count(2)
            p.evaluate("kestir.flushDrafts()")
            self.assertEqual(len(server.chat.drafts()["drafts"]),2)
            self.assertEqual(len(self.calls),1)
            self.assertEqual(self.calls[0][1],"Unsent 2")

    def test_import_mapping_and_loops(self):
        with patch("core.socket.gethostname",return_value="MacBook-Pro.local"), self.site(self.playwright.webkit, 1440, 900) as (p,server):
            now=int(time.time()*1000)
            q=p.locator
            rows=[dict(id="sid"+str(i),agentId="codex" if i%2==0 else "claude",
                title=name,updatedAt=now-600000*i) for i,name in enumerate([
                  "Desktop release","Audit the agent tree","Polish the composer","Preview a file",
                  "Check the export","Review local usage","Keyboard shortcuts","Branch layout",
                  "Sidebar widths","Test notifications","Review screenshots"])]
            catalogue={row["id"]:dict(sessionId=row["id"],active=i<5,meaningfulActivityAt=row["updatedAt"],
                path="/private/projects/Workspace") for i,row in enumerate(rows)}
            org={"pins":[dict(sessionId=rows[i]["id"],sortKey=str(n),pinnedAt=n) for n,i in enumerate((2,0,1))]}
            replicas={"new":dict(address=dict(kind="newSession",draftId="new"),materialized=True,updatedAt=now,
                localRawDocument=dict(target=dict(kind="newSession",authoring={"agentId":{"value":"claude"},
                    "directory":{"value":"/private/projects/Workspace"}}),composer=dict(text={"value":""}))),
                "text":dict(address=dict(kind="session",sessionId="sid0"),materialized=True,updatedAt=now,
                  localRawDocument=dict(target=dict(kind="session"),composer=dict(text={"value":"Kept reply"})))}
            with server.chat.lock, server.chat.db as db:
                db.execute("CREATE TABLE transferred(chat_id TEXT PRIMARY KEY, source_updated INTEGER,pages INTEGER,messages INTEGER,fingerprint TEXT,stored TEXT)")
                for row in rows:
                    migrate_sessions.save(db,row,[],0)
                data=(org,catalogue,replicas)
                self.assertEqual(migrate_sidebar.transfer(db,data,True)["pins"],3)
                self.assertTrue(migrate_sidebar.transfer(db,data,True)["already_imported"])
                self.assertFalse(db.execute("SELECT count(*) FROM turns").fetchone()[0])
            synthetic=[dict(id="safe"+str(i),name="Example task "+str(i),description="Scheduled verification",
                      host="Synthetic server",schedule="Every 6 h",enabled=True,state="succeeded",
                      lastRunAt=now-120000,nextRunAt=now+120000) for i in range(9)]
            extensions.enable_server_loops(server,fetch=lambda:json.dumps(dict(loops=synthetic,generatedAt=now)).encode())
            schedules.start(server)
            try:
                p.reload()
                expect(q(".draft-open")).to_have_text("Workspace")
                expect(q("#loops-count")).to_have_text("9 Active")
                expect(q("#chats .chat").first).to_contain_text("Polish the composer")
                expect(q("#chats .draft-mark")).to_have_count(1)
                q("#chats .chat").nth(1).click()
                expect(q("#message")).to_have_value("Kept reply")
                expect(q("#chats .list-heading")).to_have_count(1)
                expect(q("#chats .project-group").first).to_have_text("MacBook")
                expect(q("#chats .project-group").first).to_have_attribute("aria-expanded","false")
                expect(q("#conversations-label")).to_have_text("More environments")
                expect(q("#active-filter")).to_be_hidden()
                expect(q("#chats")).not_to_contain_text("At import")
                expect(q("#chats .chat")).to_have_count(11)
                self.assertLess(q("#draft-section").bounding_box()["y"],q("#chats .list-heading").first.bounding_box()["y"])
                self.assertLess(q("#chats .project-group").last.bounding_box()["y"],q("#conversation-heading").bounding_box()["y"])
                q("#show-loops").click()
                expect(q("[data-server-loop]")).to_have_count(9)
                expect(q("[data-loop]")).to_have_count(4)
                expect(q("#personal-loops .ls-primary")).to_have_text("New loop")
                q("#loop-filter input").fill("task 2")
                expect(q("[data-server-loop]")).to_have_count(1)
                q("#loop-filter input").fill("")
                self.snap(p,"sidebar")
                q("#personal-loops .ls-primary").click()
                expect(q("#personal-loops textarea")).to_be_visible()
                q("#close-panel").click()
                q(".draft-open").click()
                expect(q("#provider")).to_have_value("claude")
                expect(q("#permission")).to_have_value("read-only")
                q("#message").fill("New draft text")
                p.evaluate("kestir.flushDrafts()")
                self.assertFalse(self.calls)
            finally:
                schedules.stop(server)


    def test_unread_until_opened(self):
        with self.site(self.playwright.webkit, 1320, 860) as (p,server):
            store=server.chat
            cid=store.submit(dict(request_id="first",text="Could you fix model switching",provider="codex"))["chat_id"]
            store.edit(cid,dict(pinned=True))
            for rid in ("first","second"):
                if rid=="second":
                    store.submit(dict(chat_id=cid,request_id=rid,text="Next step",provider="codex"))
                with store.lock:
                    self.assertTrue(store.lock.wait_for(lambda: store.detail(cid)["status"]=="done",5))
                p.reload()
                row=p.locator(".chat[data-unread]")
                expect(row).to_have_count(1)
                expect(row.locator('.session-dot[data-state=done]')).to_be_visible()
                expect(row.locator(".truncate")).to_have_text("Fix model switching")
            store.mark_read(dict(chat_id=cid,request_id="first"))
            before=store.detail(cid)
            self.assertEqual(before["unread_request_id"],"second")
            self.snap(p,"sidebar-unread")
            row.click()
            expect(row).to_have_count(0)
            expect(p.locator('.chat .session-dot')).to_be_hidden()
            self.assertIsNone(store.detail(cid)["unread_request_id"])
            self.assertEqual(store.detail(cid)["updated_at"],before["updated_at"])
            p.reload()
            expect(p.locator(".chat")).to_have_count(1)
            expect(row).to_have_count(0)
            expect(p.locator('.chat .session-dot')).to_be_hidden()

    def test_environment_shortcuts_latest_and_archive(self):
        with self.site(self.playwright.webkit, 1280, 800) as (p,server):
            q=p.locator
            now=int(time.time()*1000)
            folder=self.root/"sample-project"
            folder.mkdir()
            wid=server.chat.register_workspace(folder)["id"]
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,provider,updated_at,workspace_id,group_name,source_project,
                                 source_active,source_seen,archived) VALUES (?,?,'codex',?,?,?,?,?,?,?)""",
                    [(f"sample{i}",f"Work {i}",now-60000*i,wid if i in (0,3) else "default",
                      "Design" if i in (1,4) else "", "ai" if i in (2,5) else None,
                      now if i==5 else None,now-60000*i if i in (2,5) else None,i>=50) for i in range(52)])
            p.reload()
            expect(q("#chats .chat")).to_have_count(50)
            expect(q("#archive-filter")).to_have_text("Archived (2)")
            expect(q("#conversation-heading")).not_to_contain_text("Archived")
            self.assertEqual(q("#chats .chat").evaluate_all("els=>els.slice(0,6).map(el=>el.dataset.chatId)"),
                             [f"sample{i}" for i in range(6)])
            project=q(".environment").filter(has_text="sample-project")
            project.locator(".project-group").click()
            expect(q("#chats .chat")).to_have_count(50)
            expect(q("#chats .chat").nth(1)).to_have_attribute("data-chat-id","sample3")
            expect(q("#chats .project-group").first).to_be_focused()
            project.locator(".project-group").press("Enter")
            expect(q("#chats .chat").nth(1)).to_have_attribute("data-chat-id","sample1")
            q(".more-environments").click()
            expect(q(".project-group").filter(has_text="Server")).to_be_visible()
            q(".more-environments").click()
            y=q("#archive-filter").bounding_box()["y"]
            offset=q("#chats").evaluate("el=>el.scrollTop=500")
            self.assertEqual(y,q("#archive-filter").bounding_box()["y"])
            q("#archive-filter").click()
            expect(q("#archive-filter")).to_have_attribute("aria-expanded","true")
            expect(q("#chats .chat")).to_have_count(2)
            expect(q(".environment")).to_have_count(0)
            q("#archive-filter").click()
            expect(q("#archive-filter")).to_have_attribute("aria-expanded","false")
            self.assertEqual(q("#chats").evaluate("el=>el.scrollTop"),offset)
            q("#message").fill("Keep this draft")
            project.hover()
            project.locator(".new-environment-chat").click()
            expect(q("#workspace")).to_have_value(wid)
            expect(q("#message")).to_have_value("")
            expect(q(".draft-open").filter(has_text="Keep this draft")).to_be_visible()
            q("#message").fill("Send in the selected workspace")
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            self.assertEqual(self.requests[-1]["workspace_id"],wid)
            self.assertEqual(self.requests[-1]["machine"],"mac")
            q(".draft-open").filter(has_text="Keep this draft").click()
            expect(q("#message")).to_have_value("Keep this draft")
