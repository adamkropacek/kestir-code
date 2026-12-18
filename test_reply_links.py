"""Files and folders named in a reply open read-only in the app. No provider, no real Finder."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "macos"))

import core
import extensions
import providers
import serve


class Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "work"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        project = self.home / "project"
        (project / "docs").mkdir(parents=True)
        (self.home / "work").mkdir()
        (project / "core.py").write_text("print('hello')\n", encoding="utf-8")
        (project / "docs/café plan.md").write_text("# Plan\n[code](../core.py)\n", encoding="utf-8")
        (project / ".env").write_text("X=1")
        (self.home / "work/report.md").write_text("ok")
        self.project = project


@unittest.skipIf(os.name == "nt", "macOS bridge")
class Bridge(Base):
    def setUp(self):
        super().setUp()
        self.chat = core.Chat(self.home / "db", lambda *a, **k: "ok")
        self.addCleanup(self.chat.close)

    def ask(self, **command):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            serve.handle_selection(self.chat, json.dumps(command) + "\n")
        action, _, data = out.getvalue().partition(" ")
        return action, json.loads(data)

    def view(self, target, workspace_id="default"):
        action, item = self.ask(view=str(target), workspace_id=workspace_id)
        self.assertEqual(action, "view")
        return item

    def test_finder_link_selects_exact_file_or_opens_folder_without_launching(self):
        def reveal(path, folder="default"):
            return self.ask(view=str(path), workspace_id=folder, action="reveal")

        docs = self.project / "docs"
        video = docs / "Night shift.mp4"
        video.write_bytes(b"mp4")
        page = docs / "index.html"
        page.write_text("<p>Test</p>")
        key = self.view(docs)["workspace_id"]
        for file in (video, page, self.project / "core.py"):
            expected = ("view", {"root": str(file.parent), "path": file.name, "reveal": "1"})
            self.assertEqual(reveal(file), expected)
        self.assertEqual(reveal("./Night shift.mp4", key), reveal(video))
        self.assertEqual(reveal(str(video) + ":10:4"), reveal(video))
        self.assertEqual(reveal(docs), ("view", {"root": str(docs), "path": ".", "reveal": "1"}))
        alias = docs / "alias"
        alias.symlink_to(video)
        for target in (docs / "missing.mp4", self.project / ".env", alias, "/etc/hosts", "https://example.com"):
            self.assertEqual(reveal(target), ("view", None))
        self.assertIsNone(self.ask(view=str(video), workspace_id=key, action="launch")[1])

    def test_file_folder_line_number_home_and_relative(self):
        item = self.view(self.project / "core.py")
        self.assertEqual((item["name"], item["root"], item["path"]), ("project", str(self.project), "core.py"))
        self.assertEqual(self.view(f"{self.project}/core.py:42")["path"], "core.py")
        self.assertEqual(self.view("~/project/docs")["path"], "")
        self.assertEqual(self.view("~/project/docs/café plan.md")["path"], "café plan.md")
        self.assertEqual(self.view("./report.md")["root"], str(self.home / "work"))

    def test_hidden_missing_and_outside_paths_are_refused(self):
        outside = self.enterContext(tempfile.TemporaryDirectory())
        (self.project / "link").symlink_to(outside)
        for target in (self.project / ".env", self.project / "nope.md", "/etc/passwd", outside, self.project / "link",
                       self.home, "a\nb", "x" * 5000):
            with self.subTest(target=str(target)[:40]):
                self.assertIsNone(self.view(target))

    def test_view_is_read_only_scope_and_never_a_run_folder(self):
        item = self.view(self.project)
        self.assertNotIn(item["workspace_id"], [w["id"] for w in self.chat.workspaces()["workspaces"]])
        with self.assertRaises(core.Problem):
            self.chat.submit(dict(request_id="r", text="x", provider="codex", workspace_id=item["workspace_id"]))
        server = type("S", (), {"chat": self.chat})()
        listing = extensions.route(server, "POST", "/api/workspace",
                                   {"workspace_id": item["workspace_id"], "action": "list", "path": ""})
        self.assertEqual({e["name"] for e in listing["entries"]}, {"docs", "core.py"})
        with self.assertRaises(core.Problem):
            extensions.route(server, "POST", "/api/workspace",
                             {"workspace_id": item["workspace_id"], "action": "preview", "path": "../work/report.md"})
        for i in range(80):
            (self.home / f"d{i}").mkdir()
            self.view(self.home / f"d{i}")
        self.assertEqual(len(self.chat.views), 64)

    def test_read_only_root_replaced_by_a_link_requires_another_click(self):
        item = self.view(self.project)
        self.project.rename(self.home / 'original')
        self.project.symlink_to(self.home / 'work', target_is_directory=True)
        for action in ('list', 'git', 'preview'):
            with self.assertRaises(core.Problem):
                extensions.route(type('S', (), {'chat': self.chat})(), 'POST', '/api/workspace',
                                 {'workspace_id': item['workspace_id'], 'action': action, 'path': ''})

    def test_default_app_takes_documents_and_finder_takes_anything_visible(self):
        item = self.view(self.project)
        key = item["workspace_id"]
        self.assertEqual(self.ask(workspace_id=key, path="docs/café plan.md")[1]["path"], "docs/café plan.md")
        self.assertIsNone(self.ask(workspace_id=key, path="core.py")[1])  # A script is never launched.
        for path in ("core.py", "docs", "."):
            self.assertEqual(self.ask(workspace_id=key, path=path, action="reveal"),
                             ("document", {"root": str(self.project), "path": path, "reveal": "1"}))
        for path in (".env", "../work", "nope"):
            self.assertIsNone(self.ask(workspace_id=key, path=path, action="reveal")[1])

    def test_clicked_local_page_carries_the_identity_of_its_checked_file(self):
        docs = self.project / "docs"
        for name in ("café.html", "Archive.HTM"):
            with self.subTest(name=name):
                page = docs / name
                page.write_text("<link rel=stylesheet href=a.css><img src=a.png><script src=a.js></script>",
                                encoding="utf-8")
                info = page.stat()
                for target in (page, f"{page}:3", f"~/project/docs/{name}"):
                    item = self.view(target)
                    self.assertEqual((item["root"], item["path"], item["page"]), (str(docs), name, "1"))
                    self.assertEqual((item["dev"], item["inode"]), (str(info.st_dev), str(info.st_ino)))
        for name in ("alias.html", "notes.txt"):
            alias = self.project / name
            alias.symlink_to(docs / "café.html")
            self.assertNotIn("page", self.view(alias))
        folder = self.view(docs)["workspace_id"]
        self.assertEqual(self.view("./café.html", folder)["page"], "1")
        # Scripts, folders and other files keep the read-only preview. Hidden pages are not shown at all.
        script = self.project / "run.html"
        script.write_text("<p>x</p>")
        script.chmod(0o755)
        (self.project / "web.html").mkdir()
        for target in (script, self.project / "web.html", self.project / "core.py", docs / "café plan.md", docs):
            with self.subTest(target=target.name):
                item = self.view(target)
                self.assertIsNotNone(item)
                self.assertFalse({"page", "dev", "inode"} & set(item))
        (self.project / ".hidden.html").write_text("<p>x</p>")
        self.assertIsNone(self.view(self.project / ".hidden.html"))
        # Files keeps its own actions. A page is not opened in a browser from there.
        key = self.view(docs / "café.html")["workspace_id"]
        self.assertNotIn("page", self.ask(workspace_id=key, path="café.html")[1])
        self.assertIsNone(self.ask(workspace_id=key, path="Archive.HTM")[1])


class Native(unittest.TestCase):
    """The Mac side opens a page in a browser only from the answer to a clicked link."""
    def test_browser_opens_only_a_checked_page_after_a_clicked_link(self):
        import re
        source = (Path(__file__).resolve().parent / "macos/KestirLocal.swift").read_text(encoding="utf-8")
        start = source.index('if line.hasPrefix("view "), let target = viewing {')
        branch = source[start:source.index("\n        }\n", start)]
        self.assertIn('item["page"] == "1"', branch)
        self.assertIn('openChecked(item.filter { ["root", "path", "dev", "inode"].contains($0.key) }, types: ["html", "htm"]',
                      branch)
        self.assertIn("showView(item, target)", branch)
        # One caller after the checked answer, the definition and its own fallback chain. No page message handler.
        self.assertEqual(re.findall(r"[\w?.]*openPage\(", source), ["self.openPage(", "openPage(", "self?.openPage("])
        self.assertNotIn('name: "openPage"', source)
        self.assertIn('withBundleIdentifier: "com.google.Chrome"', source)
        self.assertIn('(info[.systemFileNumber] as? NSNumber)?.stringValue == result["inode"]', source)
        self.assertIn('let shown = item?.filter { !["page", "dev", "inode"].contains($0.key) }', source)


class Panel(Base):
    """The page with a stand-in for the native side, which answers like macOS would."""
    def setUp(self):
        from playwright.sync_api import sync_playwright
        self.browser = self.enterContext(sync_playwright()).webkit.launch()  # Before HOME moves away from its cache.
        self.addCleanup(self.browser.close)
        super().setUp()

    def test_finder_in_reply_requires_a_matching_click_and_leaves_preview_alone(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        root = Path(__file__).resolve().parent
        swift = (root / "macos/KestirLocal.swift").read_text()
        capture = swift.split('let linkClicks = WKUserScript(source: """', 1)[1].split('"""', 1)[0]
        page.set_content('<section class="reply" data-folder="here"></section>')
        page.add_script_tag(content=capture)
        page.add_script_tag(content=(root / "markdown.js").read_text())
        page.evaluate("""() => {
            window.sent = [];
            const post = reveal => ({postMessage: ({target, workspace_id}) => {
                if (consumeLinkClick(target, reveal)) sent.push([target, workspace_id, reveal]);
            }});
            Object.defineProperty(window, 'webkit', {value:{messageHandlers:{
                openLink:post(false), revealLink:post(true)
            }}});
            kestirMarkdown(document.querySelector('.reply'),
                '[Film](<./Night shift.mp4>) [Show in Finder](./out/) [Site](https://example.org/) `~/report.md`');
        }""")
        self.assertEqual(page.locator('.md-finder').count(), 2)
        self.assertEqual(page.locator('a.md-video').count(), 1)
        self.assertEqual(page.locator('a[data-reveal] svg').count(), 1)
        icon = page.get_by_role("button", name="Show in Finder: Film")
        icon.evaluate("el => el.click()")
        self.assertEqual(page.evaluate("sent"), [])
        icon.locator('svg').click()
        self.assertFalse(page.evaluate("consumeLinkClick('./Night shift.mp4', true)"))
        page.get_by_role("link", name="Play video: Film").click()
        page.get_by_role("link", name="Show in Finder").press("Enter")
        page.locator('.md-finder').last.click()
        self.assertEqual(page.evaluate("sent"), [
            ["./Night shift.mp4", "here", True], ["./Night shift.mp4", "here", False],
            ["./out/", "here", True], ["~/report.md", "here", True]])
        page.evaluate("""() => addEventListener('click', () => {
            window.swapped = consumeLinkClick('./Night shift.mp4', false)
        }, {capture:true, once:true})""")
        icon.click()
        self.assertFalse(page.evaluate("swapped"))
        self.assertEqual(page.evaluate("sent.length"), 4)

    def test_click_opens_files_with_finder_and_default_app(self):
        from playwright.sync_api import expect
        plan = self.project / "docs/café plan.md"
        reply = (f"Done: [plan](<{plan}>), folder `{self.project}` and code {self.project}/core.py:1.\n\n"
                 "Web: https://example.com/a")
        server = core.make_server(state_dir=self.home / "db", port=0, provider=lambda *a, **k: reply,
                                  extension_route=extensions.route)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(.02,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        chat = server.chat
        cid = chat.submit(dict(provider="codex", text="Prepare the files", request_id="r"))["chat_id"]
        with chat.lock:
            self.assertTrue(chat.lock.wait_for(lambda: chat.receipt("r")["status"] == "done", 3))
        page = self.browser.new_page(viewport={"width": 1240, "height": 820})
        sent = []

        def native(name, body):
            sent.append((name, body))
            if name == "openLink" and not body["target"].startswith("http"):
                with contextlib.suppress(Exception):  # As in serve.handle_selection.
                    return serve.view(chat, {"view": body["target"], "workspace_id": body["workspace_id"]})
            return None
        page.expose_function("nativeCall", native)
        page.add_init_script("""
            const makeURL = URL.createObjectURL;
            URL.createObjectURL = blob => {window.previewBlob = blob; return makeURL.call(URL, blob)};
            const post = name => ({postMessage: async body => {
              const item = await nativeCall(name, body);
              if (name==='openLink' && !body.target.startsWith('http')) kestirView(item, body.target);
              if (name==='openDocument') kestirDocumentOpened(true);
            }});
            Object.defineProperty(window, 'webkit', {value:{messageHandlers:{openLink:post('openLink'),openDocument:post('openDocument')}}});
        """)
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        page.evaluate("id => kestir.openChat(id)", cid)
        link = page.locator(".reply a")
        expect(link).to_have_count(4)
        link.nth(0).click()
        panel = page.locator("#extra-panel")
        expect(panel.locator(".x-markdown h2")).to_have_text("Plan")  # Markdown is rendered, not shown raw.
        expect(panel.locator(".file-heading strong")).to_have_text(plan.name)
        panel.get_by_role("button", name="Open in default app").click()
        panel.get_by_role("button", name="Show in Finder").click()
        view = sent[1][1]["workspace_id"]
        self.assertTrue(view.startswith("view_"))
        self.assertEqual(sent[1:], [("openDocument", {"workspace_id": view, "path": plan.name}),
                                    ("openDocument", {"workspace_id": view, "path": plan.name, "action": "reveal"})])
        panel.locator(".x-markdown a").click()  # A relative link belongs to the folder of the open file.
        expect(panel.locator(".file-heading strong")).to_have_text("core.py")
        del sent[1:]
        link.nth(1).click()  # A folder opens as a listing. It can be shown in Finder, not "opened".
        expect(panel.locator("[data-entry]")).to_have_count(2)
        expect(panel.get_by_role("button", name="Open in default app")).to_have_count(0)
        panel.locator("[data-entry=docs]").click()
        expect(panel.locator("[data-entry=docs]")).to_have_attribute("aria-expanded", "true")
        expect(panel.locator("[data-entry='docs/café plan.md']")).to_be_visible()
        expect(panel.locator("[data-entry='core.py']")).to_be_visible()
        panel.locator("[data-entry=docs]").click()
        expect(panel.locator("[data-entry='docs/café plan.md']")).to_be_hidden()
        expect(panel.locator(".view-root strong")).to_have_text("project")
        panel.get_by_role("button", name="Back to chat folder").click()
        expect(panel.locator("[data-entry='report.md']")).to_be_visible()
        page_file = self.project / "page.html"
        page_file.write_text('<html data-theme="dark" onload="x()"><title>Tab title</title><script>x()</script>'
                             '<body class="a&quot;b"><p>Content</p>', encoding="utf-8")
        item = serve.view(chat, {"view": str(page_file), "workspace_id": "default"})
        page.evaluate("item => kestirView(item, '')", item)
        expect(panel.locator("iframe.x-frame")).to_be_visible()
        html = page.evaluate("() => previewBlob.text()")
        self.assertIn('<html data-theme="dark">', html)  # The page keeps its own theme, but no title text or script.
        self.assertIn('<body class="a&quot;b">', html)
        self.assertNotIn("Tab title", html)
        self.assertNotIn("x()", html)
        link.nth(2).click()  # Code with a line number shows its text, but is never launched.
        expect(panel.locator("pre.x-code")).to_contain_text("hello")
        expect(panel.get_by_role("button", name="Open in default app")).to_have_count(0)
        before = len(sent)
        link.nth(3).click()
        page.wait_for_function("() => true")
        self.assertEqual(sent[before:], [("openLink", {"target": "https://example.com/a", "workspace_id": "default"})])
        # A file that cannot be previewed keeps navigation and file actions.
        large = self.project / "large.txt"
        large.write_bytes(b"x" * (1024 * 1024 + 1))
        item = serve.view(chat, {"view": str(large), "workspace_id": "default"})
        page.evaluate("item => kestirView(item, '')", item)
        expect(panel.locator(".file-fallback")).to_be_visible()
        expect(panel.locator("[data-entry='large.txt']")).to_have_attribute("aria-current", "true")
        expect(panel.locator(".file-actions button")).to_have_count(3)
        for action in ("Open in default app", "Show in Finder", "Back to chat folder"):
            control = panel.get_by_role("button", name=action)
            expect(control).to_have_attribute("title", action)
            expect(control).to_have_text("")
            expect(control.locator("svg")).to_be_visible()
        panel.locator("[data-entry='core.py']").click()
        expect(panel.locator("pre.x-code")).to_have_text("print('hello')")
        expect(panel.locator(".file-fallback")).to_have_count(0)
        # A document received from outside Outputs can contain tracked revisions.
        from zipfile import ZipFile
        document = self.project / "Contract.DOCX"
        with ZipFile(document, "w") as archive:
            archive.writestr("word/document.xml", """<w:document
                xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                <w:body><w:p><w:pPr><w:pStyle w:val="Nadpis1"/></w:pPr>
                <w:r><w:t>Draft contract</w:t></w:r></w:p><w:p>
                <w:del><w:r><w:delText>Original</w:delText></w:r></w:del>
                <w:ins><w:r><w:t>Revised</w:t></w:r></w:ins></w:p></w:body></w:document>""")
        item = serve.view(chat, {"view": str(document), "workspace_id": "default"})
        page.evaluate("item => kestirView(item, '')", item)
        frame = page.frame_locator("iframe.x-frame")
        expect(frame.locator("h1")).to_have_text("Draft contract")
        expect(frame.locator("p del")).to_have_text("Original")
        expect(frame.locator("p ins")).to_have_text("Revised")
        expect(panel.locator("iframe.x-frame")).to_have_attribute("sandbox", "")
        self.assertEqual(page.evaluate("kestir.workspace"), "default")
        panel.get_by_role("button", name="Back to folder").click()
        expect(panel.locator("[data-entry='Contract.DOCX']")).to_be_visible()
        # Request playback on a video link once, never on refresh. Keep controls if play is denied.
        page.evaluate("""() => {
            window.playAttempts = [];
            Object.defineProperty(HTMLMediaElement.prototype, 'src', {
                set(url) { this.dataset.preview = url }
            });
            HTMLMediaElement.prototype.play = function() {
                playAttempts.push(this.getAttribute("aria-label"));
                return Promise.reject(new DOMException("User gesture required", "NotAllowedError"));
            };
        }""")
        movie = self.project / "Night shift.mp4"
        movie.write_bytes(b"test")
        item = serve.view(chat, {"view": str(movie), "workspace_id": "default"})
        def preview(route):
            request = route.request.post_data_json
            if request.get("action") == "preview" and request.get("path") == movie.name:
                route.fulfill(json={"kind":"video", "path":movie.name, "size":4, "url":"/api/media/test"})
            else:
                route.continue_()
        page.route("**/api/workspace", preview)
        page.evaluate("item => kestirView(item, item.path)", item)
        page.wait_for_function("() => playAttempts.length > 0", timeout=4000)
        expect(panel.locator("video[controls]")).to_have_attribute("data-preview", "/api/media/test")
        panel.get_by_role("button", name="Refresh panel").click()
        expect(panel.locator("video[controls]")).to_have_attribute("data-preview", "/api/media/test#t=0.1")
        self.assertEqual(page.evaluate("playAttempts"), [movie.name])
        page.unroute("**/api/workspace")
        plan.unlink()
        link.nth(0).click()
        expect(panel.get_by_text("cannot be shown here")).to_be_visible()
        panel.get_by_role("button", name="Open the chat folder").click()
        expect(panel.get_by_role("button", name="Back to chat folder")).to_have_count(0)
        expect(panel.locator("[data-entry='report.md']")).to_be_visible()
        self.assertEqual(page.evaluate("kestir.workspace"), "default")


if __name__ == "__main__":
    unittest.main()
