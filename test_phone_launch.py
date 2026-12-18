"""Approved phone, real loopback requests, isolated storage and synthetic assistants."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import machines
import phone_targets
import test_browser
import test_remote_ui
from test_remote_sessions import isolated

TARGETS = {"mac": ("macOS", "local"), "pc": ("Windows", "paired"), "server": ("Linux", "paired")}
QA = test_browser.QA / "phone-launch"


def online(name, folders):
    return dict(online=True, providers=["codex", "claude"], folders=folders,
                models=[dict(id=name.lower()+"-model", name=name+" Codex", efforts=["medium", "high"])])


class PhoneLaunch(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    phone = test_remote_ui.RemoteUI.phone

    @contextmanager
    def paired(self):
        QA.mkdir(exist_ok=True, parents=True)
        with isolated(), patch.object(machines, "configured", return_value=TARGETS), \
                self.site(self.playwright.chromium, 1100, 780) as (mac, server):
            service = server.chat
            service.models = online("Mac", [])["models"]
            work = self.root / "Studio"
            work.mkdir()
            service.register_workspace(work)
            service.pc_info = online("Windows", [r"C:\Projects\Studio", r"C:\Projects\Release"])
            service.server_info = online("Linux", ["/srv/Website", "/opt/Reports"])
            self.enterContext(patch.object(service, "pc_status", side_effect=lambda: service.pc_info))
            self.enterContext(patch.object(service, "server_status", side_effect=lambda: service.server_info))
            mac.on("dialog", lambda d: d.accept())
            mac.locator("#header-phone").click()
            mac.get_by_role("button", name="Start Remote Sessions").click()
            expect(mac.locator("#phone-code")).to_be_visible()
            phone = self.phone(mac, server)
            try:
                phone.locator("#code").fill(mac.locator("#phone-code").inner_text())
                phone.locator("#connect").tap()
                mac.get_by_role("button", name="Approve phone").click()
                expect(phone.locator("#phone-destination")).to_contain_text("MacBook")
                yield phone, service
            finally:
                phone.context.close()

    def test_send_directly_uses_the_displayed_mac_default(self):
        with self.paired() as (phone, service):
            p = phone.locator
            mode = phone_targets.DEFAULT_PERMISSION
            expect(p("#phone-destination")).to_contain_text("Workspace")
            expect(p("#phone-destination")).to_contain_text("Bypass" if mode == "bypass" else "Read-only")
            p("#message").fill("Check this folder")
            p("#send").tap()
            expect(p(".reply")).to_have_count(1)
            options = self.calls[0][4]
            self.assertEqual((options["machine"], options["workspace_id"], options["permission"]),
                             ("mac", "default", mode))

    def test_restored_remote_draft_requires_confirmation(self):
        with self.paired() as (phone, service):
            p = phone.locator
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            p("#phone-folders button").filter(has_text="Release").tap()
            p("#phone-apply").tap()
            p("#message").fill("Keep this on the PC")
            phone.reload()
            expect(p("#message")).to_have_value("Keep this on the PC")
            expect(p("#phone-destination")).to_contain_text("Release")
            expect(p("#phone-destination")).to_contain_text("Select again")
            expect(p("#send")).to_be_disabled()
            self.assertFalse(self.calls)
            p("#phone-destination").tap()
            expect(p("#phone-folders [aria-pressed=true]")).to_contain_text("Release")
            p("#phone-apply").tap()
            p("#send").tap()
            expect(p(".reply")).to_have_count(1)
            self.assertEqual(self.calls[0][4]["workspace"], r"C:\Projects\Release")

    def test_select_different_machines_and_continue(self):
        with self.paired() as (phone, service):
            p = phone.locator
            mode = phone_targets.DEFAULT_PERMISSION
            for host, label, name, path in [
                    ("pc", "PC", "Release", r"C:\Projects\Release"),
                    ("server", "Server", "Website", "/srv/Website"),
                    ("mac", "MacBook", "Studio", str((self.root / "Studio").resolve()))]:
                expected = "Bypass" if mode == "bypass" else "Read-only"
                expect(p("#phone-destination")).to_contain_text(expected)
                expect(p("#phone-destination")).to_contain_text("MacBook")
                phone.evaluate("theme=>document.documentElement.dataset.theme=theme", "light" if host=="server" else "dark")
                p("#message").fill("Review the release notes for "+name)
                p("#phone-destination").tap()
                p('#phone-computers [data-machine="'+host+'"]').tap()
                p("#phone-folders button").filter(has_text=name).tap()
                expect(p("#phone-permission")).to_have_value(mode)

                phone.screenshot(path=QA/(host+".png"))
                p("#phone-apply").tap()
                expect(p("#phone-destination")).to_contain_text(name)
                expect(p("#message")).to_have_value("Review the release notes for "+name)
                phone.screenshot(path=QA/(host+"-draft.png"))
                p("#send").tap()
                expect(p(".reply")).to_have_count(1)
                expect(p("#header-machine")).to_contain_text(label+" · "+name)
                expect(p("#phone-destination")).to_be_hidden()
                self.assertEqual(self.calls[-1][2], [])
                cid = self.calls[-1][4]["chat_id"]
                model = self.calls[-1][4]["model"]
                self.assertEqual(model, {"mac":"mac", "pc":"windows", "server":"linux"}[host]+"-model")
                p("#message").fill("Follow up")
                p("#send").tap()
                expect(p(".reply")).to_have_count(2)
                for call in self.calls[-2:]:
                    options = call[4]
                    self.assertEqual((options["machine"], options["workspace"], options["permission"],
                                      options["model"], options["chat_id"]), (host, path, mode, model, cid))
                p("#quick-new").tap()

    def test_offline_retry_cancel_and_stop(self):
        with self.paired() as (phone, service):
            p = phone.locator
            phone.set_viewport_size(dict(width=320, height=568))
            p("#message").fill(test_browser.PROMPT)
            service.pc_info["online"] = False
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            expect(p("#phone-availability")).to_contain_text("offline")
            self.assertFalse(self.calls)
            phone.screenshot(path=QA/"offline.png")
            service.pc_info["online"] = True
            p("#phone-apply").tap()
            expect(p("#phone-folders button")).to_have_count(3)
            self.assertTrue(p("#phone-apply").evaluate("e=>e.getBoundingClientRect().bottom<=innerHeight"))
            phone.screenshot(path=QA/"compact.png")
            self.assertTrue(phone.evaluate("""() => ['phone-launch','phone-computers','phone-destination','composer']
                .every(id=>{let e=document.getElementById(id);return e.scrollWidth<=e.clientWidth+1})"""))
            p("#phone-launch h2 button").tap()
            expect(p("#phone-destination")).to_contain_text("MacBook")
            expect(p("#message")).to_have_value(test_browser.PROMPT)
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            p("#phone-folders button").filter(has_text="Studio").tap()
            p("#phone-provider").select_option("claude")
            if p("#phone-permission").is_enabled():
                p("#phone-permission").select_option("read-only")
            expect(p("#phone-permission")).to_have_value("read-only")
            p("#phone-apply").tap()
            p("#send").tap()
            expect(p("#stop")).to_be_visible()
            self.assertEqual((self.calls[0][0],self.calls[0][4]["machine"]), ("claude","pc"))
            p("#message").fill("Next task")
            p("#send").tap()
            expect(p("#queued")).to_be_visible()
            p("#cancel-next").tap()
            expect(p("#queued")).to_be_hidden()
            p("#stop").tap()
            self.assertTrue(self.cancelled.wait(3))
            self.assertEqual(len(self.calls), 1)
