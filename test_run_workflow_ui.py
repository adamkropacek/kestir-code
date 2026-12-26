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
        if text == "Choose format":
            if self.structured:
                options["run_receipt"]["checks"]["input_question"]=True
                return "Choose a format\n1. PDF - Print\n2. HTML - Web"
            return "Which format should I use?\n1. PDF - Print\n2. HTML - Web"
        if text == "Wait for the report.":
            import events
            events.progress(options, {"type": "reply", "text": "The report is ready.", "complete": True})
            events.progress(options, {"type": "waiting_for_tools"})
            self.release.wait(15)
            events.progress(options, {"type": "turn.completed"})
            return "The report is ready."
        if text == "Update notes.":
            return "The notes could not be saved."
        if text in ("Check the file.", "Check again."):
            facts = options["run_receipt"]["checks"]
            if text == "Check the file.":
                facts["pending_tools"] = 1
            else:
                facts.update(late_tools=1, late_tool_failed=True)
            return "Here are the notes."
        if text == "Review the release notes.":
            options["run_receipt"]["sources_reported"]=2
            options["run_receipt"].update(history_mode="resumed", hooks={"enabled": 3, "trusted": 2})
            return "I am waiting for the reviewer."
        if text == "Use the checked copy.":
            return "Can you confirm the release date?"
        return "The notes now show 18 December."

    def exercise(self, page, phone):
        loc=page.locator
        for i,(prompt,answer) in enumerate([
                ("Review the release notes.", "I am waiting for the reviewer."),
                ("Use the checked copy.", "Can you confirm the release date?"),
                ("18 December.", "The notes now show 18 December.")]):
            loc("#message").fill(prompt)
            if phone:
                loc("#send").tap()
            else:
                loc("#message").press("Enter")
            last=loc("#thread .turn").nth(i)
            expect(last.locator(".reply")).to_have_text(answer,timeout=10000)
            expect(last.locator(".copy-reply")).to_be_visible()
            expect(loc("#thread .review-state, #thread .queue-state, #thread .resume-hint, #thread .past-run")).to_have_count(0)
            if i==0:
                if not phone:
                    expect(last.locator(".run-checks li").first).not_to_be_visible()
                    toggle=last.get_by_role("button",name="Run details")
                    expect(toggle).to_have_attribute("aria-expanded","false")
                    toggle.press("Enter")
                    expect(toggle).to_have_attribute("aria-expanded","true")
                    expect(last.locator(".run-checks li").first).to_be_visible()
                    expect(last.locator(".run-checks")).to_contain_text("Continued the same Codex thread")
                    expect(last.locator(".run-checks")).to_contain_text("2 of 3 enabled hooks")
                    toggle.click()
                    expect(last.locator(".run-checks")).to_be_hidden()
                else:
                    expect(last.locator(".run-checks")).to_have_count(0)
                    expect(last.locator(".run-details")).to_have_count(0)
            self.guard_view(page)
            if os.environ.get("KESTIR_CHECK_SHOTS"):
                page.screenshot(path=Path(os.environ["KESTIR_CHECK_SHOTS"])/(
                    ("phone" if phone else "desktop")+"-"+str(i)+".png"))
        self.assertEqual(len(self.calls),3)
        self.assertIn("reviewer",str(self.calls[-1][1]))

    def test_desktop(self):
        with self.site(self.playwright.chromium,1360,850) as (page,server):
            self.exercise(page,False)
            page.reload()
            page.locator(".chat").filter(has_text="Review the release notes").first.click()
            expect(page.locator("#thread .turn .reply")).to_have_count(3)
            expect(page.locator("#thread .queue-state, #thread .past-run, #thread .review-state")).to_have_count(0)
            self.assertEqual(len(self.calls),3)

    def test_phone(self):
        with self.paired() as (page,service):
            self.exercise(page,True)

    def check_choices(self, page):
        draft=page.locator("#message")
        draft.fill("Choose format")
        page.locator("#send").click()
        last=page.locator("#thread .turn").last
        expect(last.locator(".reply")).to_be_visible()
        expect(last.locator(".queue-state")).to_have_count(0)
        draft.fill("Title")
        button=last.locator(".draft-choices button").first
        expect(button).to_have_text("PDF")
        button.click()
        expect(draft).to_have_value("Title\n\n1. PDF")
        self.assertEqual(len(self.calls),1)
        self.guard_view(page)
        page.locator("#send").click()
        expect(page.locator("#thread .turn").nth(1).locator(".reply")).to_have_text("The notes now show 18 December.")
        self.assertEqual(len(self.calls),2)
        self.assertIn("Choose format",str(self.calls[-1][1]))
        self.assertIn("PDF - Print",str(self.calls[-1][1]))
        expect(page.locator(".draft-choices")).not_to_be_visible()

    def test_desktop_choices(self):
        self.structured=False
        with self.site(self.playwright.chromium,1360,850) as (page,server):
            self.check_choices(page)

    def test_phone_choices(self):
        self.structured=True
        with self.paired() as (page,service):
            self.check_choices(page)

    def tool_notice(self, page, phone):
        for i, prompt in enumerate(("Check the file.", "Check again.")):
            page.locator("#message").fill(prompt)
            if phone:
                page.locator("#send").tap()
            else:
                page.locator("#message").press("Enter")
            last = page.locator("#thread .turn").nth(i)
            expect(last.locator(".reply")).to_have_text("Here are the notes.")
            expect(last.locator(".copy-reply")).to_be_visible()
            expect(last.locator(".run-proposal")).to_have_count(0)
            expect(last.locator(".resume-hint, .queue-state")).to_have_count(0)
            self.guard_view(page)
            if os.environ.get("KESTIR_CHECK_SHOTS"):
                page.screenshot(path=Path(os.environ["KESTIR_CHECK_SHOTS"])/(
                    ("phone" if phone else "desktop")+"-"+"tool-"+str(i)+".png"))
        expect(page.locator("#thread .past-run")).to_have_count(0)
        self.assertEqual(len(self.calls), 2)

    def waiting_notice(self, page, phone):
        from threading import Event
        self.release = Event()
        page.locator("#message").fill("Wait for the report.")
        if phone:
            page.locator("#send").tap()
        else:
            page.locator("#message").press("Enter")
        turn = page.locator("#thread .turn").last
        try:
            expect(turn.locator(".queue-state")).to_contain_text("Waiting for tool results")
            expect(turn.locator(".queue-state")).to_be_visible()
            expect(turn.locator(".live")).to_contain_text("The report is ready.")
            if output := os.environ.get("KESTIR_CHECK_SHOTS"):
                page.screenshot(path=Path(output)/("waiting-phone.png" if phone else "waiting-tool.png"))
        finally:
            self.release.set()
        expect(turn).to_have_attribute("data-status", "done")
        expect(turn.locator(".queue-state")).to_have_count(0)
        expect(turn.locator(".reply")).to_have_text("The report is ready.")
        self.assertEqual(len(self.calls), 1)

    def test_waiting_notice_desktop(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            self.waiting_notice(page, False)

    def test_waiting_notice_phone(self):
        with self.paired() as (page, service):
            self.waiting_notice(page, True)

    def blocked_notice(self, page, phone):
        page.locator("#message").fill("Update notes.")
        if phone:
            page.locator("#send").tap()
        else:
            page.locator("#message").press("Enter")
        last = page.locator("#thread .turn").last
        expect(last.locator(".reply")).to_have_text("The notes could not be saved.")
        expect(last.locator(".blocked-step, .queue-state, .past-run, .resume-hint")).to_have_count(0)
        expect(last.locator(".copy-reply")).to_be_visible()
        if not phone:
            dot = page.locator("#chats .chat .session-dot").first
            expect(page.locator("#chats .chat[data-unread]")).to_have_count(0)
            expect(dot).to_be_hidden()
            page.reload()
            page.locator("#chats .chat").first.click()
            expect(last.locator(".reply")).to_have_text("The notes could not be saved.")
            expect(last.locator(".queue-state")).to_have_count(0)
            expect(dot).to_be_hidden()
        self.guard_view(page)
        if output := os.environ.get("KESTIR_CHECK_SHOTS"):
            page.screenshot(path=Path(output)/("blocked-phone.png" if phone else "blocked.png"))
        page.locator("#message").fill("Keep the draft.")
        if phone:
            page.locator("#send").tap()
        else:
            page.locator("#message").press("Enter")
        expect(page.locator("#thread .turn").nth(1).locator(".reply")).to_be_visible()
        expect(page.locator("#thread .past-run")).to_have_count(0)
        self.assertEqual(len(self.calls), 2)

    def test_blocked_notice_desktop(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            self.blocked_notice(page, False)

    def test_blocked_notice_phone(self):
        with self.paired() as (page, service):
            self.blocked_notice(page, True)

    def test_tool_notice_desktop(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            self.tool_notice(page, False)

    def test_tool_notice_phone(self):
        with self.paired() as (page, service):
            self.tool_notice(page, True)
