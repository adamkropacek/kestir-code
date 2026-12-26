"""Lost responses, repeated failures, relaunch and autosave races, fake providers only."""
from playwright.sync_api import expect
import unittest

import events
import mobile
import test_browser


class Delivery(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def intercept(self, page, mode):
        page.evaluate("""mode => {
          const real=window.fetch;
          window.mode=mode;
          window.fetch=async (url, opts)=>{
            if(url==='/api/messages') {
              if(window.mode==='lost') {
                await real(url,opts);
                throw new DOMException('timeout','AbortError');
              }
              if(window.mode==='failure') {
                await new Promise(resolve=>setTimeout(resolve,300));
                return new Response('{"error":"Not sent"}',{status:500});
              }
            }
            if(url==='/api/drafts' && opts?.method==='POST' && window.mode==='draftfail')
              throw new TypeError('Failed to fetch');
            return real(url,opts);
          }
        }""", mode)

    def fail_with_followup(self, p, text):
        p.evaluate("""text=>{
          document.getElementById('composer').requestSubmit();
          const field=document.getElementById('message');
          field.value=text;
          field.dispatchEvent(new Event('input',{bubbles:true}));
        }""", text)
        expect(p.locator("#notice")).to_contain_text("Not sent")
        expect(p.locator("#message")).to_have_value("FIRST")
        p.evaluate("window.kestir.flushDrafts()")

    def test_lost_confirmation_after_elevated_permission(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            self.intercept(p, "lost")
            p.select_option("#permission", "bypass")
            p.fill("#message", "FIRST")
            p.press("#message", "Enter")
            expect(p.locator("#thread .reply")).to_have_count(1)
            expect(p.locator("#message")).to_have_value("")
            expect(p.locator("#permission")).to_have_value("bypass")
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(server.chat.drafts()["drafts"], [])

    def test_two_failures_and_relaunch(self):
        with self.site(self.playwright.chromium, 1150, 770) as (p, server):
            self.intercept(p, "failure")
            p.fill("#message", "FIRST")
            self.fail_with_followup(p, "SECOND")
            self.fail_with_followup(p, "THIRD")
            self.assertEqual(server.chat.drafts()["drafts"][0]["held"], "SECOND\nTHIRD")
            p.evaluate("sessionStorage.clear()")
            p.reload()
            expect(p.locator("#message")).to_have_value("FIRST")
            p.press("#message", "Enter")
            expect(p.locator("#thread .reply")).to_have_count(1)
            expect(p.locator("#message")).to_have_value("SECOND\nTHIRD")
            self.assertEqual([r[1] for r in self.calls], ["FIRST"])

    def test_failed_autosave_flushes_when_back_online(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            self.intercept(p, "draftfail")
            p.fill("#message", "Persist me")
            expect(p.locator("#notice")).to_contain_text("not saved")
            p.evaluate("window.mode='ok'")
            p.evaluate("window.kestir.flushDrafts()")
            self.assertEqual(server.chat.drafts()["drafts"][0]["text"], "Persist me")

    def test_late_autosave_and_receipt_namespaces(self):
        with self.site(self.playwright.webkit, 1150, 770) as (_, server):
            chat=server.chat
            draft=dict(chat_id=None, text="FIRST", provider="codex")
            chat.save_draft(draft)
            ack=chat.submit(dict(draft, request_id="r1"))
            chat.save_draft(dict(draft, request_id="r1"))
            self.assertEqual(chat.drafts()["drafts"], [])
            self.assertEqual(chat.receipt("r1")["chat_id"], ack["chat_id"])
            self.assertFalse(mobile.chat_route(chat, "/api/receipt/r1", None)["accepted"])
            chat.save_draft(draft)
            mobile.chat_route(chat, "/api/messages", dict(draft, request_id="r1"))
            self.assertTrue(mobile.chat_route(chat, "/api/receipt/r1", None)["accepted"])
            self.assertEqual(chat.drafts()["drafts"][0]["text"], "FIRST")


    def test_unicode_deltas_and_idle_changes(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            self.assertEqual(p.evaluate("kestir.api('changes/0-0')"), {"changed": False})
            p.select_option("#permission", "read-only")  # This turn also streams to the paired phone.
            p.fill("#message", test_browser.PROMPT)
            p.press("#message", "Enter")
            expect(p.locator("[data-status=running]")).to_have_count(1)
            options = self.calls[0][-1]
            def add(text):
                events.progress(options, {"type": "stream_event", "event": {"type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": text}}})
            add("🌲kůň")
            expect(p.locator(".live")).to_have_text("🌲kůň")
            add(" + ł")
            expect(p.locator(".live")).to_have_text("🌲kůň + ł")
            partial = mobile.chat_route(server.chat, "/api/progress/"+options["request_id"]+"/since/4", None)
            elapsed, silent = partial.pop("elapsed_s"), partial.pop("silent_s")
            self.assertIs(type(elapsed), int)
            self.assertIs(type(silent), int)
            self.assertGreaterEqual(elapsed, silent)
            self.assertGreaterEqual(silent, 0)
            self.assertEqual(partial, {"status": "running", "append": True, "offset": 8, "text": " + ł"})
            events.progress(options, {"type": "item.completed", "item": {"type": "agent_message", "text": "New snapshot"}})
            expect(p.locator(".live")).to_have_text("New snapshot")
            self.assertEqual(p.evaluate("kestir.api('changes/0-0')"), {"changed": True})
            stamp = "1-" + str(server.chat.list_chats()["chats"][0]["updated_at"])
            self.assertFalse(mobile.chat_route(server.chat, "/api/changes/"+stamp, None)["changed"])
            p.click("#stop")
            expect(p.locator("[data-status=stopped]")).to_have_count(1)
            self.assertTrue(mobile.chat_route(server.chat, "/api/changes/"+stamp, None)["changed"])
