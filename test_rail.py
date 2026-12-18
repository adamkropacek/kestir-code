"""Right tool rail, its panels and the header and footer bindings. Synthetic data on loopback only."""

import os
import subprocess
import threading
import unittest
from collections import deque
from unittest.mock import patch

from playwright.sync_api import expect

import events
import test_browser
import test_history_view
import workspace

GIT = next((item for item in workspace.GIT_BINARIES if os.access(item, os.X_OK)), None)
TOP = ["Files", "Git", "Agents"]
BOTTOM = ["Outline", "Review", "Terminal"]
CANARY = "synthetic-command-canary"
RECTS = """els => els.map(el => {
  const box = el.getBoundingClientRect(), icon = el.querySelector('svg').getBoundingClientRect();
  const label = el.querySelector('span'), text = label.getBoundingClientRect();
  return {name:label.textContent, top:box.top, bottom:box.bottom, height:box.height, icon:[icon.width, icon.height],
          gap:text.top-icon.bottom, font:getComputedStyle(label).fontSize,
          offsets:[icon, text].map(r => Math.abs(r.left+r.width/2-box.left-box.width/2))};
})"""
REACHABLE = """el => {
  const r = el.getBoundingClientRect();
  return r.width>0 && r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight &&
    el.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2));
}"""


