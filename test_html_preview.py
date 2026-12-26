"""Offline regression for static previews of script-rendered documents and deep links."""
import os
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


class Preview(unittest.TestCase):
    @unittest.skipIf(os.getenv("CODEX_SANDBOX") == "seatbelt", "local browser unavailable")
    def test_static_document_and_fragments(self):
        src = Path(__file__).with_name("extras.js").read_text(encoding="utf-8")
        fn = src[src.index("function htmlPreview("):src.index("function showHtmlSource(")]
        script = '<script>parent.postMessage("unexpected","*")</script>'
        cases = [
            ("<header>Menu</header><main><p hidden>Old</p></main>" + script, "", None),
            ('<p>Subject</p><div id="app">Loading data…</div>' + script, "", None),
            ('<p>Subject</p><main hidden>Old</main>' + script, "", None),
            ('<section hidden>Old</section><p>Subject</p><article>Text</article>', "", "Subject Text"),
            ('<custom-box hidden>Old</custom-box><h1>Loading docks</h1>' + script, "", "Loading docks"),
            ('<script type="application/json">{}</script><main>Loading…</main>', "", "Loading…"),
            ('<article>Other</article><article id="keep" style="display:none">Keep</article>' + script, "keep", "Keep"),
            ('<div hidden><article id="keep" hidden>Keep<span hidden>Old</span></article></div>' + script, "keep", "Keep"),
            ('<div hidden><section id="keep">Keep</section></div>', "keep", "Keep"),
            ('<article>Other</article>' + script, "missing", None),
            ('<img src="https://invalid.invalid/x" onerror="parent.postMessage(0)"><p>Text</p>' + script, "", "Text"),
            ("<main>Subject and text</main>" + script, "", "Subject and text"),
        ]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True, args=["--disable-background-networking"])
            for width in (1280, 390):
                context = browser.new_context(viewport={"width": width, "height": 750}, offline=True, service_workers="block")
                requests = []
                context.route("**/*", lambda route: (requests.append(route.request.url), route.abort()))
                page = context.new_page()
                page.evaluate("""() => {
                    const el = tag => document.createElement(tag);
                    let sectionId;
                    window.signals = [];
                    window.onmessage = event => signals.push(event.data);
                    """ + fn + """
                    window.render = ([content, id, assets]) => {
                        sectionId = id;
                        document.body.replaceChildren();
                        const html = htmlPreview(content,assets);
                        if (html === null) return false;
                        const frame = el('iframe');
                        frame.setAttribute('sandbox', '');
                        frame.src = URL.createObjectURL(new Blob([html], {type:'text/html'}));
                        document.body.append(frame);
                        return true;
                    };
                }""")
                for content, fragment, expected in cases:
                    with self.subTest(width=width, content=content, fragment=fragment):
                        shown = page.evaluate("args => render(args)", [content, fragment])
                        self.assertEqual(shown, expected is not None)
                        if shown:
                            frame = page.frame_locator("iframe")
                            self.assertEqual(" ".join(frame.locator("body").inner_text(timeout=3000).split()), expected)
                            self.assertEqual(frame.locator("script,[onerror]").count(), 0)
                example = '<link rel="stylesheet" href="theme.css"><a class="brand">Home</a><dialog>Menu</dialog>'
                css = 'a.brand{color:rgb(11, 12, 13)}/*</style><img onerror=alert(1)>*/'
                self.assertTrue(page.evaluate("args => render(args)", [example, "", {"sheets": {
                    "theme.css": {"css": css, "urls": {}}}}]))
                frame = page.frame_locator("iframe")
                self.assertEqual(frame.locator(".brand").evaluate("a=>getComputedStyle(a).color"), "rgb(11, 12, 13)")
                self.assertEqual(frame.locator("body").inner_text().strip(), "Home")
                self.assertEqual(frame.locator("img,link,script").count(), 0)
                self.assertEqual(requests, [])
                self.assertEqual(page.evaluate("signals"), [])
                context.close()
            browser.close()
