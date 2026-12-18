"""Resize both desktop splits with a real pointer on an isolated loopback server."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import test_browser
import test_history_view


class PanelResize(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))
        (self.workspace / "review.html").write_text("<h1>Review</h1><p>Preview inside a frame.</p>")

    def proof(self, page, name):
        if folder := os.environ.get("KESTIR_RESIZE_PROOF"):
            page.screenshot(path=Path(folder) / (name + ".png"), animations="disabled")

    def test_webkit(self):
        self.check_split(self.playwright.webkit)

    def test_chromium(self):
        self.check_split(self.playwright.chromium)

    def check_split(self, engine):
        with self.site(engine, 1440, 820, previews=True) as (page, server):
            q = page.locator
            test_history_view.HistoryView.append_turns(server, 0, 8)
            page.evaluate("kestir.reload()")
            page.evaluate("kestir.openChat('sample')")
            draft = "Keep the original settings in a separate workspace."
            q("#message").fill(draft)
            grip, panel = q("#panel-resize"), q("#extra-panel")
            expect(grip).to_be_hidden()
            q("#show-agents").click()
            expect(grip).to_be_visible()
            expect(grip).to_have_css("cursor", "col-resize")
            expect(grip).to_have_attribute("aria-orientation", "vertical")
            initial = panel.bounding_box()["width"]
            expect(q("#extra-panel .x-bar")).to_have_css("height", "63px")

            def drag(dx):
                rect = grip.bounding_box()
                x, y = round(rect["x"] + rect["width"]/2), 445
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x + dx, y, steps=5)

            drag(138)
            agents = panel.bounding_box()["width"]
            self.assertAlmostEqual(agents, initial - 138, delta=1)
            self.proof(page, engine.name + "-agents")
            page.mouse.up()
            expect(grip).to_have_attribute("aria-valuenow", str(round(agents)))
            q("#expand-agents").click()
            expect(grip).to_be_hidden()
            expect(panel).to_have_css("width", "1440px")
            q("#expand-agents").click()
            self.assertEqual(panel.bounding_box()["width"], agents)
            q("#close-panel").click()
            q("#show-files").click()
            default = panel.bounding_box()["width"]
            q("[data-entry='review.html']").click()
            frame = q(".x-frame")
            expect(frame).to_be_visible()
            frame_url = frame.get_attribute("src")
            expanded = panel.bounding_box()["width"]
            self.assertGreater(expanded, default + 150)
            drag(-40)
            expect(frame).to_have_css("pointer-events", "none")
            page.mouse.up()
            files = panel.bounding_box()["width"]
            self.assertAlmostEqual(files, expanded + 40, delta=1)
            drag(62)
            page.mouse.up()
            self.assertAlmostEqual(panel.bounding_box()["width"], files - 62, delta=1)
            expect(frame).to_have_css("pointer-events", "auto")
            expect(frame).to_have_attribute("src", frame_url)
            grip.press("ArrowLeft")
            files = round(files - 62 + 12)
            expect(panel).to_have_css("width", f"{files}px")
            page.wait_for_function("""() => {
                const f=document.querySelector('#messages');
                return f.scrollHeight-f.clientHeight-f.scrollTop<3;
            }""", timeout=2500)
            feed=q('#messages')
            actions=q('#thread .turn').last.locator('.reply-actions')
            self.assertLessEqual(actions.bounding_box()['y']+actions.bounding_box()['height'],
                                 feed.bounding_box()['y']+feed.bounding_box()['height']-10)
            self.proof(page, engine.name + "-files")
            feed.evaluate("el=>el.scrollTop=180")
            page.wait_for_function("() => document.querySelector('#messages').scrollTop===180")
            drag(118)
            page.mouse.up()
            self.assertAlmostEqual(feed.evaluate("el=>el.scrollTop"),180,delta=2)
            drag(-118)
            page.mouse.up()
            self.assertAlmostEqual(feed.evaluate("el=>el.scrollTop"),180,delta=2)
            for width in (1250, 1101, 1061, 1060, 951, 950, 390, 1440):
                page.set_viewport_size(dict(width=width, height=700))
                if width <= 950:
                    expect(grip).to_be_hidden()
                    expect(q("#main")).to_be_hidden()
                    continue
                # The media query relocates the rail into or out of the header.
                expect(q("#panel-entry #extra-tools" if width <= 1060 else "body > #extra-tools")).to_have_count(1)
                expect(grip).to_be_visible()
                chat, tool = q("#main").bounding_box(), panel.bounding_box()
                self.assertGreaterEqual(chat["width"], 350)
                self.assertGreaterEqual(tool["width"], 314)
                self.assertAlmostEqual(chat["x"] + chat["width"], tool["x"], delta=1)
                self.assertLessEqual(tool["x"] + tool["width"], width)
                q("#send").click(trial=True)
            expect(panel).to_have_css("width", f"{files}px")
            expect(q("#message")).to_have_value(draft)
            page.evaluate("kestir.flushDrafts()")
            self.assertEqual(page.evaluate("kestir.active"), "sample")
            self.assertFalse(self.calls)

        # New browser profile, new loopback port, same temporary database.
        with self.site(engine, 1440, 820, previews=True) as (page, _):
            q = page.locator
            grip, panel = q("#panel-resize"), q("#extra-panel")
            q("#show-files").click()
            self.assertAlmostEqual(panel.bounding_box()["width"], default, delta=1)
            q("[data-entry='review.html']").click()
            expect(panel).to_have_css("width", f"{files}px")
            q('[aria-label="Back to folder"]').click()
            self.assertAlmostEqual(panel.bounding_box()["width"], default, delta=1)
            grip.press("ArrowLeft")
            q("#show-terminal").click()
            expect(panel).to_have_css("width", f"{round(default + 12)}px")
            grip.dblclick()
            self.assertAlmostEqual(panel.bounding_box()["width"], default, delta=1)
            q("#show-agents").click()
            expect(panel).to_have_css("width", f"{round(agents)}px")
            grip.press("End")
            expect(q("#main")).to_have_css("width", "350px")
            grip.press("Home")
            expect(panel).to_have_css("width", "340px")
            grip.press("Enter")
            self.assertAlmostEqual(panel.bounding_box()["width"], initial, delta=1)
            # Even with a wide saved sidebar, the panel and chat must fit.
            q("#resize").press("ArrowRight")
            for width in (1250, 1101, 1061, 1060, 951, 950, 390, 1440):
                page.set_viewport_size(dict(width=width, height=700))
                if width <= 950:
                    expect(grip).to_be_hidden()
                    expect(panel).to_have_css("width", f"{width}px")
                    continue
                expect(grip).to_be_visible()
                self.assertGreaterEqual(q("#main").bounding_box()["width"], 350)
                self.assertGreaterEqual(panel.bounding_box()["width"], 340)
                self.assertAlmostEqual(panel.bounding_box()["x"] + panel.bounding_box()["width"], width, delta=1)
                q("#close-panel").click(trial=True)
                if width == 951:
                    self.proof(page, engine.name + "-compact")
            q("#close-panel").click()
            q("#footer-analytics").click()
            expect(grip).to_be_hidden()
            page.evaluate("kestir.flushDrafts()")
            prefs = page.evaluate("kestir.api('preferences')")
            self.assertEqual((prefs["toolWidth"], prefs["agentsWidth"]), (0, 0))
            self.assertFalse(self.calls)
