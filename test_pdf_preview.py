"""Page rendering, switching and retry in the Mac Files panel. No external PDF dependencies."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import extensions
import test_browser


def sample_pdf():
    # A rectangle covering most of a page catches quiet failures that
    # produce a perfectly valid but blank or excessively padded bitmap.
    drawing = b"0 0 0 rg 10 10 180 280 re f\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
        *(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Rotate %d "
          b"/Resources <<>> /Contents 5 0 R >>" % angle for angle in [0, 90]),
        b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"endstream",
    ]
    doc = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(doc))
        doc += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    offset = len(doc)
    doc += b"xref\n0 6\n0000000000 65535 f \n"
    doc += b"".join(b"%010d 00000 n \n" % n for n in offsets)
    return doc + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % offset


@unittest.skipUnless(sys.platform == "darwin", "Mac PDF renderer")
class PDFPreview(unittest.TestCase):
    site = test_browser.BrowserTest.site
    provider = test_browser.BrowserTest.provider
    setUp = test_browser.BrowserTest.setUp

    @classmethod
    def setUpClass(cls):
        test_browser.BrowserTest.setUpClass.__func__(cls)
        if not Path(extensions.__file__).with_name("pdf-page").exists():
            tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
            subprocess.run(["/usr/bin/swiftc", Path(__file__).parent / "macos/PDFPage.swift",
                            "-o", tmp / "pdf-page"], check=True, timeout=90)
            cls.enterClassContext(patch.object(extensions, "__file__", str(tmp / "extensions.py")))

    def test_bad_input_and_recovery(self):
        path = self.workspace / "sample.pdf"
        path.write_bytes(b"%PDF-1.7\ntruncated")
        with self.assertRaises(ValueError):
            extensions._pdf_page(self.workspace, path.name, 1)
        path.write_bytes(sample_pdf())
        (self.workspace / "shortcut.pdf").symlink_to(path)
        for name, n in [(path.name, bad) for bad in [0, -1, True, 3, 0.5, "1"]] + [
                ("../sample.pdf", 1), ("shortcut.pdf", 1), ("notes.md", 1)]:
            with self.subTest(path=name, page=n), self.assertRaises(ValueError):
                extensions._pdf_page(self.workspace, name, n)
        self.assertEqual(extensions._pdf_page(self.workspace, path.name, 1)["pages"], 2)

    def test_panel_pages_zoom_and_retry(self):
        doc = self.workspace / "sample.PDF"
        doc.write_bytes(sample_pdf())
        with self.site(self.playwright.chromium, 1440, 920, previews=True) as (page, _):
            q = page.locator
            q("#show-files").click()
            small = q("#extra-panel").bounding_box()["width"]
            q('[data-entry="sample.PDF"]').click()
            img = q(".pdf-page")
            expect(img).to_have_attribute("alt", "Page 1 of 2")
            self.assertGreater(q("#extra-panel").bounding_box()["width"], small)
            expect(q("#panel-content iframe")).to_have_count(0)
            self.assertTrue(img.evaluate("""img=>{
              const ctx=document.createElement('canvas').getContext('2d');
              ctx.drawImage(img,0,0,100,100);
              return img.naturalHeight>img.naturalWidth && ctx.getImageData(14,14,1,1).data[0]<10;
            }"""))
            q('[aria-label="Next page"]').click()
            expect(img).to_have_attribute("alt", "Page 2 of 2")
            self.assertTrue(img.evaluate("img=>img.naturalWidth>img.naturalHeight"))
            expect(q('[aria-label="Next page"]')).to_be_disabled()
            img.click()
            expect(q("#image-viewer")).to_be_visible()
            page.keyboard.press("Escape")
            expect(q("#image-viewer")).to_have_count(0)
            expect(img).to_be_visible()
            doc.write_bytes(b"%PDF-1.7\ninvalid")
            q('[aria-label="Previous page"]').click()
            expect(q("#panel-content .x-err")).to_contain_text("PDF")
            doc.write_bytes(sample_pdf())
            q('#panel-content [aria-label="Try again"]').click()
            expect(img).to_have_attribute("alt", "Page 1 of 2")
            q('[aria-label="Back to folder"]').click()
            expect(img).to_have_count(0)
            self.assertAlmostEqual(q("#extra-panel").bounding_box()["width"], small, delta=1)
