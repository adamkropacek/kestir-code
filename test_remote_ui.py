"""Simulate two devices with independent WebKit contexts and isolated state."""
import http.client
import unittest
from unittest.mock import patch

from playwright.sync_api import expect
import test_browser
from test_remote_sessions import isolated, ORIGIN

QA = test_browser.QA / "remote-toggle"


class RemoteUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def phone(self, page, server, fragment=""):
        context = page.context.browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, service_workers="block")

        def forward(route):
            req = route.request
            if req.url.startswith("blob:" + ORIGIN + "/"):
                route.continue_()
                return
            if not req.url.startswith(ORIGIN + "/"):
                self.errors.append("Unexpected non-local request")
                route.abort()
                return
            if server.phone is None:
                self.errors.append("Request after disconnect: " + req.url[len(ORIGIN):].split("?")[0])
                route.abort()
                return
            headers = {k: v for k, v in req.headers.items()
                       if k in ("content-type", "x-kestir", "x-kestir-phone", "origin")}
            headers["Host"] = ORIGIN[8:]
            conn = http.client.HTTPConnection("127.0.0.1", server.phone.local.http.server_port, timeout=4)
            try:
                conn.request(req.method, req.url[len(ORIGIN):], req.post_data_buffer, headers)
                result = conn.getresponse()
                if result.status >= 400:
                    self.errors.append((req.url[len(ORIGIN):], result.status))
                route.fulfill(status=result.status, headers=dict(result.getheaders()), body=result.read())
            finally:
                conn.close()

        context.route("**/*", forward)
        phone = context.new_page()
        phone.set_default_timeout(7000)
        phone.on("pageerror", lambda exc: self.errors.append(str(exc)))
        phone.goto(ORIGIN + "/" + fragment)
        return phone

    def test_phone_guide_and_recovery(self):
        import mobile
        QA.mkdir(exist_ok=True, parents=True)
        with isolated(), self.site(self.playwright.chromium, 1140, 770) as (mac, server):
            q = mac.locator
            with patch.object(mobile, "identity", side_effect=[mobile.TailscaleIssue(state)
                              for state in ("missing", "login", "approval", "offline")]):
                if q('#session-actions').is_hidden(): q('#session-options').click()
                q("#header-phone").click()
                expect(q("#phone a")).to_have_attribute("data-open", "https://tailscale.com/download/mac")
                q("#extra-panel").screenshot(path=QA / "install.png")
                retry = mac.get_by_role("button", name="Check again")
                for text in ("Sign in to Tailscale", "Approve this Mac", "Connect this Mac to Tailscale"):
                    retry.click()
                    expect(q("#phone .phone-title")).to_have_text(text)
                    self.assertIsNone(server.phone)
                    if text == "Sign in to Tailscale":
                        with patch.object(mobile, "open_tailscale") as launch:
                            rejected = mac.evaluate("""() => kestir.api('phone',
                              {action:'open-tailscale',target:'other'}).catch(error=>error.status)""")
                            self.assertEqual(rejected, 400)
                            launch.assert_not_called()
                            with mac.expect_response("**/api/phone"):
                                mac.get_by_role("button", name="Open Tailscale").click()
                            launch.assert_called_once_with()
            retry.click()
            start = mac.get_by_role("button", name="Start Remote Sessions")
            expect(start).to_be_visible()
            self.assertIsNone(server.phone)
            mac.evaluate("window.kestir.openPhone()")
            expect(q("#phone")).to_contain_text("public")
            mac.evaluate("document.documentElement.dataset.theme='light'")
            if q('#session-actions').is_hidden(): q('#session-options').click()
            expect(q("#chat-phone span")).to_be_visible()
            self.assertTrue(q(".meta").evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
            mac.screenshot(path=QA / "guide.png")
            mac.evaluate("document.documentElement.dataset.theme='dark'")
            import funnel
            url = "https://login.tailscale.com/f/funnel?node=example"
            with patch.object(funnel, "RemotePhone", side_effect=funnel.FunnelPermission(url)):
                mac.once("dialog", lambda d: d.accept())
                start.click()
                expect(q("#phone a")).to_have_attribute("data-open", url)
                self.assertIsNone(server.phone)
            mac.once("dialog", lambda d: d.accept())
            qr = "data:image/png;base64," + test_browser.base64.b64encode(test_browser.PNG).decode()
            with patch("bridge.url_qr", return_value=qr) as encoder:
                start.click()
                expect(q("#phone-qr")).to_be_visible()
                code = q("#phone-code").inner_text()
                self.assertTrue(encoder.call_args.args[0] == ORIGIN + "/#" + code)
                expect(q("#phone .phone-url")).to_have_text(ORIGIN + "/")
                mac.get_by_role("button", name="New code").click()
                expect(q("#phone-code")).not_to_have_text(code)
                fresh = q("#phone-code").inner_text()
                self.assertTrue(encoder.call_args.args[0] == ORIGIN + "/#" + fresh)
            q("#extra-panel").screenshot(path=QA / "scan.png", mask=[q("#phone-code"), q("#phone-qr")])
            phone = self.phone(mac, server, "#" + fresh)
            try:
                phone.route("**/api/pair-status", lambda route: route.fulfill(status=401, body="{}"))
                expect(phone.locator("#pair-help")).to_contain_text("Tap Connect")
                self.assertTrue(phone.url == ORIGIN + "/")
                self.assertTrue(phone.locator("#code").input_value() == fresh)
                self.assertFalse(phone.evaluate("localStorage.length + sessionStorage.length"))
                self.assertIsNone(server.phone.status().get("verify"))
                phone.locator("#connect").click()
                expect(phone.locator("#retry")).to_be_visible()
                expect(phone.locator("#match")).to_have_count(0)
                expect(phone.locator("#pair")).to_be_hidden()
                self.assertFalse(phone.evaluate("!!localStorage.getItem('kestir.remember.v1')"))
                expect(q("#phone-verify")).to_be_visible()
                q("#extra-panel").screenshot(path=QA / "approve.png", mask=[q("#phone-verify")])
                mac.get_by_role("button", name="Deny and turn off").click()
                expect(start).to_be_visible()
                self.assertIsNone(server.phone)
            finally:
                phone.context.close()

    def test_home_screen_icon_pairs_with_the_code_left_unused_in_the_browser(self):
        # iPhone keeps a Home Screen app's storage apart from the browser tab.
        with isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server):
            mac.on("dialog", lambda d: d.accept())
            mac.evaluate("window.kestir.openPhone()")
            mac.get_by_role("button", name="Start Remote Sessions").click()
            expect(mac.locator("#phone")).to_contain_text("Before you tap Connect")
            code = mac.locator("#phone-code").inner_text()
            tab = self.phone(mac, server, "#" + code)
            app = self.phone(mac, server)
            try:
                self.assertTrue(tab.locator("#code").input_value() == code)
                expect(tab.locator("#pair-help")).to_contain_text("app icon first")
                expect(tab.locator("#install")).to_contain_text("Before you tap Connect")
                self.assertEqual(app.locator("#code").input_value(), "")
                app.locator("#code").fill(code)
                app.locator("#connect").click()
                expect(app.locator("#match")).to_be_visible()
                mac.get_by_role("button", name="Approve phone").click()
                expect(app.locator("#message")).to_be_visible()
                app.evaluate("sessionStorage.clear()")
                app.reload()
                expect(app.locator("#message")).to_be_visible()
            finally:
                tab.context.close()
                app.context.close()

    def test_approve_continue_and_hide(self):
        QA.mkdir(exist_ok=True, parents=True)
        with isolated(), self.site(self.playwright.webkit, 1280, 850) as (mac, server):
            q = mac.locator
            server.chat.models = [dict(id="codex-qa", name="QA Codex", efforts=["medium"])]
            mac.reload()
            expect(q("#workspace")).to_be_enabled()
            ack = server.chat.submit(dict(request_id="first",text="Review the project plan", model="codex-qa",
                                          provider="codex",permission="bypass"))
            cid = ack["chat_id"]
            mac.evaluate("id=>window.kestir.openChat(id)", cid)
            expect(q("#title")).to_have_text("Review the project plan")
            if q('#session-actions').is_hidden(): q('#session-options').click()
            q("#header-phone").click()
            start = mac.get_by_role("button", name="Start Remote Sessions")
            expect(start).to_be_visible()
            mac.screenshot(path=QA / "mac-start.png")
            mac.once("dialog", lambda d: d.dismiss())
            start.click()
            self.assertIsNone(server.phone)
            mac.on("dialog", lambda d: d.accept())
            start.click()
            expect(q("#phone-code")).to_be_visible()
            phone = self.phone(mac, server)
            try:
                p = phone.locator
                phone.screenshot(path=QA / "phone-connect.png")
                expect(p("#remember")).to_be_checked()
                expect(p("#remember").locator("..")).to_contain_text("until disconnected")
                p("#code").fill(q("#phone-code").inner_text())
                p("#connect").click()
                expect(p("#match")).to_be_visible()
                expect(q("#phone-verify")).to_be_visible()
                self.assertTrue(q("#phone-verify").inner_text() == p("#match").inner_text())
                self.assertEqual(p("#message").count(), 0)
                self.assertFalse(phone.evaluate("!!localStorage.getItem('kestir.remember.v1')"))
                phone.screenshot(path=QA / "phone-approval.png", mask=[p("#match")])
                mac.get_by_role("button", name="Approve phone").click()
                expect(q("#phone-paired")).to_be_visible()
                expect(p("#message")).to_be_visible()
                self.assertTrue(phone.evaluate("!!localStorage.getItem('kestir.remember.v1')"))
                phone.evaluate("id=>window.kestir.openChat(id)", cid)
                expect(p("#chat-phone")).to_be_hidden()
                expect(p("#header-phone")).to_be_hidden()
                expect(p("#message")).to_be_visible()
                expect(p("#header-machine")).to_contain_text("Bypass")
                expect(p("#rename-title")).to_be_disabled()
                expect(p("#rename-title svg")).to_be_hidden()
                expect(p("#provider")).to_be_disabled()
                p("#message").fill("Continue with the next step")
                p("#send").click()
                expect(p(".reply")).to_have_count(2)
                expect(p("#sent-preview")).to_be_hidden()
                expect(q(".reply")).to_have_count(2, timeout=7500)
                self.assertEqual(len(self.calls), 2)
                self.assertEqual(self.calls[1][4]["permission"], "bypass")
                self.assertEqual(self.calls[1][4]["chat_id"], cid)
                self.assertEqual(self.calls[1][2][0][0], "Review the project plan")
                self.assertFalse(phone.evaluate("document.documentElement.scrollWidth>innerWidth+1"))
                phone.screenshot(path=QA / "phone-chat.png")
                mac.screenshot(path=QA / "mac-paired.png")
                toggle = q("#chat-phone")
                expect(toggle).to_have_attribute("aria-pressed", "true")
                if q('#session-actions').is_hidden(): q('#session-options').click()
                toggle.click()
                expect(toggle).to_have_attribute("aria-pressed", "false")
                expect(p(".reply")).to_have_count(0)
                expect(p("[data-chat-id='"+cid+"']")).to_have_count(0)
                self.assertIsNone(phone.evaluate("window.kestir.active"))
                if q('#session-actions').is_hidden(): q('#session-options').click()
                toggle.click()
                expect(toggle).to_have_attribute("aria-pressed", "true")
                phone.wait_for_function("id=>window.kestir.chats.some(c=>c.id===id)", arg=cid)
                phone.evaluate("sessionStorage.clear()")
                phone.reload()
                expect(p("#message")).to_be_visible()
                expect(q("#phone-paired")).to_contain_text("until disconnected")
                p("#message").fill("Rotate while typing")
                phone.evaluate("""() => {
                    Object.defineProperty(window,'orientation',{configurable:true,value:90});
                    dispatchEvent(new Event('orientationchange'));
                }""")
                phone.set_viewport_size(dict(width=844,height=390))
                expect(p("#message")).to_be_hidden()
                phone.screenshot(path=QA / "landscape.png")
                phone.set_viewport_size(dict(width=390,height=844))
                phone.evaluate("""() => {
                    Object.defineProperty(window,'orientation',{configurable:true,value:0});
                    dispatchEvent(new Event('orientationchange'));
                }""")
                expect(p("#message")).to_be_visible()
                expect(p("#message")).to_have_value("Rotate while typing")
                self.assertEqual(phone.context.cookies(), [])
            finally:
                phone.context.close()
            mac.get_by_role("button", name="Disable access").click()
            expect(start).to_be_visible()
            self.assertIsNone(server.phone)

    def test_draft_switch_and_restart(self):
        QA.mkdir(exist_ok=True, parents=True)
        for engine in (self.playwright.webkit, self.playwright.chromium):
            with self.subTest(engine=engine.name), self.site(engine, 1160, 760) as (mac, server):
                q = mac.locator
                toggle = q("#chat-phone")
                mac.evaluate("document.documentElement.dataset.theme='dark'")
                expect(toggle).to_have_attribute("aria-pressed", "true")
                if q('#session-actions').is_hidden(): q('#session-options').click()
                expect(q("#session-actions #chat-phone")).to_be_visible()
                q("#session-actions").screenshot(path=QA / (engine.name+"-on.png"))
                if q('#session-actions').is_hidden(): q('#session-options').click()
                toggle.click()
                expect(toggle).to_have_attribute("aria-pressed", "false")
                q("#session-actions").screenshot(path=QA / (engine.name+"-off.png"))
                q("#message").fill("Keep this private")
                mac.evaluate("window.kestir.flushDrafts()")
                mac.reload()
                expect(q("#message")).to_have_value("Keep this private")
                expect(toggle).to_have_attribute("aria-pressed", "false")
                q("#send").click()
                expect(q(".reply")).to_have_count(1)
                cid = mac.evaluate("window.kestir.active")
                self.assertIs(server.chat.detail(cid)["remote_enabled"], False)
                q("#new-chat").click()
                expect(toggle).to_have_attribute("aria-pressed", "true")
                q("#message").fill("Another chat")
                q("#send").click()
                expect(q(".reply")).to_have_count(1)
                other = mac.evaluate("window.kestir.active")
                mac.evaluate("id=>window.kestir.openChat(id)", cid)
                expect(toggle).to_have_attribute("aria-pressed", "false")
                self.assertIsNone(server.phone)
            with self.site(engine, 810, 700) as (mac, server):
                self.assertIs(server.chat.detail(cid)["remote_enabled"], False)
                self.assertIs(server.chat.detail(other)["remote_enabled"], True)
                mac.evaluate("id=>window.kestir.openChat(id)", cid)
                expect(mac.locator("#chat-phone")).to_have_attribute("aria-pressed", "false")
                mac.locator("#dock").screenshot(path=QA / (engine.name+"-compact.png"))

    def test_disconnect_clears_chats_even_after_public_listener_stops(self):
        with isolated(), self.site(self.playwright.webkit, 1180, 800) as (mac, server):
            mac.on("dialog", lambda d: d.accept())
            mac.locator("#show-more").click()
            mac.get_by_role("button", name="Start Remote Sessions").click()
            expect(mac.locator("#phone-code")).to_be_visible()
            phone = self.phone(mac, server)
            try:
                phone.locator("#remember").check()
                phone.locator("#code").fill(mac.locator("#phone-code").inner_text())
                phone.locator("#connect").click()
                mac.get_by_role("button", name="Approve phone").click()
                expect(phone.locator("#message")).to_be_visible()
                phone.locator("#open-sidebar").click()
                phone.locator("#phone-settings").click()
                phone.locator("#disconnect-phone").click()
                expect(phone.get_by_text("Phone disconnected")).to_be_visible()
                self.assertEqual(phone.locator("#message").count(), 0)
                self.assertTrue(phone.evaluate("""() => !localStorage.getItem('kestir.remember.v1')
                    && !sessionStorage.getItem('kestir.phone.v1')"""))
                expect(mac.get_by_role("button", name="Start Remote Sessions")).to_be_visible()
                self.assertIsNone(server.phone)
            finally:
                phone.context.close()

    def test_mobile_send_to_saved_pc_and_server(self):
        from test_session_settings import ONLINE, FOLDER
        import time
        import test_phone_launch
        self.enterContext(patch("machines.configured", return_value=test_phone_launch.TARGETS))
        with isolated(), self.site(self.playwright.chromium, 1180, 800) as (mac, server):
            mac.on("dialog", lambda d: d.accept())
            mac.locator("#show-more").click()
            mac.get_by_role("button", name="Start Remote Sessions").click()
            expect(mac.locator("#phone-code")).to_be_visible()
            phone = self.phone(mac, server)
            try:
                phone.locator("#code").fill(mac.locator("#phone-code").inner_text())
                phone.locator("#connect").click()
                mac.get_by_role("button", name="Approve phone").click()
                expect(phone.locator("#message")).to_be_visible()
                for target, folder in (("pc", FOLDER), ("server", "/home/qa/project")):
                    setattr(server.chat, target+"_info", ONLINE)
                    setattr(server.chat, target+"_checked", time.monotonic())
                    cid = server.chat.submit(dict(request_id="start"+target, text="Intro", provider="codex",
                        model=ONLINE["models"][0]["id"], machine=target, permission="bypass",
                        effort="medium", **{target+"_workspace":folder}))["chat_id"]
                    phone.evaluate("id=>window.kestir.openChat(id)",cid)
                    expect(phone.locator("#header-machine")).to_contain_text("Bypass")
                    expect(phone.locator("#model")).to_be_visible()
                    phone.locator("#model").select_option(ONLINE["models"][1]["id"])
                    phone.locator("#message").fill("Continue on "+target)
                    phone.locator("#send").click()
                    expect(phone.locator(".reply")).to_have_count(2)
                    expect(phone.locator("#sent-preview")).to_be_hidden()
                    self.assertEqual(self.calls[-1][4]["machine"],target)
                    self.assertEqual(self.calls[-1][4]["workspace"],folder)
                    self.assertEqual(self.calls[-1][4]["model"], ONLINE["models"][1]["id"])
            finally:
                phone.context.close()
