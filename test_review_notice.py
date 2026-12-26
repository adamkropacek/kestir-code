"""Replay a private answer and a genuinely absent answer through the isolated UI."""
import os
from pathlib import Path
import unittest

from playwright.sync_api import expect
import events
import test_browser


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "No browser in a restricted session")
class ReviewNotice(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append(text)
        options["run_receipt"]["history_mode"] = "resumed"
        events.progress(options, {"type": "item.started", "item": {"type": "sub_agent_activity",
            "agent_thread_id": "worker", "agent_path": "/root/check_update", "kind": "started"}})
        items = [] if text == "Check again" else [
            {"type": "agentMessage", "phase": "final_answer", "text": "Checks completed with QA=local_only."}]
        events.codex_child(options, "worker", "turn/completed", {
            "turn": {"id": "result", "status": "completed", "items": items}})
        events.progress(options, {"type": "turn.completed"})
        return "The update is ready." if items else "The update was prepared."

    def check(self, width):
        with self.site(self.playwright.chromium, width, 810) as (page, server):
            q = page.locator
            for i, prompt in enumerate(("Check the update", "Check again", "Check the update")):
                q("#message").fill(prompt)
                q("#send").click()
                turn = q("#thread .turn").nth(i)
                expect(turn.locator(".reply")).to_have_text("The update was prepared." if i == 1 else "The update is ready.")
                expect(turn.locator(".reply")).to_be_visible()
                expect(turn.locator(".run-checks")).to_be_hidden()
                expect(turn.locator(".reply-actions .run-details")).to_be_visible()
                expect(turn.locator(".resume-hint,.past-run")).to_have_count(0)
                expect(q("#thread .review-state, #thread .queue-state")).to_have_count(0)
                if i == 0:
                    with server.chat.lock:
                        row = server.chat.db.execute("SELECT summary,summary_kind FROM agent_results").fetchone()
                    self.assertEqual(tuple(row), ("", "withheld"))
                    if os.environ.get("KESTIR_CHECK_SHOTS"):
                        turn.screenshot(path=Path(os.environ["KESTIR_CHECK_SHOTS"])/f"answer-{width}.png")
                    turn.locator(".run-details").click()
                    expect(turn.locator(".run-checks")).to_contain_text("Continued the same Codex thread.")
                    expect(turn.locator(".run-checks")).to_be_visible()
                    turn.locator(".run-details").click()
                    expect(turn.locator(".run-checks")).to_be_hidden()
                    if width > 700:
                        q(".sidebar-agent").first.click()
                        expect(q("#agent-preview")).to_contain_text("Preview hidden for privacy")
                        expect(q("#agent-preview")).not_to_contain_text("local_only")
                        page.keyboard.press("Escape")
                self.guard_view(page)
            self.assertEqual(len(self.calls), 3)

    def test_desktop(self):
        self.check(1280)

    def test_narrow(self):
        self.check(390)
