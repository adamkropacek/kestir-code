"""Synthetic, in-memory checks for the five Create outputs. No desktop apps."""

import importlib.util
import io
import posixpath
import unittest
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

from output_formats import EXTENSIONS, render

TITLE = 'Café & "growth"'
TEXT = "Line 1\t007\r\nLine 2\r\n\r\nAnother block 🐟"


def package(kind, content=TEXT):
    return zipfile.ZipFile(io.BytesIO(render(kind, TITLE, content)))


def slides(content):
    with package("presentation", content) as archive:
        paths = [p for p in archive.namelist() if p.startswith("ppt/slides/slide") and p.endswith(".xml")]
        return ["\n".join(t.text for t in ET.fromstring(archive.read(p)).iterfind(".//{*}t"))
                for p in paths]


class SiteParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.text = []
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "meta":
            props = dict(attrs)
            self.meta[props.get("http-equiv", props.get("name"))] = props.get("content")

    def handle_data(self, data):
        self.text.append(data)


class OutputFormats(unittest.TestCase):
    def test_extensions_and_empty_outputs(self):
        self.assertEqual(EXTENSIONS, {"page": ".md", "document": ".docx", "spreadsheet": ".xlsx",
                                      "presentation": ".pptx", "site": ".html"})
        for kind in EXTENSIONS:
            with self.subTest(kind=kind):
                data = render(kind, TITLE, "")
                self.assertIsInstance(data, bytes)
                self.assertTrue(data)
        with package("spreadsheet", "") as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(sheet.findall(".//{*}row"), [])
        self.assertEqual(slides(""), [TITLE])

    def test_invalid_inputs_do_not_echo_data(self):
        for args in [([], TITLE, ""), ("pdf", TITLE, ""), ("site", 1, ""),
                     ("page", "", ""), ("page", "a\nb", ""), ("document", TITLE, {})]:
            with self.assertRaises(ValueError):
                render(*args)
        for kind in EXTENSIONS:
            for marker in ("\0", "\x1f", "\ud800", "\ufffe"):
                with self.assertRaisesRegex(ValueError, "^Remove unsupported control characters"):
                    render(kind, TITLE, "synthetic" + marker)

    def test_page_keeps_markdown_without_active_links(self):
        body = "## Summary\r\n- **Result**\r\n[link](https://example.org) ![alt](a.png) <script>"
        page = render("page", TITLE, body).decode()
        self.assertTrue(page.startswith(f"# {TITLE}\n\n## Summary\n- **Result**\n"))
        for raw in ("<script", "[link]", "![alt]", "https://"):
            self.assertNotIn(raw, page)

    def test_site_contains_only_text_and_inline_css(self):
        parser = SiteParser()
        title = 'Title</title><script>alert(1)</script>'
        body = '</article><img src="https://example.org/"><iframe> &\nAttachment'
        parser.feed(render("site", title, body).decode())
        parser.close()
        self.assertEqual(set(parser.tags), {"html", "head", "title", "style", "meta", "body", "main", "h1", "article"})
        self.assertEqual(parser.text.count(title), 2)
        self.assertIn(body, parser.text)
        self.assertIn("width=device-width", parser.meta["viewport"])
        self.assertIn("default-src 'none'", parser.meta["Content-Security-Policy"])

    def test_office_packages_have_only_resolvable_internal_links(self):
        for kind in ("document", "presentation", "spreadsheet"):
            with self.subTest(kind=kind), package(kind) as archive:
                self.assertIsNone(archive.testzip())
                names = archive.namelist()
                self.assertEqual(len(names), len(set(names)))
                self.assertIn("_rels/.rels", names)
                types = ET.fromstring(archive.read("[Content_Types].xml"))
                declared = {part.get("PartName") for part in types.findall("{*}Override")}
                for path in names:
                    self.assertTrue(path.endswith((".xml", ".rels")))
                    xml = ET.fromstring(archive.read(path))
                    if path.endswith(".rels"):
                        base = posixpath.dirname(posixpath.dirname(path))
                        for link in xml:
                            self.assertIsNone(link.get("TargetMode"))
                            target = posixpath.normpath(posixpath.join(base, link.get("Target")))
                            self.assertIn(target, names)
                            self.assertIn("/" + target, declared)
                core = ET.fromstring(archive.read("docProps/core.xml"))
                self.assertEqual(core.findtext("{*}title"), TITLE)

    def test_document_escapes_text_and_keeps_paragraphs(self):
        with package("document", "<w:tab/>\t&\n\n  12  ") as archive:
            doc = ET.fromstring(archive.read("word/document.xml"))
            paragraphs = doc.findall(".//{*}p")
            self.assertEqual(["".join(p.itertext()) for p in paragraphs], [TITLE, "<w:tab/>&", "", "  12  "])
            self.assertEqual(len(doc.findall(".//{*}tab")), 1)

    def test_tsv_is_literal_and_keeps_empty_columns_rows_and_quoted_data(self):
        data = '001\t=2+2\t+4\t-6\t@A1\t\t"field\tyear"\r\n\r\n\t"two\nparts"\t  Z  \t_x003D_\r\n'
        with package("spreadsheet", data) as archive:
            root = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(len(root.findall(".//{*}row")), 3)
            self.assertFalse(root.findall(".//{*}f"))
            cells = {c.get("r"): "".join(c.itertext()) for c in root.findall(".//{*}c")}
            self.assertEqual(cells, {"A1": "001", "B1": "=2+2", "C1": "+4", "D1": "-6", "E1": "@A1",
                                     "F1": "", "G1": "field\tyear", "A3": "", "B3": "two\nparts",
                                     "C3": "  Z  ", "D3": "_x003D_"})
            self.assertTrue(all(c.get("t") == "inlineStr" for c in root.findall(".//{*}c")))
            literal = root.find(".//{*}c[@r='D3']")
            self.assertEqual(len(literal.findall(".//{*}r")), 2)

    def test_spreadsheet_limits_are_reported_before_writing(self):
        for data, reason in [('a\t"missing', "quotation"), ("a" * 32768, "32,767"), ("🐟" * 16384, "32,767"),
                             ("\t" * 16384, "16,384"), ('"' + "\n" * 254 + '"', "253")]:
            with self.assertRaisesRegex(ValueError, reason):
                render("spreadsheet", TITLE, data)
        with package("spreadsheet", "\t" * 26 + "last") as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual(sheet.findall(".//{*}c")[-1].get("r"), "AA1")

    def test_presentation_paragraphs_and_continuation_slides_keep_all_text(self):
        self.assertEqual(slides("\n" + TEXT + "\n \t\n"), [TITLE, "Line 1\t007\nLine 2", "Another block 🐟"])
        long = "A long word  " * 120 + "猫" * 520 + "A" * 3000
        pages = slides(long)
        self.assertGreater(len(pages), 3)
        self.assertEqual("".join(pages[1:]), long)
        with self.assertRaisesRegex(ValueError, "1,000 slides"):
            render("presentation", TITLE, "x\n\n" * 1000)

    @unittest.skipUnless(importlib.util.find_spec("docx"), "Optional python-docx reader")
    def test_word_round_trip(self):
        from docx import Document
        doc = Document(io.BytesIO(render("document", TITLE, TEXT)))
        self.assertEqual([p.text for p in doc.paragraphs], [TITLE, "Line 1\t007", "Line 2", "", "Another block 🐟"])
        self.assertEqual(doc.paragraphs[0].style.name, "Title")
        doc.add_paragraph("Change")
        out = io.BytesIO()
        doc.save(out)
        self.assertEqual(Document(out).paragraphs[-1].text, "Change")

    @unittest.skipUnless(importlib.util.find_spec("pptx"), "Optional python-pptx reader")
    def test_powerpoint_round_trip(self):
        from pptx import Presentation
        deck = Presentation(io.BytesIO(render("presentation", TITLE, TEXT)))
        self.assertEqual([s.shapes[0].text for s in deck.slides], [TITLE, "Line 1\t007\nLine 2", "Another block 🐟"])
        deck.slides.add_slide(deck.slide_layouts[0])
        out = io.BytesIO()
        deck.save(out)
        self.assertEqual(len(Presentation(out).slides), 4)

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "Optional openpyxl reader")
    def test_excel_round_trip(self):
        from openpyxl import load_workbook
        data = '   x   \t=1+2\t008\t_x003D_\n\t"first\nsecond"'
        workbook = load_workbook(io.BytesIO(render("spreadsheet", TITLE, data)))
        self.assertEqual(workbook.properties.title, TITLE)
        self.assertEqual(workbook.active["B1"].data_type, "s")
        self.assertEqual([c.value for c in workbook.active[1]], ["   x   ", "=1+2", "008", "_x003D_"])
        self.assertEqual(workbook.active["B2"].value, "first\nsecond")
        workbook.active["C2"] = 42
        out = io.BytesIO()
        workbook.save(out)
        saved = load_workbook(out).active
        self.assertEqual(saved["C2"].value, 42)
        self.assertEqual(saved["B1"].data_type, "s")


if __name__ == "__main__":
    unittest.main()
