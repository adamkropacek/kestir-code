"""Synthetic, in-memory Word files. No office application or account required."""
from io import BytesIO
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import output_preview
from output_preview import docx_preview
import workspace


WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STRICT = "http://purl.oclc.org/ooxml/wordprocessingml/main"


def package(xml, extra=None, compression=ZIP_DEFLATED):
    target = BytesIO()
    with ZipFile(target, "w", compression=compression) as archive:
        archive.writestr("word/document.xml", xml)
        for key, value in (extra or {}).items():
            archive.writestr(key, value)
    return target.getvalue()


def document(content, extra=None, namespace=WORD):
    return package(f'<w:document xmlns:w="{namespace}"><w:body>{content}</w:body></w:document>', extra)


class DocxPreview(unittest.TestCase):
    def reject(self, data):
        with self.assertRaises(ValueError) as caught:
            docx_preview(data)
        self.assertEqual(str(caught.exception), workspace.UNSUPPORTED)

    def test_czech_and_english_headings_and_named_style(self):
        styles = f'''<w:styles xmlns:w="{WORD}"><w:style w:styleId="s17">
            <w:name w:val="Nadpis 2"/></w:style></w:styles>'''
        paragraphs = "".join(f'<w:p><w:pPr><w:pStyle w:val="{key}"/></w:pPr>'
                             f'<w:r><w:t>{key}</w:t></w:r></w:p>'
                             for key in ("Nadpis1", "Nadpis2", "Heading 1", "Heading2", "s17", "Normal"))
        html = docx_preview(document(paragraphs, {"word/styles.xml": styles}))
        for key, tag in (("Nadpis1", "h1"), ("Nadpis2", "h2"), ("Heading 1", "h1"),
                         ("Heading2", "h2"), ("s17", "h2"), ("Normal", "p")):
            self.assertIn(f"<{tag}>{key}</{tag}>", html)
        self.assertNotIn("<aside>", html)
        self.assertNotIn("Tracked changes", html)

    def test_order_runs_whitespace_line_breaks_and_tables(self):
        html = docx_preview(document("""
        <w:p><w:r><w:t xml:space="preserve">Amount </w:t></w:r>
        <w:r><w:rPr><w:b/><w:i w:val="0"/></w:rPr><w:t>25</w:t></w:r>
        <w:r><w:rPr><w:i/></w:rPr><w:t> USD</w:t></w:r>
        <w:r><w:tab/><w:t>A</w:t><w:br/><w:t>B</w:t></w:r></w:p>
        <w:p/><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Prague</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>Brno</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        <w:p><w:r><w:t>End</w:t></w:r></w:p>""", namespace=STRICT))
        self.assertIn("Amount <strong>25</strong><em> USD</em>\tA<br>B</p><p><br></p>", html)
        self.assertIn("<table><tr><td><p>Prague</p></td><td><p>Brno</p></td></tr></table><p>End</p>", html)

    def test_revisions_have_a_legend_and_keep_both_sides(self):
        html = docx_preview(document("""
        <w:p><w:del w:author="not-shown"><w:r><w:delText>ten</w:delText></w:r></w:del>
        <w:ins><w:r><w:rPr><w:b/></w:rPr><w:t>twenty</w:t></w:r></w:ins>
        <w:r><w:delText>originally</w:delText></w:r></w:p>
        <w:tbl><w:tr><w:trPr><w:del/></w:trPr><w:tc><w:p><w:r><w:t>Deleted row</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"""))
        self.assertEqual(html.count("<aside>"), 1)
        self.assertIn("<del>ten</del><strong><ins>twenty</ins></strong>", html)
        self.assertIn("<del>originally</del>", html)
        self.assertIn("<del>Deleted row</del>", html)
        self.assertNotIn("not-shown", html)

    def test_relationships_fields_drawings_and_escapes(self):
        payload = document("""
        <w:p><w:hyperlink w:anchor="https://invalid.example/data"><w:r><w:t>Link</w:t></w:r></w:hyperlink>
        <w:r><w:instrText>untrusted-field</w:instrText><w:drawing><w:t>hidden-image</w:t></w:drawing>
        <w:t>&lt;script&gt; &amp; &lt;img src=x&gt; &lt;/style&gt;</w:t></w:r>
        <w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden-run</w:t></w:r></w:p>""",
        {"word/_rels/document.xml.rels": b"https://invalid.example/network",
         "word/media/image.png": b"not-an-image", "word/embeddings/object.bin": b"payload"})
        with patch.object(ZipFile, "extractall", side_effect=AssertionError):
            html = docx_preview(payload)
        self.assertIn("Link", html)
        self.assertIn("&lt;script&gt; &amp; &lt;img src=x&gt; &lt;/style&gt;", html)
        for forbidden in ("https:", "<script", "<img", "href=", "untrusted-field", "hidden-image", "hidden-run"):
            self.assertNotIn(forbidden, html)

    def test_invalid_packages_do_not_expose_diagnostics(self):
        for bad in (None, b"", b"not a zip", package("<broken>"), package("<document/>"),
                    document("<w:p/>", namespace="wrong"), document("<w:p/>", {"word/vbaProject.bin": b"macro"}),
                    document("<w:p/>", {"word/styles.xml": b"broken XML"}), document("<w:p/>")[:-4]):
            self.reject(bad)
        malformed = bytearray(package("<private-xml/>", compression=ZIP_STORED))
        malformed[malformed.index(b"private-xml")] = ord("x")
        self.reject(bytes(malformed))

    def test_dtd_and_entities_including_utf16_are_rejected(self):
        xml = f'''<!DOCTYPE w:document [<!ENTITY x "untrusted">]>
          <w:document xmlns:w="{WORD}"><w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body></w:document>'''
        for encoding in ("utf-8", "utf-16"):
            self.reject(package(xml.encode(encoding)))
            self.reject(document("<w:p/>", {"word/styles.xml": xml.encode(encoding)}))

    def test_input_archive_xml_and_output_limits(self):
        self.reject(document("<w:p/>", {f"part-{i}": b"x" for i in range(1024)}))
        self.reject(document("<w:sdt>"*70+"<w:p/>"+"</w:sdt>"*70))
        self.reject(document("<w:p/>"*15001))
        self.reject(document("<w:r/>"*100001))
        self.reject(document("<w:p><w:r><w:t>"+"A"*(2*1024*1024)+"</w:t></w:r></w:p>"))
        with patch.object(ZipFile, "open", side_effect=AssertionError):
            oversized = b"PK\x03\x04"+b"x"*workspace.MAX_BINARY
            self.reject(oversized)
        bomb = package(b"x"*(6*1024*1024+1))
        with patch.object(ZipFile, "open", side_effect=AssertionError):
            self.reject(bomb)
