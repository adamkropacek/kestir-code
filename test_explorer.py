"""File tree, project scope and panel controls on an isolated local server."""
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect

import test_browser
import events
import live_run
from test_rail import GIT


class Explorer(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def setUp(self):
        test_browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(test_browser, "QA", self.root))
        self.project = (self.root / "Studio").resolve()
        src = self.project / "src"
        for name in ("src/ui", "src/shared", "docs", "assets", "tests"):
            (self.project / name).mkdir(parents=True, exist_ok=True)
        for name in ("README.md", "src/main.js", "src/ui/dialog.js", "src/ui/theme.css",
                     "docs/guide.md", "docs/preview.html", "src/shared/time.js", "package.json"):
            (self.project / name).write_text("Original\n")
        (src / ".env").write_text("withheld")

    def proof(self, page, name):
        if out := os.getenv("KESTIR_EXPLORER_PROOF"):
            page.screenshot(path=Path(out)/(name+".png"), animations="disabled")

    def test_tree_chrome(self):
        self.check_tree(self.playwright.chromium)

    def test_tree_webkit(self):
        self.check_tree(self.playwright.webkit)

    def check_tree(self, engine):
        with self.site(engine, 1420, 860) as (page, server):
            q = page.locator
            item = server.chat.register_workspace(self.project)
            page.reload()
            page.evaluate("document.documentElement.dataset.theme='dark'")
            q("#workspace").select_option(item["id"])
            q("#message").fill("Check the theme in the dialog.")
            listed = []
            def record(r):
                if r.url.endswith("/api/workspace") and r.post_data_json["action"] == "list":
                    listed.append(r.post_data_json["path"])
            page.on("request", record)
            q("#show-files").click()
            src = q("[data-entry=src]")
            expect(src).to_be_visible()
            self.assertEqual(listed, [""])
            src.press("ArrowRight")
            ui = q("[data-entry='src/ui']")
            expect(ui).to_be_visible()
            expect(q("[data-entry='src/.env']")).to_have_count(0)
            ui.click()
            q("[data-entry=docs]").click()
            css = q("[data-entry='src/ui/theme.css']")
            expect(css).to_be_visible()
            expect(q("[data-entry='docs/guide.md']")).to_be_visible()
            self.proof(page, "tree-" + engine.name)
            css.click()
            expect(q("#panel-content pre")).to_have_text("Original")
            expect(css).to_have_attribute("aria-current", "true")
            expect(q(".file-tree")).to_be_visible()
            self.proof(page, "text-" + engine.name)
            q("[aria-label='Back to folder']").click()
            expect(css).to_be_focused()
            css.press("ArrowLeft")
            expect(ui).to_be_focused()
            ui.press("ArrowLeft")
            expect(css).to_be_hidden()
            expect(q("[data-entry='docs/guide.md']")).to_be_visible()
            ui.click()
            self.assertEqual(sorted(listed), ["", "docs", "src", "src/ui"])
            q("#collapse-panel").click()
            expect(q("#extra-panel")).to_be_hidden()
            expect(q("#message")).to_have_value("Check the theme in the dialog.")
            q("#show-files").click()
            expect(css).to_be_visible()
            (self.project / "src/ui/new.js").write_text("Fresh")
            q("#refresh-panel").click()
            expect(q("[data-entry='src/ui/new.js']")).to_be_visible()
            q("[aria-label='Collapse all folders']").click()
            expect(src).to_have_attribute("aria-expanded", "false")
            expect(css).to_have_count(0)
            q("#show-files").click()
            expect(q("#extra-panel")).to_be_hidden()

    def test_code_and_controls_fit_beside_chat(self):
        xml = '<key>Title</key><string>' + 'Long value ' * 60 + '</string>\n<script>alert(1)</script>'
        (self.workspace / 'folder').mkdir()
        (self.workspace / 'folder' / 'source.plist').write_text(xml)
        with self.site(self.playwright.chromium, 1570, 900) as (page, server):
            q = page.locator
            q("#show-files").click()
            q("[data-entry=folder]").click()
            q("[data-entry='folder/source.plist']").click()
            expect(q(".file-heading strong")).to_have_text("folder/source.plist")
            code = q("pre.source-code")
            self.assertEqual(code.text_content(), xml)
            expect(code.locator("script")).to_have_count(0)
            expect(code.locator(".xml-key")).to_have_text("<key>Title</key>")
            self.assertGreater(code.evaluate("e => {e.scrollLeft = e.scrollWidth; return e.scrollLeft}"), 100)
            for width in (1600, 1570, 1430, 1330, 1280, 1160, 1100, 1061, 1060, 991, 951):
                page.set_viewport_size(dict(width=width, height=800))
                self.assertTrue(page.evaluate("""() => {
                    const box=document.querySelector('#composer').getBoundingClientRect();
                    const inside=el=>{
                      const r=el.getBoundingClientRect();
                      return !r.width || (r.x>=box.x && r.right<=box.right && r.bottom<=box.bottom &&
                        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
                    };
                    return [...document.querySelectorAll('#composer .choice-trigger,#attach,#send')].every(inside)
                        && document.documentElement.scrollWidth===innerWidth;
                }"""), width)
                if 526 <= q('#main').bounding_box()['width'] <= 775:
                    expect(q('#permission-face span').first).to_be_visible()
            page.set_viewport_size(dict(width=390, height=700))
            expect(q('#collapse-panel')).to_be_hidden()
            expect(q('#close-panel')).to_be_visible()
            expect(q('.file-heading strong')).to_be_visible()

    def test_read_only_view_belongs_only_to_its_conversation(self):
        with self.site(self.playwright.chromium, 1420, 860) as (page, server):
            q = page.locator
            q("#message").fill("Studio files")
            q("#message").press("Enter")
            expect(q("#thread [data-status=done]")).to_be_visible()
            chat = page.evaluate("kestir.active")
            with patch.object(Path, "home", return_value=self.root):
                item = server.chat.view(self.project/"src/main.js")
            page.evaluate("view=>kestirView(view)", item)
            expect(q(".file-heading strong")).to_have_text("main.js")
            page.evaluate("kestir.openChat(null)")
            expect(q("[data-entry='notes.md']")).to_be_visible()
            expect(q("[data-entry='main.js']")).to_have_count(0)
            page.evaluate("id=>kestir.openChat(id)", chat)
            expect(q("[data-entry='main.js']")).to_be_visible()
            expect(q(".file-heading strong")).to_have_count(0)
            expect(q("#workspace")).to_have_value("default")
            q("[aria-label='Back to chat folder']").click()
            expect(q("[data-entry='notes.md']")).to_be_visible()

    @unittest.skipUnless(GIT, "standalone Git is not installed")
    def test_git_follows_read_only_folder_and_returns_to_file(self):
        env = dict(PATH="/usr/bin:/bin", HOME=str(self.root), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        def git(*args):
            subprocess.run([GIT, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=self.project, env=env, check=True, capture_output=True, timeout=10)
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "https://example.invalid/repository")
        git("add", "src/ui", "src/main.js", "README.md")
        git("commit", "-qm", "Initial")
        (self.project/"src/ui/theme.css").write_text("dialog { color: white; }\n")
        (self.project/"README.md").write_text("Outside file scope")
        with self.site(self.playwright.chromium, 1360, 840) as (page, server):
            q = page.locator
            page.evaluate("document.documentElement.dataset.theme='dark'")
            with patch.object(Path, "home", return_value=self.root):
                item = server.chat.view(self.project/"src/main.js")
            page.evaluate("view=>kestirView(view)", item)
            expect(q(".file-heading strong")).to_have_text("main.js")
            q("#show-git").click()
            expect(q(".git-project")).to_contain_text("Studio")
            expect(q(".git-project")).to_contain_text("Remote configured")
            expect(q("#panel-content")).to_contain_text("ui/theme.css")
            expect(q("#panel-content")).not_to_contain_text("README.md")
            self.proof(page, "git")
            q(".review-changes").click()
            expect(q("[data-change='ui/theme.css']")).to_be_visible()
            expect(q(".x-diff")).to_contain_text("dialog")
            expect(q("#panel-content")).not_to_contain_text("Outside file scope")
            q("[data-change='ui/theme.css'] button").click()
            expect(q("[data-entry='ui/theme.css']")).to_have_attribute("aria-current", "true")
            expect(q("#panel-content pre")).to_contain_text("color: white")
            expect(q("#workspace")).to_have_value("default")
            q("[aria-label='Back to chat folder']").click()
            expect(q("[data-entry='notes.md']")).to_be_visible()

    def test_live_files_are_scoped_clickable_and_do_not_steal_the_preview(self):
        if GIT:
            env = dict(PATH="/usr/bin:/bin", HOME=str(self.root), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            for args in (("init", "-q", "-b", "main"), ("add", "src/main.js", "src/ui/theme.css")):
                subprocess.run([GIT, *args], env=env, cwd=self.project, check=True, capture_output=True, timeout=10)
        with self.site(self.playwright.chromium, 1420, 860) as (page, server):
            q = page.locator
            item = server.chat.register_workspace(self.project)
            page.reload()
            page.evaluate("document.documentElement.dataset.theme='dark'")
            q("#workspace").select_option(item["id"])
            q("#message").fill(test_browser.PROMPT)
            q("#message").press("Enter")
            expect(q("#thread [data-status=running]")).to_be_visible()
            opts = self.calls[0][-1]
            q("#show-files").click()
            root = q(".project-tree > summary")
            expect(root).to_contain_text("Studio")
            root.click()
            expect(q("[data-entry=src]")).to_be_hidden()
            root.click()
            q("[data-entry=src]").click()
            q("[data-entry='src/ui']").click()
            events.progress(opts, dict(type="item.completed", item=live_run._tool(
                dict(type="fileChange", id="edit", status="completed", changes=[
                    dict(kind={"type":"update"}, path="src/ui/theme.css")]))))
            events.progress(opts, {"type":"assistant", "message":{"content":[
                dict(type="tool_use", name="Read", id="read", input=dict(file_path="src/main.js"))]}})
            expect(q(".working-file")).to_have_count(2)
            expect(q(".working-file").first).to_contain_text("Reading")
            expect(q("[data-working-path='src/ui/theme.css'] .file-location")).to_have_text("ui")
            if GIT:
                expect(q("[data-entry='src/main.js'] .git-mark")).to_have_text("A")
                expect(q("[data-entry='README.md'] .git-mark")).to_have_text("U")
                expect(q("[data-entry='src'] .git-mark.nested")).to_be_visible()
            self.proof(page, "working-tree")
            q("[data-working-path='src/ui/theme.css']").click()
            expect(q(".file-heading strong")).to_have_text("src/ui/theme.css")
            expect(q("[data-entry='src/ui/theme.css']")).to_have_attribute("aria-current", "true")
            events.progress(opts, {"type":"user", "message":{"content":[dict(type="tool_result", tool_use_id="read")]}})
            expect(q("[data-working-path='src/main.js'] .file-state")).to_have_text("Read")
            expect(q(".file-heading strong")).to_have_text("src/ui/theme.css")
            expect(q("#panel-content pre")).to_have_text("Original")
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_be_visible()
            q("#show-files").click()
            q("#show-files").click()
            expect(q(".working-file")).to_have_count(2)
            page.evaluate("kestir.openChat(null)")
            expect(q(".working-file")).to_have_count(0)
            expect(q("[data-entry='notes.md']")).to_be_visible()
            page.evaluate("id=>kestir.openChat(id)", opts["chat_id"])
            expect(q(".working-file")).to_have_count(2)
            expect(q(".file-heading strong")).to_have_count(0)

    def test_folder_suggestions_need_a_real_click(self):
        self.provider = lambda *a, **k: "[Demo](/Users/demo/Projects/Studio/docs/preview.html)"
        (self.workspace/"notes.md").rename(self.workspace/"AGENTS.md")
        with self.site(self.playwright.chromium, 1360, 840) as (page, server):
            q = page.locator
            page.evaluate("""() => {
              window.sent=[];
              Object.defineProperty(window,'webkit',{value:{messageHandlers:{
                openLink:{postMessage:body=>sent.push(body)},chooseFolder:{postMessage:()=>{}}
              }}});
              document.documentElement.dataset.theme='dark';
            }""")
            q("#message").fill("Studio")
            q("#message").press("Enter")
            expect(q("#thread [data-status=done] a[data-open]")).to_be_visible()
            q("#show-files").click()
            project = q("a.project-link[data-open='/Users/demo/Projects/Studio']")
            expect(project).to_be_visible()
            expect(q("[data-entry='AGENTS.md']")).to_be_hidden()
            self.assertEqual(page.evaluate("sent"), [])
            self.proof(page, "choose")
            project.click()
            self.assertEqual(page.evaluate("sent"), [{"target": "/Users/demo/Projects/Studio", "workspace_id": "default"}])
            q(".default-files summary").click()
            expect(q("[data-entry='AGENTS.md']")).to_be_visible()


if __name__ == "__main__":
    unittest.main()
