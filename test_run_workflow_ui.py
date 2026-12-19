"""One local desktop and one isolated phone conversation. No external traffic or model calls."""
import os
from pathlib import Path
import unittest
from playwright.sync_api import expect

import test_browser
import test_phone_launch
import test_remote_ui


@unittest.skipIf(os.environ.get("CODEX_SANDBOX")=="seatbelt", "No browser in a restricted session")
class IntegrityUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view
    paired = test_phone_launch.PhoneLaunch.paired
    phone = test_remote_ui.RemoteUI.phone

    def provider(self, model, text, history, image, cancel, *, options):
        self.assertEqual(model,"codex")
        self.calls.append((text,history))
        if text == "Review the release notes.":
            options["run_receipt"]["sources_reported"]=2
            options["run_receipt"].update(history_mode="resumed", hooks={"enabled": 3, "trusted": 2})
            return "I am waiting for the reviewer."
        if text == "Use the checked copy.":
            return "Can you confirm the release date?"
        return "The notes now show 18 December."

    def exercise(self, page, phone):
        loc=page.locator
        for i,(prompt,state) in enumerate([("Review the release notes.","incomplete"),
                                          ("Use the checked copy.","waiting"),
                                          ("18 December.","done")]):
            loc("#message").fill(prompt)
            if phone:
                loc("#send").tap()
            else:
                loc("#message").press("Enter")
            last=loc("#thread .turn").last
            expect(last).to_have_attribute("data-status",state,timeout=10000)
            expect(last.locator(".reply")).to_be_visible()
            if i==0:
                expect(last.locator(".queue-state")).to_contain_text("review result")
                if not phone:
                    expect(last.locator(".run-checks li").first).not_to_be_visible()
                    last.locator(".run-checks summary").click()
                    expect(last.locator(".run-checks li").first).to_be_visible()
                    expect(last.locator(".run-checks")).to_contain_text("Continued the same Codex thread")
                    expect(last.locator(".run-checks")).to_contain_text("2 of 3 enabled hooks")
                    last.locator(".run-checks summary").click()
                else:
                    expect(last.locator(".run-checks")).to_have_count(0)
                expect(last.locator(".resume-hint")).to_be_visible()
            if i==1:
                expect(last.locator(".queue-state")).to_contain_text("Reply below to continue")
            if i==2:
                expect(last.locator(".reply")).to_contain_text("18 December")
                expect(loc("#thread .turn[data-status=waiting] .queue-state")).not_to_be_visible()
                expect(loc("#thread .resume-hint")).not_to_be_visible()
                expect(loc("#thread .past-run")).to_contain_text("Previous run ended without a review result.")
                expect(loc("#thread .past-run")).to_be_visible()
                expect(loc("#thread .turn[data-status=incomplete] .queue-state")).not_to_be_visible()
            self.guard_view(page)
            if os.environ.get("KESTIR_CHECK_SHOTS"):
                page.screenshot(path=Path(os.environ["KESTIR_CHECK_SHOTS"])/(
                    ("phone" if phone else "desktop")+"-"+state+".png"))
        self.assertEqual(len(self.calls),3)
        self.assertIn("reviewer",str(self.calls[-1][1]))

    def test_desktop(self):
        with self.site(self.playwright.chromium,1360,850) as (page,server):
            self.exercise(page,False)
            page.reload()
            page.locator(".chat").filter(has_text="Review the release notes").first.click()
            expect(page.locator("#thread .turn[data-status=incomplete]")).to_have_count(1)
            expect(page.locator("#thread .turn[data-status=waiting]")).to_have_count(1)
            self.assertEqual(len(self.calls),3)

    def test_phone(self):
        with self.paired() as (page,service):
            self.exercise(page,True)
