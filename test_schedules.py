"""Isolated scheduler tests. Never use native providers, installed state or a network service."""
from datetime import datetime
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core
import providers
import schedules


class LocalSchedules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root))
        self.clock = self.enterContext(patch.object(schedules, "now", return_value=1800000000000))
        self.calls = []
        self.ready = threading.Event()
        self.ready.set()
        self.chat = core.Chat(self.root / "state", self.fake)
        self.addCleanup(self.chat.close)
        self.server = SimpleNamespace(chat=self.chat)
        schedules.start(self.server)
        self.addCleanup(schedules.stop, self.server)
        self.addCleanup(self.ready.set)
        self.folder = self.root / "Workspace"
        self.folder.mkdir()
        self.wid = self.chat.register_workspace(self.folder)["id"]
        self.item = dict(action="create", id="daily_notes", name="Review notes", prompt="Check notes.",
                         provider="claude", workspace_id=self.wid, kind="manual", at=None, minutes=None)
        self.run = dict(action="run", id=self.item["id"], confirmed=True, request_id="confirmed")

    def fake(self, name, text, history, image, cancel, *, options):
        self.calls.append((name, text, history, options))
        if not self.ready.wait(3):
            raise TimeoutError
        return "Synthetic answer"

    def api(self, body=None):
        return schedules.route(self.server, "GET" if body is None else "POST", "/api/schedules", body or {})

    def advance(self, ms):
        self.clock.return_value += ms
        self.server.schedules.tick()

    def idle(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=3))

    def test_create_confirm_repeat_and_reopen(self):
        self.assertEqual(self.api(), dict(loops=[], runs=[], active=0))
        self.assertEqual(self.api(self.item), self.api(self.item))
        self.assertIsNone(self.api()["loops"][0]["next_run"])
        for bad in (dict(self.run, confirmed=False), dict(self.run, confirmed=1), dict(self.run, permission="bypass")):
            with self.assertRaises(core.Problem):
                self.api(bad)
        self.assertFalse(self.calls)
        self.api(self.run)
        self.idle()
        schedules.stop(self.server)
        schedules.start(self.server)
        data = self.api(self.run)
        self.assertEqual(len(data["runs"]), 1)
        self.assertEqual(data["runs"][0]["status"], "done")
        self.assertEqual(len(self.calls), 1)
        name, prompt, history, options = self.calls[0]
        self.assertEqual((name, prompt, history), ("claude", "Check notes.", []))
        self.assertEqual(options["permission"], "read-only")
        self.assertEqual(options["workspace"], str(self.folder))
        self.assertEqual(data["runs"][0]["chat_id"], options["chat_id"])
        self.assertEqual(self.chat.detail(options["chat_id"])["messages"][0]["reply"], "Synthetic answer")

    def test_pause_resume_interval_busy_and_wake(self):
        data = self.api(dict(self.item, kind="interval", minutes=1))
        self.assertEqual(data["loops"][0]["next_run"], self.clock.return_value + 60000)
        action = dict(action="pause", id=self.item["id"])
        self.assertEqual(self.api(action)["active"], 0)
        self.advance(120000)
        self.assertFalse(self.api()["runs"])
        self.api(dict(action, action="resume"))
        self.ready.clear()
        for i in range(12):
            self.advance(5000)
        self.advance(0)
        self.assertEqual(len(self.api()["runs"]), 1)
        with self.assertRaises(core.Problem):
            self.api(self.run)
        for i in range(12):
            self.advance(5000)
        self.assertEqual(self.api()["runs"][0]["status"], "busy")
        self.ready.set()
        self.idle()
        self.advance(1800000)
        self.assertEqual(self.api()["runs"][0]["status"], "missed")
        self.assertEqual(len(self.calls), 1)
        schedules.stop(self.server)
        self.clock.return_value += 7200000
        schedules.start(self.server)
        self.advance(0)
        self.assertGreater(self.api()["loops"][0]["next_run"], self.clock.return_value)
        self.assertEqual(len(self.calls), 1)

    def test_concurrent_confirmation_and_timer(self):
        self.api(self.item)
        with self.chat.lock:
            self.chat.save_draft(dict(text=self.item["prompt"], provider=self.item["provider"], request_id="other"))
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            batches = list(pool.map(self.api, [self.run] * 8))
        self.idle()
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(all(len(item["runs"]) == 1 for item in batches))
        self.assertEqual(self.chat.drafts()["drafts"][0]["text"], self.item["prompt"])

    def test_daily_wall_clock(self):
        self.clock.return_value = int(datetime(2027, 1, 15, 8, 59, 59).timestamp() * 1000)
        schedules.stop(self.server)
        schedules.start(self.server)
        self.api(dict(self.item, kind="daily", at="09:00"))
        self.advance(1000)
        self.idle()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(datetime.fromtimestamp(self.api()["loops"][0]["next_run"]/1000), datetime(2027, 1, 16, 9))

    def test_invalid_and_disappearing_folder(self):
        for bad in (dict(kind="interval", minutes=True), dict(kind="interval", minutes=0),
                    dict(kind="daily", at="25:00"), dict(kind="daily", at="1:01"),
                    dict(workspace_id="unknown"), dict(provider="shell"), dict(prompt="  "),
                    dict(permission="workspace-write"), dict(chat_id="other"), dict(name="\0")):
            with self.assertRaises(core.Problem):
                self.api(dict(self.item, **bad))
        self.assertEqual(self.api()["active"], 0)
        self.api(self.item)
        self.folder.rename(self.root / "elsewhere")
        with self.assertRaises(core.Problem):
            self.api(self.run)
        self.assertEqual(self.api()["runs"][0]["status"], "error")
        self.assertEqual(self.calls, [])

    def test_panel_in_webkit(self):
        from playwright.sync_api import sync_playwright, expect
        with sync_playwright() as pw:
            browser = pw.webkit.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 330, "height": 800})
                page.set_default_timeout(4000)
                page.route("**/*", lambda route: route.abort())
                page.set_content('<div id="panel-content"><div id="host"></div></div>')
                issues = []
                page.on("pageerror", lambda exc: issues.append(str(exc)))
                page.expose_function("localCall", lambda name, body: self.chat.workspaces() if name == "workspaces" else self.api(body))
                page.add_script_tag(path=str(Path(__file__).with_name("schedules.js")))
                page.evaluate("""() => {
                  let serial=0;
                  if (!crypto.randomUUID) crypto.randomUUID=()=> 'local_'+(++serial);
                  window.visited=null;
                  window.app={workspace:'default', api:(name, body)=>localCall(name,body || null), openChat:id=>window.visited=id};
                  return kestirSchedules.mount(document.querySelector('#host'),app,()=>{});
                }""")
                def click(text):
                    page.get_by_role("button", name=text, exact=True).click()
                click("New loop")
                page.get_by_label("Name", exact=True).fill("Review <notes>")
                page.locator('select[aria-label="Folder"]').select_option(self.wid)
                page.get_by_label("Prompt", exact=True).fill("Read only.")
                page.locator('select[aria-label="Schedule"]').select_option("interval")
                page.get_by_label("Every (minutes)").fill("25")
                click("Save and enable")
                click("Pause")
                expect(page.get_by_text("Paused", exact=True)).to_be_visible()
                self.assertEqual(page.evaluate("kestirSchedules.count(app)"), 0)
                click("Resume")
                expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
                click("Run now")
                click("Cancel")
                self.assertFalse(self.calls)
                click("Run now")
                click("Confirm run")
                page.locator("details button.ls-row").click()
                self.idle()
                self.assertEqual(page.evaluate("window.visited"), self.calls[0][-1]["chat_id"])
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(issues, [])
            finally:
                browser.close()
