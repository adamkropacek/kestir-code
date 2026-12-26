"""Model changes in the phone composer must apply to the next turn only."""
import os
from pathlib import Path
import threading
import unittest

from playwright.sync_api import expect
import test_browser
import test_phone_launch
import test_remote_ui


@unittest.skipIf(os.getenv("CODEX_SANDBOX") == "seatbelt", "No local browser")
class PhoneFollow(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    paired = test_phone_launch.PhoneLaunch.paired
    phone = test_remote_ui.RemoteUI.phone

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append((model, text, options))
        if text == "Review the project":
            self.started.set()
            self.release.wait(24)
        return "Complete."

    def test_mobile_switch(self):
        self.started, self.release = threading.Event(), threading.Event()
        with self.paired() as (page, service):
            service.models.append(dict(id="other-model", name="Other model", efforts=["medium", "high"]))
            service.claude_models = [dict(id="sonnet", name="Sonnet", efforts=["medium"]),
                                     dict(id="opus", name="Opus", efforts=["medium", "high"])]
            page.evaluate("kestir.loadModels()")
            p = page.locator

            def submit(text):
                p("#message").fill(text)
                with page.expect_response("**/api/messages") as res:
                    p("#send").tap()
                self.assertTrue(res.value.ok, res.value.status)
                return res.value.json()

            try:
                cid = submit("Review the project")["chat_id"]
                self.assertTrue(self.started.wait(3))
                expect(p("#phone-destination")).to_be_hidden()
                expect(p("#provider")).to_be_enabled(timeout=2500)
                p("#model").select_option("other-model")
                p("#provider").select_option("claude")
                p("#model").select_option("opus")
                p("#message").fill("Use Opus")
                p("#quick-new").tap()
                page.evaluate("id=>kestir.openChat(id)", cid)
                expect(p("#message")).to_have_value("Use Opus")
                expect(p("#model")).to_have_value("opus")
                for width in (320, 390, 430):
                    page.set_viewport_size(dict(width=width, height=844))
                    for selector in ("#provider", "#model"):
                        self.assertTrue(p(selector).evaluate("""e=>{
                            const r=e.getBoundingClientRect();
                            return r.left>=0 && r.right<=innerWidth && r.width>=60 &&
                              document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e
                        }"""))
                    if os.getenv("QA_PHONE"):
                        page.screenshot(path=Path(os.environ["QA_PHONE"])/f"phone-{width}.png")
                ack = submit("Use Opus")
                self.assertEqual(ack["chat_id"], cid)
                self.assertEqual(service.receipt(ack["request_id"])["status"], "queued")
                self.assertEqual(len(self.calls), 1)
            finally:
                self.release.set()
            expect(p(".reply")).to_have_count(2, timeout=8000)
            expect(p("#provider")).to_have_value("claude")
            expect(p("#model")).to_have_value("opus")
            p("#provider").select_option("codex")
            expect(p("#model")).to_have_value("other-model")
            self.assertEqual(submit("Switch back")["chat_id"], cid)
            expect(p(".reply")).to_have_count(3, timeout=8000)
            self.assertEqual([(x[0], x[2]["model"]) for x in self.calls],
                             [("codex", ""), ("claude", "opus"), ("codex", "other-model")])
            for key in ("chat_id", "permission", "workspace", "machine"):
                self.assertEqual(len({x[2][key] for x in self.calls}), 1)
            self.assertEqual(self.errors, [])
