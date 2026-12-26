"""Local reply actions. No real app, Finder or provider is invoked."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from test_reply_links import Base, core, serve
import test_browser
from playwright.sync_api import expect


@unittest.skipIf(os.name == "nt", "Mac host")
class FileTargets(Base):
    def setUp(self):
        super().setUp()
        self.chat = core.Chat(self.home / "db", lambda *a, **k: "ok")
        self.addCleanup(self.chat.close)
        self.directory = self.project / "docs"
        self.page = self.directory / "My plan.HTM"
        self.page.write_text("<h1 id='clips'>Example</h1>")

    def get(self, target, action=None, workspace="default"):
        data = {"workspace_id": workspace, "view": str(target)}
        if action:
            data["action"] = action
        return serve.view(self.chat, data)

    def test_fragment_is_never_part_of_a_file_operation(self):
        key = self.get(self.directory)["workspace_id"]
        for section in ("clips", "day-1", "café one", "/another.html#x", "../other", "x" * 800):
            target = "./My plan.HTM#" + section
            for action in (None, "preview", "native", "reveal"):
                with self.subTest(section=section[:20], action=action):
                    item = self.get(target, action, key)
                    self.assertEqual((item["root"], item["path"]), (str(self.directory), self.page.name))
                    if action == "reveal":
                        self.assertEqual(item, {"root": str(self.directory), "path": self.page.name, "reveal": "1"})
                        continue
                    self.assertEqual(item["fragment"], section)
                    self.assertEqual("page" in item, action != "preview")
                    if action != "preview":
                        self.assertEqual(item["inode"], str(self.page.stat().st_ino))
        literal = self.directory / "My plan.HTM#notes.txt"
        literal.write_text("A different file")
        self.assertEqual(self.get(literal, "reveal")["path"], literal.name)
        self.assertNotIn("page", self.get(literal))
        self.assertNotIn("fragment", self.get(literal))
        self.assertNotIn("fragment", self.get(self.page))

    def test_document_action_respects_existing_limits(self):
        report = self.directory / "table.csv"
        report.write_text("example")
        self.assertEqual(self.get(report, "native")["inode"], str(report.stat().st_ino))
        for file in (self.directory, self.project / "core.py", report):
            self.assertNotIn("native", self.get(file, "preview"))
        self.assertNotIn("native", self.get(self.project / "core.py", "native"))
        report.chmod(0o755)
        self.assertNotIn("native", self.get(report, "native"))
        alias = self.directory / "alias.html"
        alias.symlink_to(self.page)
        for action in ("native", "preview", "reveal"):
            item = self.get(str(alias) + "#part", action)
            self.assertFalse({"page", "native", "reveal"} & set(item or {}))
            self.assertIsNone(self.get("no\nfile.html#part", action))
        self.assertEqual(self.get(self.directory, "reveal")["path"], ".")


@unittest.skipIf(os.name == "nt", "Mac host")
class ReplyActions(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def test_trusted_actions_and_preview(self):
        with self.site(self.playwright.chromium, 1280, 800, previews=True) as (page, server):
            self.enterContext(patch.dict(os.environ, HOME=str(self.root.resolve())))
            folder = self.root.resolve() / "Docs"
            folder.mkdir()
            (folder / "plan.html").write_text(
                '<style>article{display:none}</style><article id="clips"><h1>Clips</h1></article>'
                '<script>document.body.innerText="Scripts ran"</script>')
            (folder / "report.csv").write_text("one,two")
            view = server.chat.view(folder)
            src = Path(__file__).parent / "macos/KestirLocal.swift"
            guard = src.read_text().split('let linkClicks = WKUserScript(source: """', 1)[1].split('"""', 1)[0]
            page.add_script_tag(content=guard)
            page.evaluate("""folder => {
              window.requests=[];
              const send = reveal => ({postMessage:({target,workspace_id,action=''})=>{
                if (consumeLinkClick(target,reveal,action,workspace_id))
                  requests.push([target,workspace_id,reveal?'reveal':action]);
              }});
              Object.defineProperty(window,'webkit',{value:{messageHandlers:{
                openLink:send(false),revealLink:send(true),fileAction:send(false),openDocument:send(false)
              }}});
              const box=document.createElement('section');
              box.className='reply';box.id='example';box.dataset.folder=folder;
              box.style='position:fixed;top:80px;left:8px;z-index:9999;background:white;width:295px';
              document.body.append(box);
              kestirMarkdown(box,'[My plan](plan.html#clips) [CSV](report.csv) [Folder](./docs/) [Code](./code.py) [Site](https://example.org)');
            }""", view["workspace_id"])
            box = page.locator("#example")
            expect(box.locator(".md-preview")).to_have_count(1)
            expect(box.locator(".md-native")).to_have_count(1)
            expect(box.locator(".md-finder")).to_have_count(4)
            box.locator(".md-preview").evaluate("b=>b.click()")
            self.assertEqual(page.evaluate("requests"), [])
            box.locator(".md-preview").click()
            box.locator(".md-native").press("Enter")
            box.locator(".md-finder").first.click()
            box.locator("a").first.click()
            requests = page.evaluate("requests")
            self.assertEqual(requests, [[path, view["workspace_id"], action] for path, action in (
                ("plan.html#clips", "preview"), ("report.csv", "native"),
                ("plan.html#clips", "reveal"), ("plan.html#clips", ""))])
            page.evaluate("""() => addEventListener('click', () => {
                window.swapped=consumeLinkClick('plan.html#clips', false, 'native');
            }, {capture:true,once:true})""")
            box.locator(".md-preview").click()
            self.assertFalse(page.evaluate("swapped"))
            self.assertEqual(page.evaluate("requests.length"), 4)
            item = serve.view(server.chat, {"view": requests[0][0], "workspace_id": requests[0][1], "action": "preview"})
            page.evaluate("item=>kestirView(item,'plan.html#clips')", item)
            panel = page.locator("#extra-panel")
            expect(panel.locator("iframe")).to_have_attribute("sandbox", "")
            expect(panel.frame_locator("iframe").locator("h1")).to_have_text("Clips")
            expect(panel.frame_locator("iframe").locator("h1")).to_be_visible()
            expect(panel.locator("#reveal-document")).to_have_attribute("data-path","plan.html")
            panel.locator("#open-document").click()
            self.assertEqual(page.evaluate("requests.at(-1)"), ["./plan.html#clips", view["workspace_id"], "native"])
            panel.get_by_role("button", name="Back to folder").click()
            panel.locator('[data-entry="report.csv"]').click()
            expect(panel.locator("#open-document")).to_have_attribute("data-path","report.csv")
            expect(panel.locator(".file-heading strong")).to_have_text("report.csv")
