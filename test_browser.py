"""Headless end-to-end checks using an isolated loopback server and a fake provider."""

import base64
import contextlib
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

import core
import extensions
import providers

HERE = Path(__file__).resolve().parent
QA = HERE / ".build" / "browser-checks"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
PROMPT = "Review the release notes"
QUESTION = "Which checks should I run before release?"
DRAFT = "Keep the original settings in a separate workspace."
REPLY = ("**Check the essentials first.**\n\n"
         "1. Send a message and reopen the conversation.\n"
         "2. Stop a running task and confirm the next one starts.\n"
         "3. Open a branch and compare both histories.\n\n"
         "Run the local checks with " + chr(96) + "python -m unittest" + chr(96) + ".")


def usage():
    now = int(time.time() * 1000)
    return {name: {"observedAtMs": now,
                   "session": {"usedPct": current, "resetAtMs": now + 3600000},
                   "weekly": {"usedPct": week, "resetAtMs": now + 86400000}}
            for name, current, week in [("codex", 12, 31), ("claude", 9, 22)]}


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        QA.mkdir(exist_ok=True, parents=True)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.workspace = self.root / "Workspace"
        self.workspace.mkdir()
        (self.workspace / "notes.md").write_text("Local release notes", encoding="utf-8")
        isolated = patch.object(providers, "WORKSPACE", self.workspace)
        self.enterContext(patch("core.socket.gethostname", return_value="MacBook-Pro.local"))
        isolated.start()
        self.addCleanup(isolated.stop)
        self.calls = []
        self.requests = []
        self.cancelled = threading.Event()
        self.errors = []

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append((model, text, history, image, dict(options)))
        if text == PROMPT:
            if not cancel.wait(25):
                raise TimeoutError("Expected a cancellation")
            self.cancelled.set()
            return "This cancelled reply should never appear."
        return REPLY

    @contextlib.contextmanager
    def site(self, engine, width, height, *, lose_ack=False, previews=False):
        cap = secrets.token_hex(32)
        with core.make_server(state_dir=self.root / "local", port=0, provider=self.provider,
                              usage_provider=usage, capability=cap) as server:
            extensions.start(server)
            worker = threading.Thread(target=server.serve_forever, args=(.05,))
            worker.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                browser = engine.launch(headless=True)
                try:
                    context = browser.new_context(viewport={"width": width, "height": height}, locale="en-US",
                                                  is_mobile=width < 700, has_touch=width < 700, color_scheme="light",
                                                  # Playwright's worker-blocking script itself throws inside
                                                  # a sandboxed WebKit frame. The preview permits no scripts.
                                                  service_workers="allow" if previews else "block")
                    context.add_cookies([dict(name="kestir", value=cap, url=base + "/", httpOnly=True, sameSite="Strict")])
                    page = context.new_page()
                    page.set_default_timeout(6500)
                    page.on("pageerror", lambda exc: self.errors.append(str(exc)))

                    def allow_local(route):
                        request = route.request
                        if previews and request.url.startswith("blob:" + base + "/"):
                            return route.continue_()
                        if not request.url.startswith(base + "/"):
                            self.errors.append("Unexpected external request")
                            route.abort()
                            return
                        if request.url == base + "/api/messages":
                            self.requests.append(request.post_data_json)
                            if lose_ack and len(self.requests) == 1:
                                # Server received and persisted the original POST. Drop only the response.
                                result = route.fetch()
                                self.assertEqual(result.status, 200)
                                result.dispose()
                                route.abort("failed")
                                return
                        route.continue_()
                    context.route("**/*", allow_local)
                    try:
                        response = page.goto(base + "/", wait_until="load")
                        self.assertEqual(response.status, 200)
                        expect(page.locator("#connected")).to_be_attached()
                        expect(page.locator("#workspace")).to_have_value("default")
                        expect(page.locator("#workspace")).to_be_enabled()
                        expect(page.locator("#usage [data-provider=codex] .weekly")).to_have_text("31%")
                        yield page, server
                        self.assertEqual(self.errors, [])
                    except BaseException:
                        if not page.is_closed():
                            page.screenshot(path=QA / f"qa-failure-{width}.png", timeout=2500)
                        raise
                    finally:
                        context.close()
                finally:
                    browser.close()
            finally:
                server.shutdown()
                worker.join(3)
                extensions.stop(server)

    def guard_view(self, page):
        issues = page.evaluate("""() => {
          const bad = [];
          const width = document.documentElement.clientWidth;
          if (width !== innerWidth || document.documentElement.scrollWidth > width + 1)
            bad.push('document width '+document.documentElement.scrollWidth+' / '+innerWidth);
          for (const id of ['main','dock','composer','queued','thread','messages']) {
            const node = document.getElementById(id);
            if (node.offsetWidth && node.scrollWidth>node.clientWidth+2)
              bad.push(id+' overflow '+node.scrollWidth+' / '+node.clientWidth);
          }
          for (const id of ['send','message','stop','provider','model','speed','effort','permission','open-sidebar','quick-new','branch','edit-chat','cancel-next']) {
            const node = document.getElementById(id);
            if (!node.getClientRects().length) continue;
            const r = node.getBoundingClientRect();
            const top = document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
            if (r.left < -1 || r.right > innerWidth+1 || r.bottom > innerHeight + 1 || r.top < -1)
              bad.push(id+' outside viewport');
            if (!node.contains(top)) bad.push(id+' obscured by '+(top?.id || top?.className));
          }
          if (document.querySelector('dialog[open]')) bad.push('dialog left open');
          return bad;
        }""")
        self.assertEqual(issues, [])

    @staticmethod
    def snap(page, name):
        page.screenshot(path=QA / f"{name}.png", animations="disabled")

    def conversation_settings(self, engine):
        with self.site(engine, 1280, 800) as (page, _):
            q = page.locator
            expect(q("#header-more, #header-activity")).to_have_count(0)
            expect(q("#edit-chat")).to_be_hidden()
            expect(q("#branch")).to_be_hidden()
            q("#message").fill(QUESTION)
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            edit = page.get_by_role("button", name="Edit conversation", exact=True)
            q('#session-options').click()
            edit.press("Enter")
            expect(page.get_by_role("dialog", name="Edit conversation")).to_be_visible()
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("#edit-title")).to_be_focused()
            expect(q("#clear-color")).to_have_attribute("aria-pressed", "true")
            q('#swatches [aria-label="Blue"]').press("Space")
            expect(q("#color-name")).to_have_text("Blue")
            expect(q("#clear-color")).to_have_attribute("aria-pressed", "false")
            page.keyboard.press("Escape")
            expect(q('#session-options')).to_be_focused()
            q('#session-options').click()
            edit.click()
            expect(q("#color-name")).to_have_text("No color")
            q("#edit-title").fill("Release checklist")
            q("#edit-group").fill("Product")
            q("#edit-color").fill("#38546a")
            expect(q("#color-name")).to_have_text("#38546A")
            q("#edit-save").click()
            expect(q("#title")).to_have_text("Release checklist")
            expect(q("#edit-dialog")).to_be_hidden()
            self.snap(page, "conversation-header-" + engine.name)
            q('#session-options').click()
            edit.click()
            expect(q("#edit-color")).to_have_value("#38546a")
            expect(q("#custom-color.selected")).to_be_visible()
            expect(q("#swatches [aria-pressed=true]")).to_have_count(0)
            q('#swatches [aria-label="Green"]').click()
            expect(q("#custom-color.selected")).to_have_count(0)
            expect(q("#swatches [aria-pressed=true]")).to_have_count(1)
            self.snap(page, "conversation-settings-" + engine.name)
            q("#edit-save").click()
            expect(q("#edit-dialog")).to_be_hidden()
            page.set_viewport_size({"width": 320, "height": 640})
            expect(q("#sidebar")).to_be_hidden()
            self.guard_view(page)
            q('#session-options').click()
            edit.click()
            expect(q("#color-name")).to_have_text("Green")
            shapes = q("#swatches > *").evaluate_all("""els => els.map(el => {
                const r=el.getBoundingClientRect();
                return [r.width, r.height, r.top, getComputedStyle(el).borderRadius];
            })""")
            self.assertEqual(len(shapes), 7)
            self.assertTrue(all(shape == shapes[0] for shape in shapes))
            self.assertEqual(shapes[0][0], shapes[0][1])
            self.assertEqual(shapes[0][3], "50%")
            self.assertTrue(q("#edit-dialog").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            q("#clear-color").click()
            self.snap(page, "conversation-compact-" + engine.name)
            q("#edit-save").click()
            expect(q("#edit-dialog")).to_be_hidden()
            q('#session-options').click()
            edit.click()
            expect(q("#clear-color")).to_have_attribute("aria-pressed", "true")
            q("#edit-cancel").click()
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#quick-new").click()
            expect(q("#edit-chat")).to_be_hidden()
            expect(q("#branch")).to_be_hidden()

    def test_conversation_settings_chromium(self):
        self.conversation_settings(self.playwright.chromium)

    def test_conversation_settings_webkit(self):
        self.conversation_settings(self.playwright.webkit)

    def test_desktop(self):
        with self.site(self.playwright.chromium, 1360, 850, lose_ack=True) as (page, server):
            q = page.locator
            self.guard_view(page)
            q("#message").fill(PROMPT)
            q("#message").press("Enter")
            page.keyboard.press("Enter")
            expect(q("#thread [data-status=running]")).to_have_count(1)
            self.assertEqual(len(self.requests), 2)
            self.assertEqual(self.requests[0], self.requests[1])
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(self.calls[0][4]["permission"], "read-only")
            q("#message").fill("Cancel this draft before it starts.")
            q("#message").press("Enter")
            expect(q("#queued")).to_be_visible()
            q("#message").fill(QUESTION)
            q("#message").press("Enter")
            expect(q("#queue-count")).to_have_text("2 queued")
            self.guard_view(page)
            self.snap(page, "browser-desktop-queue")
            q("#cancel-next").click()
            expect(q("#queue-count")).to_have_text("1 queued")
            q("#stop").click()
            expect(q("#thread .reply")).to_have_count(1, timeout=8000)
            expect(q("#thread [data-status=stopped]")).to_have_count(2)
            self.assertTrue(self.cancelled.is_set())
            self.assertEqual([x[1] for x in self.calls], [PROMPT, QUESTION])
            self.assertEqual(self.calls[-1][2], [(PROMPT, core.UNFINISHED)])
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#branch").click()
            expect(q(".tree-row[data-child]")).to_have_count(1)
            expect(q("#thread .turn")).to_have_count(1)
            expect(q("#thread .reply")).to_contain_text("Check the essentials")
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#edit-chat").click()
            q("#edit-title").fill("Release checklist")
            q("#edit-group").fill("Product")
            q("#edit-save").click()
            expect(q("#title")).to_have_text("Release checklist")
            self.guard_view(page)
            self.snap(page, "browser-desktop-branch")
            q("#new-chat").click()
            q("#provider").select_option("claude")
            q("#effort").select_option("high")
            expect(q("#permission option[value=bypass]")).to_have_text("Bypass permission")
            expect(q("#permission")).to_have_value("read-only")
            q("#permission").select_option("bypass")
            expect(q("dialog[open]")).to_have_count(0)
            expect(q("#permission")).to_have_value("bypass")
            q("#file").set_input_files({"name":"example.png", "mimeType":"image/png", "buffer":PNG})
            expect(q("#attachment")).to_be_visible()
            page.wait_for_function("document.querySelector('#attachment img').naturalWidth===1")
            q("#message").fill("Review this screenshot")
            q("#send").click()
            expect(q("#thread .reply")).to_have_count(1)
            expect(q("#thread .user").locator(".sent-image img")).to_have_count(1)
            expect(q("#permission")).to_have_value("bypass")
            self.assertEqual(self.calls[-1][0], "claude")
            self.assertEqual(self.calls[-1][3], PNG)
            self.assertEqual(self.calls[-1][4]["permission"], "bypass")
            self.assertEqual(self.calls[-1][4]["effort"], "high")
            self.guard_view(page)
            self.snap(page, "browser-desktop-claude")
            q("#new-chat").click()
            expect(q("#permission")).to_have_value("read-only")
            with page.expect_response(lambda r:r.url.endswith("/api/drafts") and r.request.method=="POST"
                                      and r.request.post_data_json.get("text")==DRAFT) as saved:
                q("#message").fill(DRAFT)
            self.assertEqual(saved.value.status, 200)
            self.assertEqual(len(server.chat.list_chats()["chats"]), 3)
        # New browser, port, cookie, Python server and SQLite connection. No sessionStorage survives.
        with self.site(self.playwright.chromium, 1360, 850) as (page, server):
            expect(page.locator("#message")).to_have_value(DRAFT)
            expect(page.locator("button.chat")).to_have_count(3)
            self.assertEqual(len(self.calls), 3)
            self.guard_view(page)
            self.snap(page, "browser-desktop-restored")

    def phone(self, width, height):
        with self.site(self.playwright.webkit, width, height) as (page, server):
            q = page.locator
            self.guard_view(page)
            self.snap(page, f"browser-webkit-{width}-new")
            # Return on a touch keyboard starts a new line; only Send sends.
            q("#message").fill("first line")
            q("#message").press("Enter")
            q("#message").press_sequentially("second")
            expect(q("#message")).to_have_value("first line\nsecond")
            expect(q("#thread [data-status=running]")).to_have_count(0)
            self.assertEqual(len(self.calls), 0)
            q("#message").fill(PROMPT)
            q("#send").tap()
            expect(q("#thread [data-status=running]")).to_have_count(1)
            q("#message").fill(QUESTION)
            q("#send").tap()
            expect(q("#queued")).to_be_visible()
            self.guard_view(page)
            self.snap(page, f"browser-webkit-{width}-queue")
            q("#stop").tap()
            expect(q("#thread .reply")).to_have_count(1, timeout=8000)
            self.guard_view(page)
            self.snap(page, f"browser-webkit-{width}-chat")
            q("#open-sidebar").tap()
            expect(q("#sidebar")).to_be_visible()
            self.snap(page, f"browser-webkit-{width}-sidebar")
            q("#new-chat").tap()
            expect(q("#sidebar")).to_be_hidden()
            q("#permission").select_option("bypass")
            expect(q("dialog[open]")).to_have_count(0)
            expect(q("#permission")).to_have_value("bypass")
            self.guard_view(page)
            self.assertEqual(len(self.calls), 2)
            self.assertFalse(server.chat.busy())

    def test_webkit_390(self):
        self.phone(390, 844)

    def test_webkit_320(self):
        self.phone(320, 640)


if __name__ == "__main__":
    unittest.main()
