"""Desktop pickers on loopback with isolated preferences and a fake provider."""
from contextlib import ExitStack
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import providers
import schedules
import test_browser


class Menus(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def assert_fits(self, page):
        menu = page.locator('.choice-menu:visible')
        expect(menu).to_have_count(1)
        rect = menu.bounding_box()
        self.assertGreaterEqual(rect['x'], 0)
        self.assertGreaterEqual(rect['y'], 0)
        self.assertLessEqual(rect['x'] + rect['width'], page.viewport_size['width'])
        self.assertLessEqual(rect['y'] + rect['height'], page.viewport_size['height'])
        self.assertTrue(menu.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))

    def test_narrow_model_and_machine(self):
        models = [dict(id="gpt-6.3-astra", name="GPT-6.3-Astra",
                       efforts=["low", "medium", "high", "xhigh", "max", "ultra"])]
        with patch.object(providers, "codex_models", return_value=models), \
                self.site(self.playwright.webkit, 320, 640) as (page, _):
            q = page.locator
            expect(q("#model-face")).to_have_text("GPT-6.3-Astra")
            q("#effort").select_option("xhigh")
            for selector in ("#model-face span", "#effort-face span"):
                expect(q(selector)).to_be_visible()
                self.assertTrue(q(selector).evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
            q("#machine").tap()
            self.assert_fits(page)
            q("#machine-menu [aria-label=PC]").tap()
            expect(q("#pc-state")).to_be_visible()
            expect(q("#machine-face")).to_have_text("PC")
            self.guard_view(page)
            q("#workspace").tap()
            self.assert_fits(page)
            q("#workspace-menu [role=menuitem]").tap()
            expect(q("#pc-folder-dialog")).to_be_visible()
            page.evaluate("kestir.escape()")
            expect(q("#pc-folder-dialog")).to_be_hidden()
            self.assertFalse(self.calls)

    def test_sidebar_and_dynamic_form(self):
        with self.site(self.playwright.webkit, 1320, 770) as (page, server), ExitStack() as cleanup:
            schedules.start(server)
            cleanup.callback(schedules.stop, server)
            schedules.route(server, "POST", "/api/schedules", dict(
                action="create", id="demo", name="Preview", prompt="Preview changes", workspace_id="default",
                provider="claude", kind="manual", at=None, minutes=None))
            q = page.locator
            q('#font-size').press('Enter')
            page.keyboard.press('End')
            page.keyboard.press('Enter')
            expect(q('#font-size-face')).to_have_text('Larger')
            q('#footer-settings').click()
            q('#accent').click()
            self.assert_fits(page)
            q('#accent-menu [aria-label=Indigo]').click()
            expect(q('#accent-face')).to_have_text('Indigo')
            expect(q('html')).to_have_attribute('data-accent', 'indigo')
            q('#accent').press('Enter')
            page.keyboard.press('Escape')
            expect(q('#accent')).to_be_focused()
            expect(q('#extra-panel')).to_be_visible()
            q('#show-loops').click()
            sort = q('select[aria-label="Sort Mac loops by"]')
            sort.click()
            self.assert_fits(page)
            q('.choice-menu [aria-label=Name]').click()
            expect(sort).to_have_value('name')
            page.get_by_role('button', name='New loop', exact=True).click()
            schedule = q('select[aria-label=Schedule]')
            schedule.click()
            self.assert_fits(page)
            q('.choice-menu [aria-label=Interval]').click()
            expect(schedule).to_have_value('interval')
            expect(q('input[aria-label="Every (minutes)"]')).to_be_visible()
            schedule.press('Enter')
            page.keyboard.press('Tab')
            expect(q('input[aria-label="Every (minutes)"]')).to_be_focused()
            expect(q('.choice-menu')).to_have_count(0)
            self.assertFalse(self.calls)

    def test_live_options_and_scroll(self):
        with self.site(self.playwright.chromium, 390, 540) as (page, _):
            q = page.locator
            q('#provider').tap()
            expect(q('#provider-menu [aria-checked=true]')).to_have_text('ChatGPT (Codex)')
            q('#provider-menu [aria-label=Claude]').tap()
            expect(q('#provider-face')).to_have_text('Claude')
            expect(q('.picker #model-icon')).to_have_attribute('href', '#claude')
            q('#workspace').tap()
            self.assert_fits(page)
            q('#workspace').evaluate("""s => {
                const options = Array.from({length:25}, (_,i) => new Option('Folder '+i, String(i)));
                options[24].title = '/workspace/' + 'a'.repeat(160);
                options[23].disabled = true;
                s.replaceChildren(...options);
                s.value = '24';
            }""")
            expect(q('#workspace-face')).to_have_text('Folder 24')
            expect(q('#workspace-menu [aria-checked=true] small')).to_contain_text('/workspace/')
            self.assert_fits(page)
            page.keyboard.press('End')
            page.keyboard.press('ArrowUp')
            expect(q('#workspace-menu [aria-label="Folder 22"]')).to_be_focused()
            q('#workspace').evaluate('s => s.disabled = true')
            expect(q('#workspace-menu')).to_be_hidden()
            self.assertFalse(self.calls)

    def test_environment_and_session_controls(self):
        with self.site(self.playwright.chromium, 1360, 840) as (page, server):
            q = page.locator
            folder = self.root / 'Design'
            folder.mkdir()
            registered = server.chat.register_workspace(folder)
            page.reload()
            expect(q('#machine-face')).to_have_text('This computer')
            expect(q('#workspace-face')).to_have_text('Choose project')
            self.assertLess(q('#machine').bounding_box()['y'], q('#message').bounding_box()['y'])
            expect(q('#sidebar')).to_have_css('border-right-width', '0px')
            q('#machine').click()
            search = q('#machine-menu input')
            search.fill('nowhere')
            expect(q('.machine-empty')).to_be_visible()
            search.press('Enter')
            expect(q('#machine')).to_have_value('mac')
            search.fill('computer')
            expect(q('#machine-menu button:visible')).to_have_count(1)
            search.press('ArrowDown')
            expect(q('#machine-menu [aria-checked=true]')).to_be_focused()
            page.keyboard.press('Escape')
            q('#message').fill('Review new session controls')
            q('#send').click()
            expect(q('#thread .reply')).to_have_count(1)
            expect(q('.meta')).to_be_hidden()
            expect(q('main > header')).to_have_css('border-bottom-width', '0px')
            expect(q('#title')).to_have_css('font-size', '13px')
            q('#session-options').press('Enter')
            expect(q('#session-actions')).to_be_visible()
            page.keyboard.press('Escape')
            expect(q('#session-options')).to_be_focused()
            q('#title').click()
            q('#session-project').click()
            q('#workspace-menu [aria-label=Design]').click()
            expect(q('#workspace')).to_have_value(registered['id'])
            expect(q('#workspace-face')).to_be_visible()
            q('#message').fill('Confirm project')
            q('#send').click()
            expect(q('#thread .reply')).to_have_count(2)
            self.assertEqual(self.calls[-1][4]['workspace'], str(folder.resolve()))
            self.guard_view(page)
