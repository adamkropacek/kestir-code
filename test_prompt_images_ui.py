"""Saved chat images, zoom, retry and real paired-phone routing without external services."""
from pathlib import Path
import os
import unittest

from playwright.sync_api import expect
import test_browser
import test_phone_launch
import test_remote_ui


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "No browser in a restricted session")
class SentPictures(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view
    paired = test_phone_launch.PhoneLaunch.paired
    phone = test_remote_ui.RemoteUI.phone

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append(image)
        return "The smaller window shows the same controls."

    def send(self, page, count, prompt="Compare the controls."):
        q = page.locator
        images = [q("#composer").screenshot(), q("#send").screenshot()][:count]
        if example := os.environ.get("KESTIR_SAMPLE_PNG"):
            images[0] = Path(example).read_bytes()
        q("#file").set_input_files([dict(name=f"test{i}.png", mimeType="image/png", buffer=raw)
                                    for i, raw in enumerate(images)])
        expect(q("#attachment .shot")).to_have_count(count)
        expect(q("#keep-images, #keep-shots")).to_have_count(0)
        q("#message").fill(prompt)
        q("#send").click()
        expect(q("#thread .reply").last).to_be_visible(timeout=10000)
        self.assertEqual(self.calls[-1], tuple(images) if count > 1 else images[0])
        self.loaded(page, count)
        return images

    def loaded(self, page, count):
        q = page.locator
        expect(q("#thread .user .sent-image img")).to_have_count(count)
        for image in q("#thread .user .sent-image img").all():
            image.scroll_into_view_if_needed()
            image.evaluate("el=>el.decode()")
            self.assertGreater(image.evaluate("el=>el.naturalWidth"), 0)
        expect(q("#thread .user")).not_to_contain_text("PNG attached")
        self.guard_view(page)

    def zoom(self, page, count):
        q = page.locator
        q("#thread .sent-image img").first.click()
        expect(q("#image-viewer")).to_be_visible()
        expect(q("#image-viewer .viewer-name")).to_have_text("Image 1")
        if count > 1:
            q("#image-viewer [aria-label='Next image']").click()
            expect(q("#image-viewer .viewer-name")).to_have_text("Image 2")
        q("#image-viewer [aria-label='Zoom in']").click()
        page.keyboard.press("Escape")
        expect(q("#image-viewer")).to_be_hidden()

    def reopen(self, page, phone=False):
        page.reload()
        if phone:
            page.locator("#open-sidebar").click()
        page.locator(".chat").filter(has_text="Compare the controls").first.click()
        expect(page.locator("#thread .reply")).to_be_visible()

    def shot(self, page, name):
        if folder := os.environ.get("KESTIR_CHECK_SHOTS"):
            page.locator("#thread .turn").first.screenshot(path=Path(folder)/(name+".png"))

    def test_many_and_retry(self):
        with self.site(self.playwright.chromium, 1280, 815) as (page, server):
            self.send(page, 2)
            self.zoom(page, 2)
            page.route("**/api/prompt-image/*/0", lambda r:r.fulfill(status=404, json={"error":"Unavailable"}), times=1)
            self.reopen(page)
            page.get_by_role("button", name="Retry image 1").click()
            self.loaded(page, 2)
            self.shot(page, "multiple")
            self.zoom(page, 2)
            self.assertEqual(len(self.calls), 1)

    def test_local_image_without_memory(self):
        with self.site(self.playwright.chromium, 1190, 815) as (page, server):
            self.send(page, 1, prompt="Compare the controls. Without memory")
            self.reopen(page)
            self.loaded(page, 1)
            self.assertEqual(len(self.calls), 1)

    def test_single(self):
        with self.site(self.playwright.chromium, 1280, 815) as (page, server):
            self.send(page, 1)
            self.reopen(page)
            self.loaded(page, 1)
            self.shot(page, "single")
            self.zoom(page, 1)
            self.assertEqual(len(self.calls), 1)

    def test_paired_phone(self):
        with self.paired() as (page, service):
            self.send(page, 1)
            self.zoom(page, 1)
            self.reopen(page, phone=True)
            self.loaded(page, 1)
            self.shot(page, "paired")
            self.zoom(page, 1)
            self.assertEqual(len(self.calls), 1)
