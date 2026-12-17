"""Reproduce slow draft restoration and lost acknowledgements on loopback only."""
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import providers
import test_browser


class UnsureDelivery(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))

    def test_slow_restore_keeps_both_drafts(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            server.chat.save_draft(dict(chat_id=None, provider="claude", text="PC draft",
                                        machine="pc", permission="read-only"))
            p.add_init_script("""{
                const real=window.fetch;
                window.fetch=async (url, opts)=>{
                  const response=await real(url,opts);
                  if(url==='/api/drafts' && !opts?.method)
                    await new Promise(resolve=>{window.releaseDrafts=resolve});
                  return response;
                };
            }""")
            p.reload()
            p.wait_for_function("() => !!window.releaseDrafts")
            q = p.locator
            expect(q("#message")).not_to_be_editable(timeout=800)
            q("#new-chat").click()
            q("#message").fill("Separate message")
            p.evaluate("kestir.flushDrafts()")
            p.evaluate("window.releaseDrafts()")
            expect(q(".draft-open")).to_have_count(2)
            expect(q("#message")).to_have_value("Separate message")
            q(".draft-open").filter(has_text="PC draft").click()
            expect(q("#provider")).to_have_value("claude")
            expect(q("#machine")).to_have_value("pc")
            expect(q("#permission")).to_have_value("read-only")
            self.assertCountEqual([row["text"] for row in server.chat.drafts()["drafts"]],
                                  ["PC draft", "Separate message"])

    def test_failed_restore_can_be_retried_without_overwriting_the_draft(self):
        with self.site(self.playwright.chromium, 1150, 770) as (p, server):
            server.chat.save_draft(dict(chat_id=None, provider="claude", text="Still here"))
            p.route("**/api/drafts", lambda route: route.fulfill(status=500, json={"error":"Failed"}), times=1)
            p.reload()
            q = p.locator
            expect(q("#reload-drafts")).to_be_visible()
            expect(q("#message")).not_to_be_editable()
            q("#reload-drafts").click()
            expect(q("#message")).to_have_value("Still here")
            expect(q("#message")).to_be_editable()
            expect(q("#provider")).to_have_value("claude")
            self.assertFalse(self.requests)

    def lose_delivery(self, page, *, accepted):
        page.evaluate("""accepted=>{
          const real=window.fetch;
          window.uncertain=true;
          window.fetch=async (url,opts)=>{
            if(window.uncertain && url==='/api/messages') {
              if(accepted) await real(url,opts);
              throw new DOMException('timeout','AbortError');
            }
            if(window.uncertain && url.startsWith('/api/receipt/'))
              throw new DOMException('timeout','AbortError');
            return real(url,opts);
          };
        }""", accepted)

    def test_unknown_receipt_freezes_target_and_keeps_followup(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, server):
            q = p.locator
            self.lose_delivery(p, accepted=True)
            q("#provider").select_option("claude")
            q("#message").fill("First")
            p.evaluate("""()=>{
              document.getElementById('composer').requestSubmit();
              const field=document.getElementById('message');
              field.value='Second';
              field.dispatchEvent(new Event('input',{bubbles:true}));
            }""")
            expect(q("#notice")).to_contain_text("Delivery unconfirmed")
            for name in ("provider", "permission", "machine", "workspace", "attach", "send"):
                expect(q("#"+name)).to_be_disabled(timeout=800)
            expect(q("#message")).not_to_be_editable()
            q("#check-delivery").click()
            expect(q("#check-delivery")).to_be_enabled()
            p.evaluate("kestir.flushDrafts()")
            p.add_init_script("""{
              const real=window.fetch;
              window.uncertain=true;
              window.fetch=async (url, opts)=>{
                if(window.uncertain && url.startsWith('/api/receipt/'))
                  throw new DOMException('timeout','AbortError');
                return real(url,opts);
              };
            }""")
            p.reload()
            expect(q("#check-delivery")).to_be_visible()
            expect(q("#message")).to_have_value("First")
            expect(q("#message")).not_to_be_editable()
            expect(q("#provider")).to_be_disabled()
            p.evaluate("window.uncertain=false")
            q("#check-delivery").click()
            expect(q("#thread .reply")).to_have_count(1)
            expect(q("#message")).to_have_value("Second")
            expect(q("#message")).to_be_editable()
            p.evaluate("kestir.flushDrafts()")
            self.assertEqual([(t[0], t[1]) for t in self.calls], [("claude", "First")])
            self.assertEqual(len(self.requests), 1)
            self.assertEqual([row["text"] for row in server.chat.drafts()["drafts"]], ["Second"])

    def test_absent_receipt_unlocks_provider_without_sending(self):
        with self.site(self.playwright.chromium, 1150, 770) as (p, _):
            q = p.locator
            self.lose_delivery(p, accepted=False)
            q("#provider").select_option("claude")
            q("#message").fill("Not delivered")
            q("#send").click()
            expect(q("#check-delivery")).to_be_visible()
            p.evaluate("window.uncertain=false")
            q("#check-delivery").click()
            expect(q("#provider")).to_be_enabled()
            q("#provider").select_option("codex")
            self.assertFalse(self.requests)
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            self.assertEqual([(t[0], t[1]) for t in self.calls], [("codex", "Not delivered")])

    def test_edit_prompt_cannot_replace_unknown_receipt(self):
        with self.site(self.playwright.chromium, 1150, 770) as (p, server):
            q = p.locator
            with server.chat.lock, server.chat.db as db:
                db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('old','Test','codex',10)")
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,error)
                              VALUES ('sent','old',randomblob(32),'Old prompt',0,10,'error','Failed')""")
            p.evaluate("kestir.openChat('old')")
            expect(q(".recover-prompt")).to_be_visible()
            self.lose_delivery(p, accepted=False)
            q("#message").fill("Unconfirmed")
            q("#send").click()
            expect(q("#notice")).to_contain_text("Delivery unconfirmed")
            q(".recover-prompt").evaluate("button=>button.click()")
            expect(q("#message")).to_have_value("Unconfirmed", timeout=800)
            p.evaluate("window.uncertain=false")
            q("#check-delivery").click()
            expect(q("#message")).to_be_editable()
            self.assertEqual(self.requests, [])
            q(".recover-prompt").click()
            expect(q("#message")).to_have_value("Unconfirmed\n\nOld prompt")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            self.assertEqual(len(self.requests), 1)
