"""Composer queue with a blocked fake turn and a temporary loopback store."""
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import providers
import test_browser


class QueuePanel(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))
        catalog = [dict(id="gpt-6.3-astra", name="GPT-6.3-Astra", efforts=list(providers.CODEX_EFFORTS))]
        self.enterContext(patch.object(providers, "codex_models", return_value=catalog))

    def test_six_followups(self):
        prompts = ["Check links in the changelog", "Compare both versions", "Add a short example",
                   "Include a migration guide", "Run the checks again", "Summarize the changes"]
        with self.site(self.playwright.chromium, 1360, 850) as (p, _):
            q = p.locator
            q("#message").fill(test_browser.PROMPT)
            q("#send").click()
            expect(q("#thread [data-status=running]")).to_be_visible()
            bottom = q("#composer").bounding_box()["y"]
            for i, prompt in enumerate(prompts, 1):
                q("#message").fill(prompt)
                q("#send").click()
                expect(q("#queue-count")).to_have_text(f"{i} queued")
                self.assertAlmostEqual(q("#composer").bounding_box()["y"], bottom, delta=1)
            expect(q("#queue-list .truncate")).to_have_text(prompts)
            expect(q("#queue-list .queue-number")).to_have_text(list("123456"))
            expect(q(".queue-announcement")).to_have_text("6 queued")
            expect(q("#thread [data-status=queued]:visible")).to_have_count(0)
            expect(q("#thread [data-status=running]")).to_be_in_viewport()
            self.guard_view(p)
            p.get_by_role("button", name="Cancel queued message 3").click()
            expect(q("#queue-list .truncate")).to_have_text(prompts[:2] + prompts[3:])
            expect(q("#cancel-next")).to_be_enabled()
            q("#cancel-next").click()
            expect(q("#queue-preview")).to_have_text(prompts[1])
            expect(q("#queue-count")).to_have_text("4 queued")
            expect(q("#stop")).to_be_enabled()
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(len(self.requests), 7)
            q("#stop").click()
            expect(q("#queued")).to_be_hidden()
            expect(q("#thread .reply")).to_have_count(4)
            remaining = [prompts[1], *prompts[3:]]
            self.assertEqual([c[1] for c in self.calls], [test_browser.PROMPT, "\n\n---\n\n".join(remaining)])
            self.assertEqual(len(self.requests), 7)

    def test_phone_expansion_and_safe_text(self):
        with self.site(self.playwright.webkit, 320, 640) as (p, _):
            q = p.locator
            q("#message").fill(test_browser.PROMPT)
            q("#send").tap()
            expect(q("#thread [data-status=running]")).to_be_visible()
            prompt = "<b>Show the original</b>\n" + "longtext" * 50
            for i, text in enumerate([prompt, "Another request", "Third", "Fourth", "Fifth", "Last"], 1):
                q("#message").fill(text)
                q("#send").tap()
                expect(q("#queue-count")).to_have_text(f"{i} queued")
                if i == 1:
                    self.guard_view(p)
            expect(q("#queue-list li").last).to_be_in_viewport()
            expect(q("#queue-list b")).to_have_count(0)
            # Stand in for a long streaming answer, then fold and unfold the panel.
            q("#thread [data-status=running]").evaluate("""turn => {
                turn.appendChild(document.createElement('div')).style.height='1200px';
                const feed = document.querySelector('#messages');
                feed.scrollTop = feed.scrollHeight;
            }""")
            q("#queue-toggle").tap()
            q("#queue-toggle").tap()
            feed = q("#messages")
            # The bottom position is restored by a resize observer in the next frame.
            p.wait_for_function("()=>{const el=document.querySelector('#messages');"
                                "return el.scrollHeight-el.scrollTop-el.clientHeight<=1}", timeout=1000)
            self.assertLessEqual(feed.evaluate("el=>el.scrollHeight-el.scrollTop-el.clientHeight"), 1)
            feed.evaluate("el=>el.scrollTop=100")
            first = q("#queue-list .queue-read").first
            first.tap()
            expect(first).to_have_attribute("aria-expanded", "true")
            self.assertEqual(q("#queue-preview").text_content(), prompt)
            self.assertGreater(first.bounding_box()["height"], 72)
            self.assertTrue(q("#queue-list").evaluate("el=>el.scrollWidth===el.clientWidth"))
            q("#message").fill("Keep this draft")
            expect(first).to_have_attribute("aria-expanded", "true")
            q("#queue-toggle").tap()
            expect(q("#queue-list")).to_be_hidden()
            expect(q("#queue-toggle")).to_contain_text("Last")
            q("#queue-toggle").tap()
            expect(q("#queue-list")).to_be_visible()
            self.assertAlmostEqual(feed.evaluate("el=>el.scrollTop"), 100, delta=1)
            expect(q("#message")).to_have_value("Keep this draft")
            self.assertEqual(len(self.requests), 7)
            self.assertEqual(len(self.calls), 1)
            q("#stop").tap()
            expect(q("#queued")).to_be_hidden()
