"""Model and token analytics on an isolated local server, with synthetic usage."""
from datetime import datetime, timedelta
import json
import os
import re
from pathlib import Path
import unittest

from playwright.sync_api import expect

import test_browser


def seed_usage(server, metered=True):
    today = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    rows, usage = [], []
    for day in range(30):
        stamp = int((today - timedelta(days=day)).timestamp() * 1000)
        for i in range(3 + (day * 13) % 17):
            rid = f"request-{day}-{i}"
            provider = "claude" if i % 3 == 1 else "codex"
            model = "Sonnet" if provider == "claude" else "GPT-5" if i % 4 else "GPT-5 mini"
            if day == 1 or (day == 0 and i == 2):
                model = ""
            rows.append((rid, f"chat-{i % 3}", stamp, provider, json.dumps({"model": model})))
            if model and day != 2:
                usage.append((rid, model, 1200 + 300 * i, 320 + day * 18))
            if day == 2 and not i:
                usage.append((rid, model, 0, 0))
    with server.chat.lock, server.chat.db as db:
        db.executemany("INSERT INTO chats(id,title,provider,updated_at) VALUES (?,?,'codex',?)",
                       [(f"chat-{i}", title, rows[i][2]) for i, title in enumerate(
                           ["Review the release", "Improve search", "Prepare documentation"])])
        db.executemany("""INSERT INTO turns(request_id,chat_id,created_at,turn_provider,options,status,
                       has_image,digest,text,reply) VALUES (?,?,?,?,?,'done',0,randomblob(32),
                       'private prompt','private response')""", sorted(rows,key=lambda r:r[2]))
        if metered:
            db.executemany("INSERT INTO turn_usage(request_id,model,input_tokens,output_tokens) VALUES (?,?,?,?)", usage)
    return len(rows), sum(row[2] for row in usage), sum(row[3] for row in usage), len(usage)


def capture(page, name):
    if folder := os.environ.get("KESTIR_USAGE_QA"):
        page.screenshot(path=Path(folder) / (name + ".png"), animations="disabled")


class UsageUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_usage_by_model_date_and_provider(self):
        with self.site(self.playwright.webkit, 1440, 1000) as (page, server):
            q = page.locator
            prompts, inputs, outputs, runs = seed_usage(server)
            page.evaluate("kestir.reload()")
            q("#footer-analytics").click()
            expect(q(".metric-totals strong")).to_have_text(
                [f"{n:,}" for n in (prompts, inputs + outputs, inputs, outputs)])
            expect(q(".metric-line")).to_contain_text(f"{runs} measured runs")
            expect(q(".metric-line")).to_contain_text(f"{prompts * len('private prompt'):,} prompt characters")
            expect(q(".metrics")).not_to_contain_text("private")
            expect(q(".metric-models tbody tr")).to_have_count(5)
            page.evaluate("document.documentElement.dataset.theme='dark'")
            q('[data-metric="measure-tokens"]').click()
            expect(q(".bucket").last).to_have_attribute("title", re.compile(
                r".*3,340 total tokens · Codex 1,520 · Claude 1,820"))
            expect(q(".bucket").last.locator(".segment")).to_have_count(2)
            expect(q(".metric-legend")).to_contain_text("No token data")
            q(".metric-heading h2").hover()
            capture(page, "tokens-dark")
            page.evaluate("document.documentElement.dataset.theme='light'")
            q('[data-metric="range-7"]').click()
            q(".bucket").last.click()
            expect(q(".bucket .tick:visible")).to_have_count(7)
            self.assertTrue(q(".bucket").evaluate_all("""bars=>bars.every(b=>{
                const r=b.getBoundingClientRect(), t=b.querySelector('.tick').getBoundingClientRect();
                return Math.abs(r.x+r.width/2-t.x-t.width/2)<1;
            })"""))
            expect(q(".metric-models tbody tr")).to_have_count(3)
            expect(q(".metric-models tbody tr td:last-child")).to_have_text(
                ["1,820", "1,520", "N/A"], use_inner_text=True)
            expect(q(".metric-chat small")).to_have_text(["1,820 total tokens", "1,520 total tokens", "N/A"])
            expect(q(".bucket").nth(-3).locator(".zero")).to_have_text("0")
            capture(page, "daily-light")
            q(".bucket").nth(-2).click()
            expect(q(".metric-selection")).to_contain_text("No token usage reported")
            expect(q(".metric-models tbody tr td:last-child")).to_have_text(["N/A", "N/A"])
            q(".bucket").nth(-3).click()
            expect(q(".metric-selection")).to_contain_text("0 total tokens")
            expect(q(".metric-models tbody tr").first.locator("td").last).to_contain_text("0")
            for measure, total in [("input_tokens", "2,700"), ("output_tokens", "640"), ("total", "3")]:
                q(f'[data-metric="measure-{measure}"]').click()
                self.assertIn(" · " + total + " ", q(".bucket").last.get_attribute("title"))
            q(".metric-selection button").click()
            page.set_viewport_size(dict(width=390, height=920))
            capture(page, "prompts-narrow")
            for width in (320, 390, 768, 1061, 1250):
                page.set_viewport_size(dict(width=width, height=820))
                self.assertLessEqual(q("#panel-content").evaluate("e => e.scrollWidth-e.clientWidth"), 1)
            self.assertFalse(self.calls)

    def test_unreported_tokens_are_not_zero(self):
        with self.site(self.playwright.chromium, 1240, 820) as (page, server):
            seed_usage(server, metered=False)
            page.locator("#footer-analytics").click()
            expect(page.locator(".metric-totals strong.unreported")).to_have_text(["N/A"] * 3)
            page.locator('[data-metric="measure-tokens"]').click()
            expect(page.locator(".metric-line")).to_contain_text("No token usage reported")
            expect(page.locator(".bucket .segment")).to_have_count(0)
            expect(page.locator(".metric-guide").first).to_have_text("0")
            self.assertFalse(self.calls)
