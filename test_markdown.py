"""Headless tests for markdown.js. Synthetic text only; no server, network or real clipboard."""

import random
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

SOURCE = Path(__file__).with_name("markdown.js").read_text()
URL = "http://127.0.0.1:8123/"  # Never contacted: every request is answered below.
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
# The app rules that could clash with a reply, plus the script inlined, so no request is needed.
PAGE = """<!DOCTYPE html><meta charset="utf-8"><style>
:root {--bg:#fff; --side:#f3f3f3; --ink:#151515; --dim:#666; --line:#e6e6e6}
h1 {display:none} .turn {width:400px; overflow-wrap:anywhere} .reply {white-space:pre-wrap}
</style><article class="turn"><div id="before">before</div><div id="r" class="reply">old</div></article>
<script>""" + SOURCE + "</script>"

# Compact structure: tag(children) with quoted text; spans count as plain text.
SHAPE = """el => {
  const walk = n => n.nodeType === 3 ? JSON.stringify(n.data) : n.tagName === 'SPAN' ? JSON.stringify(n.textContent)
    : n.tagName.toLowerCase() + '(' + [...n.childNodes].map(walk).join(' ') + ')';
  return [...el.childNodes].map(walk).join(' ');
}"""


class MarkdownTest:
    engine = None

    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = getattr(cls.playwright, cls.engine).launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.requests, self.problems = [], []

        def answer(route):
            self.requests.append(route.request.url)
            route.fulfill(status=200, content_type="text/html", headers={"Content-Security-Policy": CSP}, body=PAGE)

        self.page.route("**/*", answer)
        self.page.on("pageerror", lambda error: self.problems.append(str(error)))
        self.page.on("console", lambda message: self.problems.append(message.text))
        self.page.goto(URL)

    def tearDown(self):
        self.assertEqual(self.requests, [URL])
        self.assertEqual(self.problems, [])

    def render(self, text):
        self.page.evaluate("text => kestirMarkdown(document.getElementById('r'), text)", text)
        return self.page.eval_on_selector("#r", SHAPE)

    def check(self, cases):
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(self.render(text), expected)

    def test_inline(self):
        self.check([
            ("", ""),
            ("a\nb\n\nc", 'p("a\\nb") p("c")'),
            ("x **b `c**d` e** y", 'p("x " strong("b " code("c**d") " e") " y")'),
            ("***both***", 'p(strong("*both*"))'),
            ("**open `a` b", 'p("**open " code("a") " b")'),
            ("2 ** 3 and ** x **", 'p("2 ** 3 and ** x **")'),
            ("`` a`b `` and `open", 'p(code("a`b") " and `open")'),
            (r"\*\*no\*\* C:\new\dir __init__", r'p("**no** C:\\new\\dir __init__")'),
        ])

    def test_blocks(self):
        self.check([
            ("# A\n## B ##\n###### C\n#tag\n####### x", 'h2("A") h3("B") h6("C") p("#tag\\n####### x")'),
            ("> a\n> > b\n>\n> - c\n\nd", 'blockquote(p("a") blockquote(p("b")) ul(li(p("c")))) p("d")'),
            ("a\r\n- b\r\n- c", 'p("a") ul(li(p("b")) li(p("c")))'),
        ])

    def links(self, text, native=True):
        self.page.evaluate("on => Object.defineProperty(window, 'webkit', {configurable:true, value:on ? "
                           "{messageHandlers:{openLink:{postMessage() {}}}} : undefined})", native)
        self.render(text)
        return self.page.eval_on_selector_all("#r a", "all => all.map(a => [a.textContent, a.dataset.open, a.getAttribute('href')])")

    def test_links(self):
        mail = "https://mail.example.com/mail/u/0/#all/0123456789abcdef"
        self.assertEqual(self.links(f"- [December 5]({mail}) - sent"), [["December 5", mail, mail]])
        self.assertEqual(self.page.locator("#r").inner_text().strip(), "December 5 - sent")
        wiki = "https://en.example.org/wiki/Prague_(district)"
        self.assertEqual(self.links(f"**[Prague]({wiki})** and see ({wiki})."), [["Prague", wiki, wiki], [wiki, wiki, wiki]])
        self.assertEqual(self.links("[preview](/Users/example/a%20b/x.png) [line](/Users/example/core.py:42)"),
                         [["preview", "/Users/example/a b/x.png", "#"], ["line", "/Users/example/core.py:42", "#"]])
        # Agents name files in many ways: in code, bare, with a tilde, or relative to the chat's folder.
        self.assertEqual([x[1] for x in self.links("`/Users/example/a b/x.md` (~/projects/x.py:3), see /Users/example/c.md. [qa](./qa/a.png)")],
                         ["/Users/example/a b/x.md", "~/projects/x.py:3", "/Users/example/c.md", "./qa/a.png"])
        self.assertEqual(self.links("[preview](/Users/example/x.png) `/Users/example/x`", native=False), [])
        self.assertEqual(self.page.locator("#r").inner_text().strip(), "preview /Users/example/x")
        for text in ("[x](javascript:alert(1))", "[x](data:text/html,1)", "[x](file:///etc/passwd)", "[x](/etc/passwd)",
                     "[x](https://user:pass@example.com)", "[x] (https", "[](https://", "a[0](b)"):
            with self.subTest(text=text):
                self.assertEqual(self.links(text), [])
                self.assertEqual(self.page.locator("#r").inner_text().strip(), text)

    def test_picture_source_and_anchors(self):
        image = '![Interface](<./obrázky/nový (2).png> "Preview")'
        self.assertEqual(self.links(image), [["Interface", "./obrázky/nový (2).png", "#"]])
        self.assertEqual(self.page.locator('.md-picture').evaluate('el => el.markdownSource'), image)
        self.assertEqual(self.links('![External](https://example.com/image.jpg)', False),
                         [['External', 'https://example.com/image.jpg', 'https://example.com/image.jpg']])
        self.assertEqual(self.page.locator('img').count(), 0)
        self.render('[Jump](#první-část)\n\n## První část')
        self.page.evaluate("document.querySelector('h3').scrollIntoView = () => window.jumped = true")
        self.page.locator('.md-jump').click()
        self.assertTrue(self.page.evaluate('window.jumped'))

    def test_long_code_expands_and_preserves_input(self):
        source = '\n'.join(f'const n{i} = "text & <x>"; // comment' for i in range(24))
        self.render('~~~js\n' + source + '\n~~~')
        self.assertEqual(self.code(), [['js', source]])
        self.assertEqual(self.page.locator('.md-keyword').count(), 24)
        more = self.page.locator('.md-more')
        expect(more).to_have_attribute('aria-expanded', 'false')
        more.click()
        expect(more).to_have_attribute('aria-expanded', 'true')
        self.assertEqual(self.code(), [['js', source]])

    def test_link_label_cannot_pose_as_another_site(self):
        self.links("[www.bank.example](https://phishing.example/login) [example.com](https://www.example.com/a)")
        self.assertEqual(self.page.locator("#r").inner_text().strip(), "www.bank.example (phishing.example) example.com")

    def test_czech_dates_are_not_lists(self):
        self.check([
            ("- 8. prosince - změna", 'ul(li(p("8. prosince - změna")))'),
            ("14. prosince 2026", 'p("14. prosince 2026")'),
            ("- 8. 12. odesláno", 'ul(li(p("8. 12. odesláno")))'),
            ("8. příprava\n9. stavba", 'ol(li(p("příprava")) li(p("stavba")))'),
            ("1. prosincový plán", 'ol(li(p("prosincový plán")))'),
        ])

    def test_lists(self):
        self.check([
            ("- a\n  - b\n    1. c\n- d", 'ul(li(p("a") ul(li(p("b") ol(li(p("c")))))) li(p("d")))'),
            ("1. a\n  - b\n\n2. c\n\nend", 'ol(li(p("a") ul(li(p("b")))) li(p("c"))) p("end")'),
            ("1. a\n\n   more\n- b", 'ol(li(p("a") p("more"))) ul(li(p("b")))'),
            ("-\n- **x**: y", 'ul(li() li(p(strong("x") ": y")))'),
            ("Born in\n1990. Then", 'p("Born in\\n1990. Then")'),
        ])
        self.render("3. a\n4. b")
        self.assertEqual(self.page.eval_on_selector("#r ol", "el => el.start"), 3)

    def code(self):
        return self.page.eval_on_selector_all(
            "#r .md-code", "all => all.map(b => [b.querySelector('.md-lang').textContent, b.querySelector('code').textContent])")

    def test_code_fences(self):
        for text, expected in [
            ("```python title=x\ndef f():\n\treturn '**x**'\n\n# no\n```\nend", [["python", "def f():\n\treturn '**x**'\n\n# no"]]),
            ("~~~~\n```\n~~~\n~~~~", [["code", "```\n~~~"]]),
            ("1. run\n  ```sh\n  if x\n    y\n  ```\n2. next", [["sh", "if x\n  y"]]),
            ("- run\n  ```sh\nleft\n```\nafter", [["sh", "left"]]),
            ("```js\nstill streaming", [["js", "still streaming"]]),
        ]:
            with self.subTest(text=text):
                self.render(text)
                self.assertEqual(self.code(), expected)
        self.render("1. run\n   ```sh\n   x\n   ```\n2. next")
        self.assertEqual(self.page.locator("#r > ol > li").count(), 2)

    def test_tables(self):
        self.check([
            ("| a | b |\n|---|--:|\n| `x\\|y` | **2** |\n| 1 | 2 | 3 |\n| only |\n\nend",
             'div(table(thead(tr(th("a") th("b"))) tbody(tr(td(code("x|y")) td(strong("2")))'
             ' tr(td("1") td("2 | 3")) tr(td("only"))))) p("end")'),
            ("a | b\n---", 'p("a | b\\n---")'),
        ])
        self.render("a|b\n-|-:\n1|2")
        self.assertEqual(self.page.eval_on_selector("#r td:last-child", "el => getComputedStyle(el).textAlign"), "right")

    def test_untrusted_text_stays_text(self):
        hostile = ('<img src=x onerror=alert(1)><script>alert(1)</script> [go](javascript:alert(1)) '
                   '![p](https://example.com/p.png) https://example.com')
        forms = [hostile, "# " + hostile, "- " + hostile, "> " + hostile, "**" + hostile + "**", "`" + hostile + "`",
                 "|" + hostile + "|\n|-|\n|" + hostile + "|", "```\n" + hostile + "\n```", '```"><b>x\n```']
        self.render("\n\n".join(forms))
        self.assertEqual(self.page.locator("#r").inner_text().count("<img src=x onerror=alert(1)>"), 9)
        allowed = set("A BLOCKQUOTE BUTTON CODE DIV H2 LI P PRE SPAN STRONG TABLE TBODY TD TH THEAD TR UL".split())
        tags, attributes = self.page.eval_on_selector(
            "#r", "el => {const all=[...el.querySelectorAll('*')];"
                  "return [all.map(n => n.tagName), all.flatMap(n => n.getAttributeNames())]}")
        self.assertLessEqual(set(tags), allowed)
        self.assertLessEqual(set(attributes), {"class", "type", "aria-live", "href", "title", "data-open", "target", "rel"})
        # Only web addresses open, never the script. The image stays text and loads nothing by itself.
        self.assertEqual({"https://example.com/", "https://example.com/p.png"}, set(self.page.eval_on_selector_all("#r a", "all => all.map(a => a.href)")))
        for banned in ("innerHTML", "outerHTML", "insertAdjacent", "document.write", "fetch(", "eval(", "</script"):
            self.assertNotIn(banned, SOURCE)

    def test_only_children_are_replaced(self):
        self.render("# one")
        self.assertEqual(self.render("two"), 'p("two")')
        self.assertEqual(self.page.evaluate("[before.textContent, r.className, r.id]"), ["before", "reply", "r"])
        self.page.evaluate("kestirMarkdown(r, null)")
        self.assertEqual(self.page.evaluate("r.childNodes.length"), 0)

    def test_copy(self):
        # Stubs keep the test away from the real clipboard.
        self.page.evaluate("""() => {
          window.copied = [];
          Object.defineProperty(navigator, 'clipboard', {configurable:true, value:{writeText:async t => {copied.push(t)}}});
        }""")
        self.render("```sh\nls  -la\n\n<b>\n```")
        button = self.page.locator("#r .md-copy")
        button.click()
        expect(button).to_have_text("Copied")
        expect(button).to_have_text("Copy")
        self.page.evaluate("""() => {
          Object.defineProperty(navigator, 'clipboard', {configurable:true, value:undefined});
          window.works = true;
          document.execCommand = () => {copied.push(document.activeElement.value); return works};
        }""")
        button.click()
        expect(button).to_have_text("Copied")
        self.page.evaluate("works = false")
        button.click()
        expect(button).to_have_text("Copy failed")
        self.assertEqual(self.page.evaluate("copied"), ["ls  -la\n\n<b>"] * 3)
        self.assertEqual(self.page.locator("#r textarea").count(), 0)

    def test_layout_fits_the_app(self):
        self.render("# Title\n\n" + "|" + "longword|" * 9 + "\n" + "|" + "-|" * 9 + "\n\n```\n" + "x" * 300 + "\n```")
        heading, reply, table, pre = self.page.evaluate("""() => [
          document.querySelector('#r h2').offsetHeight, [r.scrollWidth, r.clientWidth],
          ...['.md-table','pre'].map(s => {const n=document.querySelector('#r '+s); return [n.scrollWidth, n.clientWidth]})]""")
        self.assertGreater(heading, 0)
        self.assertEqual(reply[0], reply[1])
        self.assertGreater(table[0], table[1])  # Scrolls instead of splitting words.
        self.assertGreater(pre[0], pre[1])

    def test_large_and_hostile_input_is_fast(self):
        size = 200_000
        units = ["`", "``a`", "**", "**a ", "*a", "\\*", "> ", "- ", "1. ", "|", "|-", "#", "~~~\n", "- a\n", "a|b\n-|-\n",
                 "\n", "- \n\n", " ", "\t", "a | b\n", "**a** `b` "]
        samples = [(unit * size)[:size] for unit in units]
        samples.append("".join("`" * n + "a" for n in range(1, 600))[:size])
        samples.append("\n".join(" " * n + "- x" for n in range(600))[:size])
        for text in samples:
            with self.subTest(text=text[:12]):
                elapsed = self.page.evaluate(
                    "text => {const t=performance.now(); kestirMarkdown(document.createElement('div'), text); return performance.now()-t}", text)
                self.assertLess(elapsed, 1500)
        self.assertEqual(self.render("**a**" + "x" * size), '"**a**' + "x" * size + '"')

    def test_random_input_keeps_every_word(self):
        rng = random.Random(7)
        pieces = ["**", "*", "`", "```", "\n", "\n\n", "  ", "    ", "\t", "- ", "1. ", "> ", "# ", "|", "|-|-|\n", "~~~", "\\", " "]
        texts = []
        for _ in range(1500):
            texts.append("".join(rng.choice(pieces) if rng.random() < .7 else f"w{n}w" for n in range(rng.randint(1, 40))))
        lost = self.page.evaluate("""texts => texts.filter(text => {
          const el = document.createElement('div');
          kestirMarkdown(el, text);
          return (text.match(/w\\d+w/g) || []).some(word => !el.textContent.includes(word));
        })""", texts)
        # Only words on a fence's info line may go: the label shows its first word.
        self.assertEqual([text for text in lost if "```" not in text and "~~~" not in text], [])


class ChromiumTest(MarkdownTest, unittest.TestCase):
    engine = "chromium"


class WebKitTest(MarkdownTest, unittest.TestCase):
    engine = "webkit"


if __name__ == "__main__":
    unittest.main()
