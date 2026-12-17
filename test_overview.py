"""Desktop overview, with a temporary local folder and simulated provider events."""

from collections import OrderedDict, deque
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import events
import extensions
import test_browser


class Overview(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))
        self.enterContext(patch.multiple(events, _AGENTS=OrderedDict(), _PROCESSES=OrderedDict(),
                                         _ACTIONS=deque(maxlen=150), _PROGRESS=OrderedDict()))

    def check_outputs(self, engine):
        with self.site(engine, 1280, 800, previews=True) as (p, server):
            q = p.locator
            self.assertEqual(p.request.get(p.url, headers={"Sec-Fetch-Dest": "iframe"}).status, 403)
            self.assertEqual(p.request.get(p.url).headers.get("x-frame-options"), "DENY")
            q("#message").fill(test_browser.DRAFT)
            for i, (kind, suffix) in enumerate([("page", ".md"), ("document", ".docx"),
                                                ("presentation", ".pptx"), ("spreadsheet", ".xlsx"),
                                                ("site", ".html")], 1):
                with self.subTest(kind=kind):
                    sample = "Café menu - " + kind
                    body = "Code\tName\n0005\t" + sample if kind == "spreadsheet" else sample
                    q("#show-overview").click()
                    q("#create-output" if i == 1 else "#new-output").click()
                    expect(q("#output-menu [role=menuitem]")).to_have_count(5)
                    q(f"#output-menu [data-kind={kind}]").click()
                    expect(q("#save-output")).to_be_disabled()
                    q("#output-title").fill("Draft")
                    q("#output-content").fill(body)
                    q("#save-output").click()
                    expect(q("#output-editor")).to_be_hidden()
                    expect(q("#output-list .ov-file")).to_have_count(i)
                    item = q(f"#output-list [data-kind={kind}]")
                    expect(item).to_have_text("Draft" + suffix)
                    item.click()
                    if kind == "page":
                        expect(q("#panel-content .x-markdown")).to_contain_text(sample)
                    else:
                        frame = q("#panel-content iframe")
                        expect(frame).to_have_attribute("sandbox", "")
                        expect(p.frame_locator("#panel-content iframe").locator("main")).to_contain_text(sample)
                        mime = frame.evaluate("async el => (await fetch(el.src)).headers.get('content-type')")
                        self.assertTrue(mime.startswith("text/html"))
                    q("#close-panel").click()
                    expect(q("#message")).to_have_value(test_browser.DRAFT)
            self.assertEqual(self.requests, [])
            self.assertEqual(len(list((self.workspace / "Outputs").iterdir())), 5)
            q("#message").press("Enter")
            expect(q("#thread [data-status=done]")).to_have_count(1)
            cid = p.evaluate("kestir.active")
            q("#new-chat").click()
            expect(q("#thread [data-status=done]")).to_have_count(0)
            q("#show-overview").click()
            expect(q("#output-list .ov-file")).to_have_count(0)
            p.reload()
            expect(q("#workspace")).to_be_enabled()
            p.evaluate("id=>kestir.openChat(id)", cid)
            expect(q("#thread [data-status=done]")).to_have_count(1)
            q("#show-overview").click()
            expect(q("#output-list .ov-file")).to_have_count(5)
            q("#new-output").click()
            q("#output-menu [data-kind=document]").click()
            q("#output-use-reply").click()
            self.assertIn("Check the essentials first.", q("#output-content").input_value())
            self.assertNotIn("**", q("#output-content").input_value())
            q("#output-cancel").click()
            self.assertEqual(len(self.calls), 1)

    def test_create_and_preview_webkit(self):
        self.check_outputs(self.playwright.webkit)

    def test_create_and_preview_chromium(self):
        self.check_outputs(self.playwright.chromium)

    def test_keyboard_small_window_and_lost_confirmation(self):
        with self.site(self.playwright.webkit, 860, 680, previews=True) as (p, server):
            q = p.locator
            ids = []

            def lose_first(route):
                payload = route.request.post_data_json
                if payload["action"] == "create":
                    ids.append(payload["request_id"])
                    if len(ids) == 1:
                        route.fetch().dispose()
                        route.abort("failed")
                        return
                route.continue_()

            p.route("**/api/outputs", lose_first)
            for width in (960, 460, 320):
                p.set_viewport_size(dict(width=width, height=448))
                q("#show-overview").click()
                q("#new-output").click()
                for selector in ("#work-overview", "#output-menu"):
                    rect = q(selector).bounding_box()
                    self.assertGreaterEqual(min(rect["x"], rect["y"]), 0)
                    self.assertLessEqual(rect["x"] + rect["width"], width)
                    self.assertLessEqual(rect["y"] + rect["height"], 448)
                p.keyboard.press("ArrowUp")
                expect(q("#output-menu [data-kind=site]")).to_be_focused()
                p.keyboard.press("Escape")
                expect(q("#new-output")).to_be_focused()
                p.evaluate("kestir.escape()")
                expect(q("#work-overview")).to_be_hidden()
            q("#show-overview").click()
            q("#new-output").click()
            p.keyboard.press("ArrowDown")
            p.keyboard.press("Enter")
            expect(q("#output-caption")).to_have_text("Create document")
            q("#output-title").fill("Handoff")
            q("#save-output").click()
            expect(q("#output-editor [role=alert]")).to_be_visible()
            q("#save-output").click()
            expect(q("#output-list .ov-file")).to_have_count(1)
            self.assertEqual(len(ids), 2)
            self.assertEqual(ids[0], ids[1])
            self.assertEqual(len(list((self.workspace / "Outputs").iterdir())), 1)
            self.assertFalse(self.calls)

    def test_last_table_uses_the_rendered_cells_and_keeps_leading_zeros(self):
        reply = ('First\n\n| A | B |\n| --- | --- |\n| old | old |\n\nLast\n\n'
                 '| Code | Name |\n| --- | --- |\n| **0005** | "Draft" |\n\nAfter')
        with patch.object(test_browser, "REPLY", reply), self.site(
                self.playwright.webkit, 1150, 770, previews=True) as (p, server):
            q = p.locator
            q("#message").fill(test_browser.QUESTION)
            q("#send").click()
            expect(q("#thread [data-status=done]")).to_have_count(1)
            q("#show-overview").click()
            q("#new-output").click()
            q("#output-menu [data-kind=spreadsheet]").click()
            q("#output-title").fill("Example")
            q("#output-use-reply").click()
            expect(q("#output-content")).to_have_value('Code\tName\n0005\t"""Draft"""')
            q("#save-output").click()
            q("#output-list .ov-file").click()
            cells = p.frame_locator("#panel-content iframe").locator("td")
            expect(cells).to_have_text(["Code", "Name", "0005", '"Draft"'])
            self.assertEqual(len(self.calls), 1)

    def test_live_processes_follow_status_stop_and_navigation(self):
        with self.site(self.playwright.chromium, 1280, 820) as (p, server):
            q = p.locator
            q("#message").fill(test_browser.PROMPT)
            q("#send").click()
            expect(q("#thread [data-status=running]")).to_have_count(1)
            opts = self.calls[0][-1]

            def tool(key, cmd="git status", exit_code=None, **extra):
                item = dict(type="command_execution", id=str(key), command=cmd, **extra)
                if exit_code is not None:
                    item.update(status="completed", exit_code=exit_code)
                events.progress(opts, dict(type="item.started" if exit_code is None else "item.completed", item=item))

            tool("live", "npm test")
            for key in range(7):
                tool(key)
                tool(key, exit_code=0, aggregated_output="private-output")
            q("#show-overview").click()
            rows = q("#overview-processes details")
            expect(rows).to_have_count(6)
            expect(rows.first.locator("summary")).to_contain_text("npm test")
            expect(q("#more-processes")).to_have_text("Show 2 more")
            q("#more-processes").click()
            expect(rows).to_have_count(8)
            q("#more-processes").click()
            expect(rows).to_have_count(6)
            rows.first.locator("summary").click()
            expect(q("#overview-processes details[open]")).to_contain_text("Running")
            tool("live", "npm test", exit_code=2)
            expect(q("#overview-processes details[open]")).to_contain_text("Failed")
            expect(q("#overview-processes details[open]")).to_contain_text("Exit 2")
            expect(rows).to_have_count(8)
            self.assertNotIn("private-output", q("#overview-processes").text_content())
            q("#more-processes").click()
            expect(rows).to_have_count(6)
            tool("slow", "git diff")
            expect(rows.first).to_have_attribute("data-state", "running")
            rows.first.locator("summary").click()
            rows.first.locator(".ov-jump").click()
            expect(q("#work-overview")).to_be_hidden()
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_have_count(1)
            q("#show-overview").click()
            expect(q("#overview-processes [data-state=stopped]")).to_have_count(1)
            self.assertNotIn("private-output", repr(extensions.processes(server.chat, opts["chat_id"])))
            q("#overview-agents").click()
            expect(q("#work-overview")).to_be_hidden()
            expect(q("#extra-panel")).to_be_visible()
            q("#close-panel").click()
            q("#show-overview").click()
            q("#overview-device").click()
            expect(q("#extra-panel")).to_be_visible()
            q("#close-panel").click()
            q("#new-chat").click()
            q("#show-overview").click()
            expect(rows).to_have_count(0)
            expect(q("#more-processes")).to_be_hidden()