class Rail(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    append_turns = staticmethod(test_history_view.HistoryView.append_turns)

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        for change in (patch.object(test_browser, "QA", self.root),
                       patch.object(events, "_ACTIONS", deque(maxlen=150))):
            change.start()
            self.addCleanup(change.stop)

    def open_sample(self, page, server, count):
        self.append_turns(server, 0, count)
        page.evaluate("kestir.reload()")
        page.evaluate("kestir.openChat('sample')")
        expect(page.locator("#thread .turn")).to_have_count(min(count, 40))

    def test_desktop_rail(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, _):
            q = page.locator
            self.assertTrue(page.evaluate("""() => {
              const rail = document.getElementById('extra-tools');
              return rail.parentElement===document.body && rail.previousElementSibling.id==='extra-panel';
            }"""))
            self.assertEqual(q("#extra-tools").bounding_box(), {"x": 1292, "y": 0, "width": 68, "height": 850})
            expect(q("#panel-menu")).to_be_hidden()
            items = q("#extra-buttons button").evaluate_all(RECTS)
            self.assertEqual([item["name"] for item in items], TOP + BOTTOM)
            for item in items:
                self.assertEqual((item["height"], item["icon"], item["font"]), (58, [19, 19], "11px"), item)
                self.assertAlmostEqual(item["gap"], 4, delta=.6)
                self.assertLess(max(item["offsets"]), 1, item)
            self.assertEqual([item["top"] for item in items[:len(TOP)]], [63, 121, 179])
            self.assertEqual([item["bottom"] for item in items[len(TOP):]], [734, 792, 850])
            page.evaluate("document.documentElement.dataset.theme='dark'")
            style = q("#extra-tools").evaluate("el => [getComputedStyle(el).backgroundColor, getComputedStyle(el).borderLeft]")
            self.assertEqual(style[0], "rgb(16, 16, 16)")
            expect(q("body")).to_have_css("background-color", "rgb(0, 0, 0)")
            expect(q("#sidebar")).to_have_css("background-color", style[0])
            self.assertTrue(style[1].startswith("1px solid"))
            self.assertEqual(q("header").evaluate("el => getComputedStyle(el).borderBottomWidth"), "1px")
            q("#show-files").click()
            expect(q("#show-files")).to_have_attribute("aria-pressed", "true")
            panel, rail = q("#extra-panel").bounding_box(), q("#extra-tools").bounding_box()
            self.assertEqual((panel["x"] + panel["width"], rail["x"]), (1292, 1292))
            expect(q("#extra-panel")).to_have_css("border-left-width", "1px")
            expect(q("#extra-panel")).to_have_css("background-color", style[0])
            expect(q("#extra-panel .x-bar")).to_have_css("border-bottom-width", "1px")
            self.assertIn("inset", q("#show-files").evaluate("el=>getComputedStyle(el).boxShadow"))
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 1360)
            # A short window scrolls the rail instead of losing the lower controls.
            page.set_viewport_size({"width": 1360, "height": 400})
            q("#show-terminal").click()
            expect(q("#panel-heading")).to_have_text("Terminal")

    def test_panel_never_covers_a_focusable_editor(self):
        with self.site(self.playwright.webkit, 1150, 760) as (page, server):
            q = page.locator
            self.open_sample(page, server, 2)
            q("#message").fill("Do not send")
            q("#show-files").click()
            for width in (1251, 1150, 1061, 1060, 951):
                page.set_viewport_size(dict(width=width, height=760))
                self.assertTrue(q("#send").evaluate(REACHABLE), width)
                main = q("#main").bounding_box()
                self.assertLessEqual(main["x"] + main["width"], q("#extra-panel").bounding_box()["x"] + 1)
            page.set_viewport_size(dict(width=460, height=520))
            expect(q("#message")).to_be_hidden()
            # WebKit applies the CSS breakpoint before delivering matchMedia's
            # change event, which closes the sidebar and reveals this button.
            expect(q("#sidebar")).to_be_hidden()
            q("#open-sidebar").click(trial=True)
            self.assertTrue(q("#open-sidebar").evaluate(REACHABLE))
            for _ in range(18):
                page.keyboard.press("Tab")
                self.assertFalse(page.evaluate("document.getElementById('dock').contains(document.activeElement)"))
            q("#close-panel").click()
            expect(q("#message")).to_be_visible()
            expect(q("#message")).to_have_value("Do not send")
            self.assertFalse(self.calls)

    def test_hidden_reply_is_read_only_after_closing_the_panel(self):
        release = threading.Event()

        def run(*args, **kwargs):
            release.wait(8)
            return "Complete"

        self.provider = run
        with self.site(self.playwright.chromium, 460, 520) as (page, server):
            q = page.locator
            q("#message").fill("Test")
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_have_count(1)
            cid = page.evaluate("kestir.active")
            q("#panel-menu").click()
            q("#show-files").click()
            expect(q("#main")).to_be_hidden()
            seen = []
            page.on("request", lambda r: seen.append(r.url) if r.url.endswith("/api/read") else None)
            release.set()
            expect(q("#thread [data-status=done]")).to_have_count(1)
            self.assertTrue(server.chat.detail(cid)["unread_request_id"])
            self.assertFalse(seen)
            with page.expect_response("**/api/read"):
                q("#close-panel").click()
            self.assertIsNone(server.chat.detail(cid)["unread_request_id"])

    def test_same_workspace_does_not_keep_another_chats_preview(self):
        with self.site(self.playwright.chromium, 1330, 780) as (page, server):
            q = page.locator
            self.open_sample(page, server, 1)
            q("#show-files").click()
            q("[data-entry='notes.md']").click()
            expect(q(".x-markdown")).to_have_text("Local release notes")
            page.evaluate("kestir.openChat(null)")
            expect(q("[data-entry='notes.md']")).to_be_visible()
            expect(q(".x-markdown")).to_have_count(0)

    def test_environment_webkit(self):
        self.check_environment(self.playwright.webkit)

    def test_environment_chromium(self):
        self.check_environment(self.playwright.chromium)

    def check_environment(self, engine):
        with self.site(engine, 1380, 800) as (page, server):
            q = page.locator
            project = (self.root / engine.name / ("Release notes " * 7).strip()).resolve()
            project.mkdir(parents=True)
            (project / "plan.txt").write_text("Project only")
            folder = server.chat.register_workspace(project)
            self.append_turns(server, 0, 1)
            page.reload()
            page.evaluate("kestir.openChat('sample')")
            expect(q("#thread .turn")).to_have_count(1)
            q("#show-files").click()
            expect(q(".env-path")).to_have_text(str(self.workspace))
            expect(q("#panel-folder")).to_have_text("Workspace")
            q("#panel-folder").press("Enter")
            expect(q("#workspace-menu [aria-checked=true]")).to_be_focused()
            page.keyboard.press("Escape")
            expect(q("#panel-folder")).to_be_focused()
            q("#panel-folder").click()
            q("#workspace-menu button").nth(1).click()
            expect(q("#workspace")).to_have_value(folder["id"])
            expect(q(".env-path")).to_have_text(str(project))
            expect(q("[data-entry='plan.txt']")).to_be_visible()
            q("[data-entry='plan.txt']").click()
            expect(q(".x-code")).to_have_text("Project only")
            page.evaluate("kestir.flushDrafts()")
            self.assertEqual(server.chat.detail("sample")["workspace_id"], folder["id"])
            page.evaluate("kestir.openChat(null)")
            expect(q(".env-path")).to_have_text(str(self.workspace))
            expect(q("[data-entry='notes.md']")).to_be_visible()
            expect(q("#panel-content")).not_to_contain_text("Project only")
            page.evaluate("kestir.openChat('sample')")
            expect(q("[data-entry='plan.txt']")).to_be_visible()
            page.set_viewport_size(dict(width=320, height=500))
            expect(q("#extra-panel")).to_have_css("width", "320px")
            q("#panel-folder").click(trial=True)
            self.assertTrue(q("#panel-folder").evaluate(REACHABLE))
            self.assertTrue(q("#panel-environment").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            q("#panel-folder").click()
            self.assertTrue(q("#workspace-menu [aria-checked=true]").evaluate(REACHABLE))
            page.keyboard.press("Escape")
            expect(q("#extra-panel")).to_be_visible()

    def test_running_folder_is_distinct_from_next_message(self):
        with self.site(self.playwright.webkit, 1400, 840) as (page, server):
            q = page.locator
            folder = (self.root / "Project").resolve()
            folder.mkdir()
            wid = server.chat.register_workspace(folder)["id"]
            page.reload()
            q("#workspace").select_option(wid)
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_have_count(1)
            q("#show-files").click()
            expect(q(".env-active")).to_be_hidden()
            q("#panel-folder").click()
            q("#workspace-menu button").first.click()
            expect(q(".env-active")).to_contain_text("Running on")
            expect(q(".env-active")).to_contain_text(str(folder))
            expect(q(".env-label")).to_contain_text("Next message")
            expect(q(".env-path")).to_have_text(str(self.workspace))
            expect(q("[data-entry='notes.md']")).to_be_visible()
            self.assertEqual(self.calls[0][-1]["workspace"], str(folder))
            q("#stop").click()
            expect(q(".env-active")).to_be_hidden()
            expect(q(".env-label")).to_contain_text("Environment")

    def test_outline(self):
        with self.site(self.playwright.chromium, 1340, 800) as (page, server):
            q = page.locator
            rows = q("#outline-prompts button")
            q("#show-outline").click()
            expect(q("#panel-content")).to_contain_text("Open a conversation")
            expect(q("#outline-earlier")).to_be_hidden()
            self.open_sample(page, server, 93)
            expect(rows).to_have_count(40)
            expect(rows.first).to_contain_text("Question 53")
            rows.nth(3).click()
            expect(rows.nth(3)).to_have_attribute("aria-current", "true")
            offset = """id => document.querySelector(`[data-request-id="${id}"]`).getBoundingClientRect().top -
                        document.getElementById('messages').getBoundingClientRect().top"""
            self.assertAlmostEqual(page.evaluate(offset, "turn-56"), 16, delta=1)
            # A failed page load is reported by the same button, then a retry continues.
            page.route("**/page/40/*", lambda route: route.abort("failed"))
            q("#outline-earlier").click()
            expect(q("#outline-earlier")).to_contain_text("Retry", timeout=9000)
            page.unroute("**/page/40/*")
            q("#outline-earlier").click()
            expect(rows).to_have_count(80)
            expect(q("#outline-earlier")).to_contain_text("13 remaining")
            expect(q("#outline-prompts [aria-current]")).to_contain_text("Question 56")
            q("#outline-earlier").click()
            expect(rows).to_have_count(93)
            expect(q("#outline-earlier")).to_be_hidden()
            rows.first.click()
            self.assertAlmostEqual(page.evaluate(offset, "turn-0"), 24, delta=9)
            self.append_turns(server, 93, 94)
            page.evaluate("kestir.reload()")
            expect(rows).to_have_count(94)
            page.evaluate("kestir.openChat(null)")
            expect(rows).to_have_count(0)
            self.assertEqual(self.calls, [])

    def git(self, *args):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.root), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run([GIT, "-c", "user.name=QA", "-c", "user.email=qa@example.test", "-c", "commit.gpgsign=false",
                               "-C", str(self.workspace), *args], env=env, check=True, capture_output=True).stdout

    @unittest.skipUnless(GIT, "Git is not installed")
    def test_review(self):
        nested = self.workspace / "with spaces"
        nested.mkdir()
        files = {self.workspace/"notes.md": "one\ntwo\n", nested/"café.py": "a = 1\n", self.workspace/"old.txt": "old\n"}
        for path, text in files.items():
            path.write_text(text, encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git("commit", "-qm", "Synthetic base")
        (self.workspace/"notes.md").write_text("one\ndiff --git a/x b/x\n++ three\n", encoding="utf-8")
        (nested/"café.py").write_text("a = 2\n", encoding="utf-8")
        (self.workspace/"old.txt").unlink()
        (self.workspace/"new.txt").write_text("new\n", encoding="utf-8")

        def state():
            return self.git("status", "--porcelain"), {p.name: p.read_bytes() for p in self.workspace.rglob("*")
                                                       if p.is_file() and ".git" not in p.parts}

        before = state()
        with self.site(self.playwright.chromium, 1340, 800) as (page, _):
            q, actions = page.locator, []
            page.on("request", lambda r: actions.append(r.post_data_json["action"]) if r.url.endswith("/api/workspace") else None)
            q("#show-review").click()
            expect(q("#panel-content h3")).to_have_text("4 changed files · +3 -3")
            expect(q("#panel-content")).to_contain_text("on main")
            notes = q('[data-change="notes.md"]')
            for path, label in {"notes.md": "Modified · +2 -1", "with spaces/café.py": "Modified · +1 -1",
                                "old.txt": "Deleted · +0 -1", "new.txt": "New"}.items():
                expect(q(f'[data-change="{path}"] small')).to_have_text(label)
            if notes.get_attribute("open") is None:
                notes.locator("summary").click()
            expect(notes.locator(".add")).to_have_text("+diff --git a/x b/x\n+++ three")
            expect(notes.locator(".del")).to_have_text("-two")
            q('[data-change="old.txt"] summary').click()
            expect(q('[data-change="old.txt"] .del')).to_have_text("-old")
            expect(q('[data-change="old.txt"] button')).to_have_count(0)
            q('[data-change="new.txt"] summary').click()
            expect(q('[data-change="new.txt"]')).to_contain_text("no earlier version")
            q('[data-change="new.txt"] button').click()
            expect(q("#panel-heading")).to_have_text("Files")
            expect(q("#panel-content pre")).to_have_text("new\n")
            # The original Git view keeps working next to Review.
            q("#show-git").click()
            expect(q("#panel-content .x-section").first).to_have_text("main")
            self.assertLessEqual(set(actions), {"git", "list", "preview"})
        self.assertEqual(state(), before)

    def test_terminal(self):
        with self.site(self.playwright.webkit, 1340, 800) as (page, server):
            q = page.locator
            self.append_turns(server, 0, 1)
            events.progress({"chat_id": "sample", "request_id": "turn-0"}, {"type": "item.started", "item": {"type": "web_search"}})
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_have_count(1)
            q("#show-terminal").click()
            expect(q("#terminal-activity")).to_have_text("No commands or tools recorded for this chat.")
            expect(q("#panel-content")).to_contain_text("No command transcript is available")
            options = self.calls[0][-1]
            events.progress(options, {"type": "item.started", "item": {"type": "command_execution", "command": CANARY}})
            events.progress(options, {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": CANARY}}]}})
            expect(q("#terminal-activity button")).to_have_count(2)
            self.assertEqual(q("[data-action]").evaluate_all("els => els.map(el => el.dataset.action).sort()"),
                             ["Read", "Run command"])
            self.assertNotIn(CANARY, page.content())
            expect(q("#extra-panel").locator("input, textarea, select, [contenteditable]")).to_have_count(0)
            q('[data-action="Run command"]').click()
            expect(q("#thread [data-status=running]")).to_be_in_viewport()
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_have_count(1)
            self.assertEqual(len(self.calls), 1)

    def test_navigation_header_and_footer(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            q = page.locator
            second = self.root / "Second"
            second.mkdir()
            with server.chat.lock, server.chat.db as db:
                db.execute("INSERT INTO workspaces(id,path) VALUES ('second',?)", (str(second.resolve()),))
            expect(q("#loops-count")).to_have_text("4 Active")
            for name, part in (("loops", "#loops-count"), ("more", ".x-go")):
                row, mark = q(f"#show-{name}").bounding_box(), q(f"#show-{name}").locator(part).bounding_box()
                self.assertLess(row["x"] + row["width"] - mark["x"] - mark["width"], 16, name)
            q("#show-loops").click()
            q('[data-loop="drafts"] input').uncheck()
            expect(q("#loops-count")).to_have_text("3 Active")
            self.assertFalse(next(x for x in server.maintenance.status()["loops"] if x["id"] == "drafts")["enabled"])
            for control, heading, text in (("footer-analytics", "Analytics", "All conversations"),
                                           ("footer-settings", "Settings", "Accent color"),
                                           ("show-more", "More", "Analytics"),
                                           ("footer-machine", "This Mac", "Running now")):
                # Analytics occupies the workspace until the user returns to the chat.
                if control=="footer-settings":
                    expect(q("#main")).to_be_hidden()
                    q("#close-panel").click()
                q("#" + control).click()
                expect(q("#panel-heading")).to_have_text(heading)
                expect(q("#panel-content")).to_contain_text(text)
                expect(q("#" + control)).to_have_attribute("aria-pressed", "true")
                expect(q("[id^=footer-][aria-pressed=true], #extra-nav [aria-pressed=true]")).to_have_count(1)
                if control=="footer-settings":
                    q("#panel-content #show-activity").click()
                    expect(q("#panel-heading")).to_have_text("Activity")
                    expect(q("#panel-content")).to_contain_text("No recent activity")
            q("[data-workspace=second]").click()
            expect(q("[data-workspace=second]")).to_have_attribute("aria-pressed", "true")
            expect(q("#workspace")).to_have_value("second")
            page.keyboard.press("Escape")
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("#footer-machine")).to_be_focused()
            self.open_sample(page, server, 2)
            q("#header-agents").click()
            expect(q("#panel-heading")).to_have_text("Subagents")
            expect(q("#show-agents")).to_have_attribute("aria-pressed", "true")
            q("#header-agents").click()
            expect(q("#extra-panel")).to_be_hidden()

    def narrow_menu(self, engine, width, height):
        with self.site(engine, width, height) as (page, server):
            q = page.locator
            self.open_sample(page, server, 3)
            expect(q("#panel-entry > #extra-tools")).to_have_count(1)
            expect(q("#extra-buttons")).to_be_hidden()
            for name in TOP + BOTTOM:
                self.assertTrue(q("#panel-menu").evaluate(REACHABLE), name)
                q("#panel-menu").click()
                expect(q("#panel-menu")).to_have_attribute("aria-expanded", "true")
                item = q("#show-" + name.lower())
                self.assertTrue(item.evaluate(REACHABLE), name)
                item.click()
                expect(q("#extra-buttons")).to_be_hidden()
                expect(q("#panel-heading")).to_have_text("Subagents" if name=="Agents" else name)
                q("#close-panel").click()
                expect(q("#panel-menu")).to_be_focused()
            page.keyboard.press("Enter")
            expect(q("#extra-buttons")).to_be_visible()
            page.keyboard.press("Escape")
            expect(q("#extra-buttons")).to_be_hidden()
            expect(q("#panel-menu")).to_be_focused()
            q("#panel-menu").click()
            q("#show-outline").click()
            q("#outline-prompts button").first.click()
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("[data-request-id=turn-0]")).to_be_in_viewport()
            page.set_viewport_size({"width": 1061, "height": 760})
            expect(q("body > #extra-tools #show-review")).to_be_visible()
            expect(q("#panel-menu")).to_be_hidden()
            page.set_viewport_size({"width": 1060, "height": 760})
            expect(q("#panel-entry #panel-menu")).to_be_visible()

    def test_narrow_menu_1060(self):
        self.narrow_menu(self.playwright.chromium, 1060, 760)

    def test_narrow_menu_390(self):
        self.narrow_menu(self.playwright.webkit, 390, 844)

    def test_phone_has_no_dead_controls(self):
        with self.site(self.playwright.chromium, 1360, 850) as (page, _):
            phone = page.context.new_page()

            def local(route):
                name = route.request.url.removeprefix("https://phone.test/") or "index.html"
                if name in ("index.html", "extras.js", "controls.js", "markdown.js"):
                    route.fulfill(path=test_browser.HERE / name)
                else:
                    route.fulfill(json={"chats": [], "drafts": []})
            phone.route("https://phone.test/**", local)
            phone.goto("https://phone.test/")
            for name in ("extra-tools", "panel-entry", "extra-nav", "footer-settings", "footer-machine", "footer-analytics",
                         "edit-chat", "branch", "header-agents"):
                expect(phone.locator("#" + name)).to_be_hidden()


if __name__ == "__main__":
    unittest.main()
