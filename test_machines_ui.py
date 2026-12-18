"""Desktop Analytics in an isolated browser. No real probes, prompts or accounts."""
import math
import re
import os
from pathlib import Path
import time
import unittest

from playwright.sync_api import expect

import test_browser
from test_usage_ui import seed_usage


def reading(target, period, online=True):
    checked = int(time.time())
    span, step = {"1h": (3600, 30), "24h": (86400, 300),
                  "7d": (604800, 1800), "30d": (2592000, 7200)}[period]
    index = ("mac", "pc", "server").index(target)
    cpu = [28, 12, 49][index]
    memory, disk = [52, 39, 68][index], [68, 32, 92][index]
    data = dict(name=["MacBook-Pro", "Studio-PC", "compute-01"][index],
                cpu=cpu, cores=[10, 8, 4][index], uptime=[394822, 9821, 1420712][index],
                memory=memory, disk=disk, memory_total=32_000_000_000, memory_used=memory * 320_000_000,
                disk_total=500_000_000_000, disk_used=disk * 5_000_000_000,
                rx=435210, tx=17180)
    series = []
    for i in range(span // step):
        if 28 < i < 38:
            continue
        t = checked - span + (i + 1) * step
        n = round(max(0, cpu * (.6 + .4 * math.sin(i / 11)) + i * (index + 2) % 13), 1)
        series.append(dict(start=t, end=t, cpu=n, peak=n, memory=memory, disk=disk, rx=400, tx=150, samples=1))
    return dict(online=online, checked=checked, last_seen=checked if online else None, span=span,
                step=step, series=series if online else [], metrics=data if online else {})


def capture(page, name):
    if folder := os.environ.get("KESTIR_MACHINES_QA"):
        page.screenshot(path=Path(folder) / (name + ".png"), animations="disabled")


class MachinesUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def fake(self, page):
        self.rows = [dict(id="mac", system="macOS", running=["chat-0"], queued=["chat-1"]),
                     dict(id="pc", system="Windows", running=[], queued=[]),
                     dict(id="server", system="Linux", running=["chat-2"], queued=[])]
        self.offline = set()
        self.requests_seen = []
        self.failure = False

        def respond(route):
            path = route.request.url.partition("/api/machines")[2]
            self.requests_seen.append(path)
            if self.failure:
                return route.fulfill(status=403, json={"error": "Unavailable"})
            if not path:
                return route.fulfill(json={"machines": self.rows})
            _, target, period = path.split("/")
            route.fulfill(json=reading(target, period, target not in self.offline))
        page.route("**/api/machines**", respond)

    def test_inactive_view_stops_polling_and_resumes_once(self):
        with self.site(self.playwright.chromium, 1240, 900) as (p, server):
            self.fake(p)
            seed_usage(server)
            p.evaluate("kestir.reload()")
            q = p.locator
            q("#footer-analytics").click()
            q('[data-view="machines"]').click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            change = """hidden => {
                Object.defineProperty(document, 'hidden', {value:hidden, configurable:true});
                document.dispatchEvent(new Event('visibilitychange'));
            }"""
            p.evaluate(change, True)
            self.offline.add("pc")
            before = self.requests_seen.count("/pc/1h")
            q("#refresh-panel").click()
            p.evaluate(change, False)
            expect(q(".machine-page h2")).to_have_text("2 of 3 online")
            self.assertEqual(self.requests_seen.count("/pc/1h"), before + 1)
            q('[data-view="usage"]').click()
            expect(q(".metric-totals strong")).to_have_count(4)
            p.evaluate(change, True)
            p.evaluate(change, False)
            q("#refresh-panel").click()
            expect(q(".metric-totals strong")).to_have_count(4)
            self.assertEqual(self.requests_seen.count("/pc/1h"), before + 1)
            self.assertFalse(self.calls)

    def test_add_computer_opens_setup_for_the_missing_target(self):
        with self.site(self.playwright.chromium, 1240, 900) as (p, _):
            self.fake(p)
            q = p.locator
            q("#footer-analytics").click()
            q('[data-view="machines"]').click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            add = p.get_by_role("button", name="Add computer", exact=True)
            expect(add).to_have_count(0)
            for targets, missing in (([self.rows[0], self.rows[2]], "pc"), (self.rows[:1], "server")):
                self.rows = targets
                q("#refresh-panel").click()
                expect(q(".device")).to_have_count(len(targets))
                add.click()
                expect(q("#connect-target")).to_have_value(missing)
                expect(q("#connect-host")).to_have_value("")
                expect(q("#connect-user")).to_have_value("")
                p.keyboard.press("Escape")
                expect(q("#starter")).to_be_hidden()
            self.assertFalse(self.calls)

    def test_usage_machines_ranges_details_and_navigation(self):
        with self.site(self.playwright.chromium, 1440, 930) as (p, server):
            self.fake(p)
            seed_usage(server)
            p.evaluate("kestir.reload()")
            q = p.locator
            q("#message").fill("Keep this draft")
            q("#footer-analytics").click()
            expect(q(".metric-totals strong")).to_have_count(4)
            q('[data-metric="range-7"]').click()
            self.assertFalse(self.requests_seen)
            q('[data-view="machines"]').click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            expect(q(".device")).to_have_count(3)
            self.assertTrue(q(".device-status").evaluate_all(
                "els => els.every(e => e.clientWidth >= e.scrollWidth && e.clientHeight >= e.scrollHeight)"))
            expect(q(".device .device-gauge")).to_have_count(9)
            expect(q(".device .warn")).to_contain_text("92%")
            expect(q(".machine-work .metric-chat")).to_have_count(2)
            expect(q(".machine-chart .line")).to_have_attribute("d", re.compile(r"M.+M"))
            p.evaluate("document.documentElement.dataset.theme='dark'")
            capture(p, "overview")
            q('.device[data-control="server"]').press("Enter")
            expect(q(".machine-detail h3").first).to_have_text("compute-01")
            expect(q(".machine-detail .device-issue")).to_contain_text("92%")
            q('[data-control="7d"]').click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            self.assertIn("/server/7d", self.requests_seen)
            q('[data-control="memory"]').click()
            q(".machine-chart").press("ArrowLeft")
            expect(q(".chart-value")).to_contain_text("Memory 68%")
            p.evaluate("document.documentElement.dataset.theme='light'")
            capture(p, "detail")
            q('[data-view="usage"]').click()
            expect(q(".bucket")).to_have_count(7)
            expect(q(".device")).to_have_count(0)
            q('[data-view="machines"]').click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            q(".machine-work .metric-chat").first.click()
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("#title")).to_have_text("Prepare documentation")
            self.assertFalse(self.calls)

    def test_offline_error_recovery_narrow_single_and_exit(self):
        with self.site(self.playwright.chromium, 1300, 880) as (p, server):
            self.fake(p)
            seed_usage(server)
            p.evaluate("kestir.reload()")
            self.offline.add("pc")
            q = p.locator
            q("#message").fill("Keep this draft")
            q("#footer-analytics").click()
            q('[data-view="machines"]').click()
            expect(q(".machine-page h2")).to_have_text("2 of 3 online")
            expect(q(".device .is-offline")).to_have_text("Offline")
            expect(q('.device[data-control="pc"] .device-gauge')).to_have_count(0)
            capture(p, "offline")
            self.offline.clear()
            q("#refresh-panel").click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            self.failure = True
            q("#refresh-panel").click()
            expect(q(".machine-page")).to_contain_text("Machines unavailable")
            self.failure = False
            q("#refresh-panel").click()
            expect(q(".machine-page h2")).to_have_text("3 of 3 online")
            for width in (1280, 1130, 960, 768, 620, 390, 320):
                p.set_viewport_size(dict(width=width, height=860))
                self.assertLessEqual(q("#panel-content").evaluate("e => e.scrollWidth-e.clientWidth"), 1)
                self.assertLessEqual(q(".x-bar").evaluate("e => e.scrollWidth-e.clientWidth"), 1)
                if width == 390:
                    capture(p, "narrow")
                    q('.machine-alerts button').click()
                    expect(q('.device[data-control="server"]')).to_be_in_viewport(ratio=.9)
                    expect(q('.machine-detail [data-control="disk"]')).to_have_attribute("aria-pressed", "true")
                    expect(q(".chart-value")).to_contain_text("Disk · Avg 92%")
            self.rows = self.rows[:1]
            p.set_viewport_size(dict(width=1320, height=860))
            q("#refresh-panel").click()
            expect(q(".machine-page h2")).to_have_text("1 of 1 online")
            capture(p, "single")
            p.keyboard.press("Escape")
            expect(q("#message")).to_have_value("Keep this draft")
            count = len(self.requests_seen)
            p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            expect(q("#extra-panel")).to_be_hidden()
            self.assertEqual(len(self.requests_seen), count)
            self.assertFalse(self.calls)
