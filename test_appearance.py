"""Visual regression and keyboard checks with only synthetic conversations."""
import time
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import events
import test_browser


class Appearance(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view
    snap = staticmethod(test_browser.BrowserTest.snap)

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        hostname = patch("core.socket.gethostname", return_value="MacBook-Pro.local")
        hostname.start()
        self.addCleanup(hostname.stop)

    def test_original_brand_images(self):
        for engine in (self.playwright.webkit, self.playwright.chromium):
            with self.subTest(engine=engine.name), self.site(engine, 1280, 800) as (p, _):
                mark = p.locator("#sidebar .brand img.mark")
                expect(mark).to_be_visible()
                expect(mark).to_have_attribute("alt", "")
                self.assertEqual(mark.evaluate("""async el => {
                    await el.decode();
                    return [el.naturalWidth, el.naturalHeight, el.width, el.height];
                }"""), [128, 128, 31, 31])
                # Playwright cancels favicon.ico while request interception is active.
                # Use the real loopback handler and page policy for this image.
                expect(p.locator('link[rel="icon"]')).to_have_attribute("href", "/favicon.ico")
                p.context.unroute_all()
                self.assertTrue(p.evaluate("""async () => {
                    const icon = new Image();
                    icon.src = document.querySelector('link[rel="icon"]').href;
                    await icon.decode();
                    return icon.naturalWidth > 0;
                }"""))

    def test_reference_layout_and_pinning(self):
        with self.site(self.playwright.webkit, 1800, 1130) as (p, server):
            q = p.locator
            now = int(time.time() * 1000)
            titles = ["Release checklist", "Review changes", "Test the Mac build", "Update the documentation",
                      "Compare the two layouts", "Keyboard shortcuts", "Conversation search", "Upload a screenshot",
                      "Font sizes on iPhone", "Restore the last draft", "Desktop icons", "Stream longer replies",
                      "Sync status", "Monochrome icons", "Page through older messages", "Mobile navigation",
                      "Folder permissions", "Archive search", "Local previews", "Shortcut reference"]
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,provider,updated_at,parent_id,pinned,archived)
                                    VALUES (?,?,?,?,?,?,?)""",
                               [(f"sample{i}", title, "codex" if i%3!=1 else "claude", now-65000*i,
                                 "sample0" if i in (1, 2) else None, i in (3, 4), i==19)
                                for i, title in enumerate(titles)])
                db.executemany("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                                  VALUES (?,'sample0',randomblob(32),?,0,?,'done',?)""",
                               [("first-turn", "Review the changes to the conversation list.", now-480000,
                                 "The list now keeps pinned conversations at the top. Expand a conversation to see its branches.\n\n"
                                 "- The current chat stays selected while you scroll.\n- The sidebar remembers its width.\n"
                                 "- Each account shows session and weekly usage."),
                                ("second-turn", "What did you check on the Mac?", now-80000, test_browser.REPLY)])
            for name in ("command_execution", "file_change", "command_execution"):
                events.progress(dict(request_id="second-turn",chat_id="sample0"),
                                {"type":"item.started","item":{"type":name,"command":"never-show-this"}})
            p.evaluate("kestir.reload()")
            q("[data-chat-id=sample0]").click()
            expect(q("#relatives button")).to_have_count(3)
            expect(q("#thread .reply")).to_have_count(2)
            expect(q(".tool-steps summary")).to_have_text("Show all 3 actions")
            q(".tool-steps summary").click()
            expect(q(".tool-steps li")).to_have_text(["Run command", "Edit", "Run command"])
            self.assertNotIn("never-show-this",p.content())
            q(".tool-steps summary").click()
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#edit-chat").click()
            q("#edit-pin").check()
            q("#edit-save").click()
            expect(q("#edit-dialog")).to_be_hidden()
            expect(q("#chats .group").first).to_have_text("Pinned")
            expect(q("#chats .chat").first).to_have_attribute("data-chat-id","sample0")
            q("#chats .group").first.click()
            # A collapsed Pinned section leaves exactly one regular row for the active chat.
            expect(q("#chats .group").first).to_have_attribute("aria-expanded", "false")
            expect(q("#chats .chat[data-chat-id=sample0]")).to_have_count(1)
            expect(q("#chats [data-shortcut] [data-chat-id=sample0]")).to_have_count(0)
            expect(q("#thread .reply")).to_have_count(2)
            q("#chats .group").first.click()
            expect(q("#chats [data-child]")).to_have_count(2)
            p.evaluate("document.getElementById('dictate').hidden=false")
            for selector, prop, value in [("#sidebar","width",450),("header","height",42),
                                          ("#thread","width",818),("#composer","width",850),("#extra-tools","width",68),
                                          ("#composer","height",94),(".chat","height",34)]:
                self.assertAlmostEqual(q(selector).first.bounding_box()[prop], value,delta=1, msg=selector)
            self.guard_view(p)
            p.mouse.move(1,1)
            self.snap(p, "appearance")
            q("#message").fill("Review the pending changes")
            q("#new-chat").click()
            expect(q("#draft-section")).to_be_hidden()
            expect(q("#chats .draft-mark")).to_have_count(1)
            q("#message").fill("Prepare a release summary")
            q("#new-chat").click()
            expect(q("#draft-section")).to_be_visible()
            self.assertTrue(q("#chats").evaluate("""el => {
                const end=el.getBoundingClientRect().bottom;
                return Array.from(el.children).every(row=>{
                    const r=row.getBoundingClientRect();
                    return r.bottom<=end+.5 || r.top>=end-.5;
                });
            }"""))
            self.snap(p,"appearance-home")
            q("#draft-section .draft-open").click()
            expect(q("#message")).to_have_value("Prepare a release summary")
            q("[data-chat-id=sample0]").click()
            expect(q("#message")).to_have_value("Review the pending changes")
            expect(q("#draft-section")).to_be_visible()
            q("[data-chat-id=sample0]").click()
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#edit-chat").click()
            q("#edit-pin").uncheck()
            q("#edit-save").click()
            expect(q("#chats .chat").first).to_have_attribute("data-chat-id","sample3")
            q("[data-chat-id=sample1]").click()
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#edit-chat").click()
            q("#edit-pin").check()
            q("#edit-save").click()
            expect(q("#chats .chat").first).to_have_attribute("data-chat-id","sample1")
            expect(q("[data-chat-id=sample1]")).to_have_count(1)
            q("[data-chat-id=sample0]").click()
            expect(q("#thread .reply")).to_have_count(2)
            q("#theme").click()
            expect(q("html")).to_have_attribute("data-theme","light")
            q("#show-agents").click()
            expect(q("#panel-heading")).to_have_text("Subagents")
            self.snap(p, "appearance-light")

    def test_account_resets_and_refresh(self):
        with self.site(self.playwright.webkit, 1220, 820) as (p, server):
            q = p.locator
            report = test_browser.usage()
            server.usage_provider = lambda: report
            q("#usage .usage-row").first.click()
            expect(q("#account-body time")).to_have_count(4)
            expect(q("#account-body .remaining").first).to_have_text("in 1h")
            expect(q("#account-body time").first).to_have_attribute("datetime",
                p.evaluate("ms=>new Date(ms).toISOString()", report["codex"]["session"]["resetAtMs"]))
            expect(q("#account-body time").first).to_have_text(p.evaluate(
                "ms=>resetDate.format(ms)", report["codex"]["session"]["resetAtMs"]))
            self.snap(p, "accounts")
            q("#account-close").click()
            report["claude"]["session"]["resetAtMs"] = int(time.time()*1000)-1
            report["claude"]["weekly"]["usedPct"] = None
            q("#usage [data-provider=claude]").click()
            expect(q("#account-body time")).to_have_count(1)
            expect(q("#account-body .missing")).to_have_text("Reset time unavailable")
            expect(q("#account-body .unknown")).to_have_count(2)
            self.assertFalse(self.calls)

    def test_usage_states_and_escape(self):
        with self.site(self.playwright.webkit, 1280, 820) as (p, server):
            q = p.locator
            expect(q("#usage [role=progressbar]")).to_have_count(4)
            self.assertEqual(q("#usage .quota-track").evaluate_all(
                "els=>els.map(e=>e.getAttribute('aria-valuenow'))"),["12","31","9","22"])
            # A rounded end turns a 10% fill of this short track into a dot.
            self.assertEqual(q("#usage .quota-track").evaluate_all(
                "els=>els.map(e=>getComputedStyle(e,'::before').borderRadius)"),["0px"]*4)
            p.evaluate("""() => {
                usage.codex.session=null;
                usage.claude.session.usedPct=0;
                usage.claude.weekly.resetAtMs=Date.now()-1;
                renderUsage();
            }""")
            snapshot = p.evaluate("usage")
            server.usage_provider = lambda: snapshot
            expect(q("#usage .unknown")).to_have_count(2)
            expect(q("#usage [data-provider=claude] .session")).to_have_text("0%")
            expect(q("#usage [data-provider=codex] .session")).to_have_text("-")
            q("#usage [data-provider=codex]").click()
            expect(q("#account-body .quota-track")).to_have_count(2)
            expect(q("#account-body")).to_contain_text("No current reading")
            p.keyboard.press("Escape")
            expect(q("#account-details")).to_be_hidden()
            q("#message").fill("Still here")
            p.keyboard.press("Escape")
            expect(q("#message")).not_to_be_focused()
            expect(q("#message")).to_have_value("Still here")
            q("#permission").click()
            expect(q("#permission-menu")).to_be_visible()
            p.evaluate("window.kestir.escape()")
            expect(q("#permission-menu")).to_be_hidden()
            expect(q("#permission")).to_have_value("read-only")
            q("#toggle-search").click()
            q('#footer-settings').click()
            q("#show-activity").click()
            p.evaluate("window.kestir.escape()")
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("#search")).to_be_visible()
            p.keyboard.press("Escape")
            expect(q("#search")).to_be_hidden()
            expect(q("#sidebar")).to_be_visible()
            expect(q("#message")).to_have_value("Still here")
            self.assertFalse(self.calls)

    def test_narrow_controls(self):
        with self.site(self.playwright.webkit, 320, 640) as (p, _):
            q = p.locator
            q("#message").fill(test_browser.PROMPT)
            q("#send").click()
            expect(q("#stop")).to_be_visible()
            p.evaluate("document.getElementById('dictate').hidden=false")
            q("#message").fill("Continue editing")
            for width in (320,390,460,760,761,1061,1280):
                p.set_viewport_size(dict(width=width,height=640))
                self.guard_view(p)
                for before, after in (("#dictate","#stop"),("#stop","#send")):
                    left, right = q(before).bounding_box(), q(after).bounding_box()
                    self.assertGreaterEqual(right["x"]-left["x"]-left["width"],11)
                if width==320:
                    self.snap(p,"appearance-320")
            p.evaluate("window.kestir.escape()")
            expect(q("#stop")).to_be_visible()
            expect(q("#message")).to_have_value("Continue editing")
            self.assertFalse(self.cancelled.is_set())
            q("#stop").click()
            expect(q("#stop")).to_be_hidden()
