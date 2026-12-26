"""Offline WebView2 click bridge test. The browser has no native host or network."""
import json
import os
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


class DocumentUI(unittest.TestCase):
    @unittest.skipIf(os.getenv("CODEX_SANDBOX") == "seatbelt", "local browser unavailable")
    def test_windows_clicks(self):
        src = Path(__file__).parent
        cs = (src / "windows/KestirLocal.cs").read_text(encoding="utf-8")
        bridge = cs.split('private const string DocumentClicks = @"')[1].split('";')[0]
        extras = (src / "extras.js").read_text(encoding="utf-8")
        heading = extras[extras.index("function fileHeading("):extras.index("let opening=null;")]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True, args=["--disable-background-networking"])
            for width in (1280, 390):
                context = browser.new_context(viewport={"width": width, "height": 800}, offline=True, service_workers="block")
                requests = []
                context.route("**/*", lambda route: (requests.append(route.request.url), route.abort()))
                page = context.new_page()
                page.set_default_timeout(3000)
                page.set_content('<section class="reply" id="reply" data-folder="default"></section><div id="refresh"></div>')
                page.evaluate("""() => {
                    window.messages = [];
                    window.chrome.webview = {postMessage: value => messages.push(value)};
                    window.webkit = {messageHandlers:{}};
                    window.kestirWindows = true;
                    """ + bridge + """
                }""")
                page.add_script_tag(path=str(src / "markdown.js"))
                page.evaluate("s=>kestirMarkdown(document.getElementById('reply'),s)",
                              "[Notes](C:\\Projects\\Studio\\Notes 1.pdf) [Data](docs/table.csv) "
                              "[Page](index.html#clips) [Script](run.ps1) [Web](https://example.org) "
                              "C:\\Projects\\Studio\\image.jpg")
                q = page.locator
                self.assertEqual(q("a.md-file").count(), 5)
                self.assertEqual(q("a.md-web").get_attribute("target"), "_blank")
                self.assertEqual(q(".md-native").count(), 3)
                self.assertEqual(q(".md-finder").count(), 5)
                self.assertEqual(q(".md-finder").first.get_attribute("title"), "Show in Explorer")
                q("a.md-file").first.evaluate("a=>a.click()")
                q(".md-native").first.evaluate("a=>a.click()")
                self.assertEqual(page.evaluate("messages"), [])
                q("a.md-file").first.click()
                q(".md-native").nth(1).press("Enter")
                q(".md-finder").nth(2).click()
                q(".md-finder").last.click()
                page.evaluate("""() => {
                    const el=(tag,cls='',text='')=>{let e=document.createElement(tag);e.className=cls;e.textContent=text;return e};
                    const button=label=>el('button','',label);
                    const preview='folder/file.txt',directory='folder',sectionId='',fileActions=el('div');
                    const refresh=document.getElementById('refresh');
                    """ + heading + """
                    fileHeading('default');
                }""")
                q("#open-document").click()
                q("#reveal-document").click()
                actions = [json.loads(m.removeprefix("DOCUMENT_GATE")) for m in page.evaluate("messages")]
                self.assertEqual([(a["action"], a["target"]) for a in actions], [
                    ("preview", "C:/Projects/Studio/Notes 1.pdf"), ("native", "docs/table.csv"),
                    ("reveal", "index.html#clips"), ("reveal", "C:\\Projects\\Studio\\image.jpg"),
                    ("native", "folder/file.txt"), ("reveal", "folder/file.txt")])
                self.assertEqual({a["workspace_id"] for a in actions}, {"default"})
                self.assertEqual(requests, [])
                context.close()
            browser.close()
