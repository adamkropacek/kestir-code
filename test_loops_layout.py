"""Full-width Loops navigation with a temporary database and synthetic schedules."""
import json
import time
import unittest
from contextlib import ExitStack
from playwright.sync_api import expect

import extensions
import schedules
import test_browser
from import_history import import_history


class LoopsLayout(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def populate(self, page, server, cleanup):
        now = int(time.time() * 1000)
        tasks = [("Monitor queue", "Check waiting jobs", "Every 15 min"),
                 ("Archive reports", "Store completed reports", "Daily at 21:00"),
                 ("Verify backups", "Inspect backup history", "Daily at 23:00")]
        rows = [dict(id=str(i), name=name, description=detail, host="devbox", schedule=plan,
                     enabled=i != 2, state="succeeded" if not i else "failed" if i == 1 else None,
                     nextRunAt=now + 600000 * (i+1), lastRunAt=now - 600000 if i != 2 else None)
                for i, (name, detail, plan) in enumerate(tasks)]
        extensions.enable_server_loops(server, fetch=lambda: json.dumps(dict(generatedAt=now, loops=rows)).encode())
        schedules.start(server)
        cleanup.callback(schedules.stop, server)
        schedules.route(server, "POST", "/api/schedules", dict(action="create", id="release", name="Review release notes",
                        workspace_id="default", provider="codex", prompt="Review changes", kind="manual", at=None, minutes=None))
        with server.chat.lock:
            import_history(server.chat.db, {"version": 1, "chats": [
                {"id": key, "title": title, "provider": "codex", "messages": [
                    {"text": f"Prompt {i}", "reply": f"Answer {i}", "created_at": now - 1000 + i} for i in range(20)]}
                for key, title in (("plans", "Plan the release"), ("notes", "Draft release notes"))]})
        page.evaluate("kestir.reload()")

    def check_layout(self, page, width):
        q = page.locator
        expect(q("#main")).to_be_hidden()
        expect(q("#extra-tools")).to_be_hidden()
        expect(q("#close-panel")).to_have_accessible_name("Back to chat")
        view = q("#extra-panel").bounding_box()
        sidebar = q("#sidebar").bounding_box()
        self.assertAlmostEqual(view["x"], sidebar["width"] if sidebar else 0, delta=1)
        self.assertAlmostEqual(view["x"] + view["width"], width, delta=1)
        self.assertEqual(view["height"], page.viewport_size["height"])
        self.assertLessEqual(q("#panel-content").evaluate("el => el.scrollWidth-el.clientWidth"), 1)

    def test_return_and_switch_conversation(self):
        with self.site(self.playwright.webkit, 1440, 900) as (page, server), ExitStack() as cleanup:
            self.populate(page, server, cleanup)
            q = page.locator
            first = q("#chats .chat").filter(has_text="Plan the release")
            first.click()
            expect(q("#thread .turn")).to_have_count(20)
            q("#message").fill("Keep this\nmultiline draft")
            # A real wheel, because only the reader's own movement stops following the end.
            box = q("#messages").bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.wheel(0, -900)
            page.wait_for_timeout(500)
            scroll = q("#messages").evaluate("el => el.scrollTop")
            self.assertGreater(q("#messages").evaluate("el => el.scrollHeight-el.clientHeight-el.scrollTop"), 500)
            self.assertGreater(scroll, 0)
            q("#show-loops").click()
            expect(q("[data-server-loop]")).to_have_count(3)
            expect(q("#personal-loops .x-loop")).to_have_count(1)
            expect(q("#sidebar")).to_be_visible()
            self.check_layout(page, 1440)
            test_browser.BrowserTest.snap(page, "loops-layout")
            q("#loop-filter input").fill("queue")
            expect(q("[data-server-loop]")).to_have_count(1)
            q("#loop-filter input").fill("")
            q("#loop-filter select").select_option("name")
            expect(q("[data-server-loop]").first).to_contain_text("Archive reports")
            q("#close-panel").click()
            expect(q("#message")).to_have_value("Keep this\nmultiline draft")
            self.assertEqual(q("#messages").evaluate("el => el.scrollTop"), scroll)
            expect(q("#show-loops")).to_be_focused()
            q("#show-loops").click()
            first.click()
            expect(q("#extra-panel")).to_be_hidden()
            q("#show-loops").click()
            q("#chats .chat").filter(has_text="Draft release notes").click()
            expect(q("#title")).to_have_text("Draft release notes")
            expect(q("#extra-panel")).to_be_hidden()
            q("#show-loops").click()
            q("#new-chat").click()
            expect(q("#message")).to_have_value("")
            expect(q("#extra-panel")).to_be_hidden()
            self.assertFalse(self.calls)

    def test_resize_form_escape_and_side_panel(self):
        with self.site(self.playwright.chromium, 1140, 750) as (page, server), ExitStack() as cleanup:
            self.populate(page, server, cleanup)
            q = page.locator
            q("#show-loops").click()
            expect(q("[data-server-loop]")).to_have_count(3)
            q("#personal-loops .ls-primary").click()
            q("#personal-loops textarea").fill("Preserve this local prompt")
            for width in (1140, 880, 390, 320):
                page.set_viewport_size(dict(width=width, height=750))
                self.check_layout(page, width)
                expect(q("#personal-loops textarea")).to_have_value("Preserve this local prompt")
            expect(q("#sidebar")).to_be_hidden()
            page.keyboard.press("Escape")
            expect(q("#main")).to_be_visible()
            expect(q("#open-sidebar")).to_be_focused()
            q("#open-sidebar").click()
            q("#show-loops").click()
            self.check_layout(page, 320)
            page.set_viewport_size(dict(width=1400, height=850))
            q("#show-more").click()
            expect(q("#main")).to_be_visible()
            expect(q("#panel-heading")).to_have_text("More")
            self.assertLess(q("#extra-panel").bounding_box()["width"], 600)
            self.assertFalse(self.calls)
