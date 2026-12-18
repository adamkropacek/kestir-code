"""Local HTML previews. The native bridge is simulated and never opens a browser."""
import base64
import os
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import test_browser
from test_reply_links import serve


@unittest.skipIf(os.name == "nt", "macOS bridge")
class DynamicPreview(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider

    def test_webkit(self):
        self.check(self.playwright.webkit)

    def check(self, engine):
        with self.site(engine, 1280, 800, previews=True) as (page, server):
            self.enterContext(patch.dict(os.environ, HOME=str(self.root.resolve())))
            folder = self.root.resolve() / "other project"
            folder.mkdir()
            view = server.chat.view(folder)
            page.evaluate("""() => {
                window.opened = [];
                Object.defineProperty(window, 'webkit', {value:{messageHandlers:{
                  openLink:{postMessage:body=>opened.push(body)}
                }}});
            }""")
            panel = page.locator("#extra-panel")
            source = panel.locator("pre.x-code")
            link = panel.get_by_role("link", name="Open in browser")

            def preview(name, html):
                file = folder / name
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_text(html, encoding="utf-8")
                page.evaluate("item=>kestirView(item)", {**view, "path": name})

            # The title, CSS, data and script bodies are not visible page content.
            shell = ('<title>Dashboard</title><style>body{color:red}</style>'
                     '<body><p>Načítám&nbsp;podklady…</p><noscript>Enable scripts</noscript>'
                     '<script type="application/json">{"data":123}</script>'
                     '<script>window.injected=true</script>')
            name = "demo/Úvod #1.HTM"
            preview(name, shell)
            expect(link).to_be_visible()
            expect(link).to_have_attribute("href", "#")
            expect(link).to_have_attribute("data-open", name)
            expect(panel.locator("iframe")).to_have_count(0)
            expect(source).to_be_hidden()
            panel.get_by_role("button", name="View source").click()
            expect(source).to_be_visible()
            self.assertEqual(source.text_content(), shell)
            expect(source.locator("*")).to_have_count(0)
            self.assertFalse(page.evaluate("Boolean(window.injected)"))
            panel.get_by_role("button", name="Hide source").click()
            expect(source).to_be_hidden()
            self.assertEqual(page.evaluate("opened"), [])
            for path, html in [
                (name, shell),
                ("http-docs/index.html", '<div id="app"></div><script src="app.js"></script>'),
                ("app.html", '<p>Loading...</p><script type="module">start()</script>'),
                ("report.html", '<p>Loading your report…</p><script src="render.js"></script>'),
                ("data.html", '<p>Načítám data</p><script src="render.js"></script>'),
            ]:
                with self.subTest(path=path):
                    if path != name:
                        preview(path, html)
                    link.click()
                    request = page.evaluate("opened.pop()")
                    self.assertEqual(request["workspace_id"], view["workspace_id"])
                    self.assertFalse(request["target"].lower().startswith(("http", "~")))
                    checked = serve.view(server.chat, {"view": request["target"], "workspace_id": request["workspace_id"]})
                    self.assertEqual((checked["page"], checked["inode"]), ("1", str((folder / path).stat().st_ino)))

            # Preserve short static pages, factual text about loading, and data-only scripts.
            for name, html, label in [
                ("short.html", "<h1>A</h1><script>x()</script>", "A"),
                ("topic.html", "<h1>Loading docks</h1><script>x()</script>", "Loading docks"),
                ("data.html", '<script type="application/json">[1]</script><p>Loading…</p>', "Loading…"),
                ("static.html", "<p>Načítám podklady…</p>", "Načítám podklady…"),
            ]:
                with self.subTest(path=name):
                    preview(name, html)
                    expect(panel.locator("iframe.x-frame")).to_have_attribute("sandbox", "")
                    frame = panel.frame_locator("iframe.x-frame")
                    expect(frame.locator("body")).to_have_text(label)
                    expect(frame.locator("script")).to_have_count(0)
                    expect(link).to_have_count(0)
            image = base64.b64encode(test_browser.PNG).decode("ascii")
            preview("image.html", f'<img src="data:image/png;base64,{image}"><script>x()</script>')
            expect(panel.frame_locator("iframe.x-frame").locator("img")).to_be_visible()
            for name in ("~/app.html", "https:site.html"):
                with self.subTest(path=name):
                    preview(name, shell)
                    expect(source).to_be_visible()
                    expect(link).to_have_count(0)
            page.evaluate("delete window.webkit.messageHandlers.openLink")
            preview("no-host.html", shell)
            expect(source).to_be_visible()
            self.assertEqual(source.text_content(), shell)
            expect(link).to_have_count(0)
            self.assertEqual(page.evaluate("kestir.workspace"), "default")
