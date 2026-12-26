"""Ollama desktop picker. Every network request is intercepted by the account UI fixture."""
import os
import unittest

from playwright.sync_api import expect

import test_accounts_ui as accounts


def model(target, identifier, name="qwen3:8b", size=5_200_000_000):
    host = "Windows PC" if target == "pc" else "This computer"
    return dict(id="ollama-" + identifier, model=name, name=f"{name} (Ollama · {host})",
                size=size, ollama=target, efforts=[])


LOCAL = model("mac", "local")
WINDOWS = model("pc", "remote")
SMALL = model("mac", "small", "gemma3:1b", 815_000_000)


@unittest.skipIf(os.environ.get("CODEX_SANDBOX") == "seatbelt", "No browser in the macOS sandbox")
class OllamaUI(unittest.TestCase):
    setUpClass = classmethod(accounts.AccountUI.setUpClass.__func__)
    tearDown = accounts.AccountUI.tearDown
    window = staticmethod(accounts.AccountUI.window)
    serve = accounts.AccountUI.serve
    open = accounts.AccountUI.open
    snapshot = accounts.AccountUI.snapshot
    button = accounts.AccountUI.button
    via_accounts = accounts.AccountUI.via_accounts

    def setUp(self):
        accounts.AccountUI.setUp(self)
        self.targets = ["mac", "pc"]
        self.installed = {"mac": [LOCAL, SMALL], "pc": [WINDOWS]}
        self.states = {"mac": "ready", "pc": "ready"}
        self.scans = []
        self.chat = None

    def fixture(self, path, body):
        result = accounts.AccountUI.fixture(self, path, body)
        if path == "models":
            result["ollama_targets"] = self.targets
        if path == "chats" and self.chat:
            return dict(chats=[self.chat])
        if path == "chats/chat/page/40" and self.chat:
            if body:
                self.chat.update(body)
                self.chat["updated_at"] += 1
            return self.chat
        if path != "ollama":
            return result
        target, action = body["target"], body["action"]
        self.scans.append(body)
        if action == "start" and self.states[target] == "stopped":
            self.states[target] = "ready"
        state = self.states[target]
        if state == "error":
            return {"error": "Internal connection error"}
        listed = self.installed[target] if state == "ready" else []
        # Match the live API. Offline targets have no enabled models until refresh.
        self.models = [m for m in self.models if m.get("ollama") != target] + listed
        return dict(state=state, target=target, models=listed, custom=self.models)

    def picker(self):
        self.q("#provider").click()
        self.q('#provider-menu [aria-label="Ollama…"]').click()
        expect(self.q("#ollama-refresh")).to_be_enabled()

    def pc(self):
        self.q('[data-ollama-target="pc"]').click()
        expect(self.q("#ollama-refresh")).to_be_enabled()

    def choose(self, entry):
        self.q('[data-ollama-model="' + entry["id"] + '"]').click()
        expect(self.manager).to_be_hidden()
        expect(self.q("#model")).to_have_value(entry["id"])
        expect(self.q("#provider")).to_have_value("custom")
        expect(self.q("#provider-face")).to_have_text("Ollama")

    def test_windows_start_and_delivery_keep_the_draft(self):
        self.states["pc"] = "stopped"
        self.open()
        self.assertEqual(self.scans, [])
        self.q("#message").fill("Summarize the meeting notes")
        self.page.evaluate("theme('dark')")
        self.q("#provider").click()
        expect(self.q('#provider-menu [aria-label="Ollama…"]')).to_be_visible()
        self.snapshot("ollama-provider")
        self.q('#provider-menu [aria-label="Ollama…"]').click()
        expect(self.q("#ollama-models")).to_contain_text("qwen3:8b")
        expect(self.q("#ollama-models")).to_contain_text("5.2 GB")
        expect(self.q("#ollama-models")).to_contain_text("815 MB")
        self.assertEqual(self.scans, [dict(target="mac", action="list")])
        self.snapshot("ollama-desktop")
        self.pc()
        expect(self.q("#ollama-start")).to_be_visible()
        self.assertEqual(self.scans[-1], dict(target="pc", action="list"))
        self.snapshot("ollama-stopped")
        self.q("#ollama-start").click()
        self.choose(WINDOWS)
        self.assertEqual(self.scans[-1], dict(target="pc", action="start"))
        self.assertIsNone(self.page.evaluate("kestir.slot"))
        expect(self.q("#message")).to_have_value("Summarize the meeting notes")
        expect(self.q("#message")).to_be_focused()
        expect(self.q("#api-notice")).to_contain_text("Windows PC over SSH")
        expect(self.q("#model-face")).to_contain_text("Windows PC")
        expect(self.q("#header-machine")).to_have_text("Ollama · Windows PC")
        for selector in ("#plan-actions", "#chat-phone", "#speed-trigger", "#effort-trigger",
                         "#permission-trigger", "#send-parallel"):
            expect(self.q(selector)).to_be_hidden()
        self.snapshot("ollama-windows-composer")
        self.q("#message").press("Enter")
        expect(self.q("#notice")).to_contain_text("Synthetic delivery failure")
        expect(self.q("#message")).to_have_value("Summarize the meeting notes")
        data, = [body for path, body in self.requests if path == "messages"]
        self.assertEqual({k: data[k] for k in ("model", "machine", "permission", "provider", "speed", "effort")},
                         dict(model=WINDOWS["id"], machine="mac", permission="read-only",
                              provider="custom", speed="standard", effort="auto"))
        self.assertFalse(data["remote_enabled"])
        self.assertFalse({"key", "workflow", "delivery", "url", "target"} & data.keys())

    def test_removed_local_model_and_explicit_api_switch(self):
        self.models = [LOCAL, WINDOWS, dict(id="api-backup", name="Other API", efforts=[])]
        self.open()
        self.q("#message").fill("Keep this draft")
        self.picker()
        self.choose(LOCAL)
        expect(self.q("#model option[value=api-backup]")).to_have_count(0)
        expect(self.q("#send")).to_be_enabled()
        self.installed["mac"] = []
        self.picker()
        expect(self.q("#ollama-status")).to_contain_text("No local models")
        self.page.keyboard.press("Escape")
        expect(self.q("#model")).to_have_value(LOCAL["id"])
        expect(self.q("#model-face")).to_contain_text("Unavailable Ollama")
        expect(self.q("#send")).to_be_disabled()
        self.q("#message").press("Enter")
        self.assertFalse(any(path == "messages" for path, _ in self.requests))
        self.q("#provider").click()
        self.q('#provider-menu [aria-label="API"]').click()
        expect(self.q("#model")).to_have_value("api-backup")
        expect(self.q("#model option")).to_have_count(1)
        expect(self.q("#provider-face")).to_have_text("API")
        expect(self.q("#message")).to_have_value("Keep this draft")
        self.assertTrue(all(call["target"] == "mac" for call in self.scans))

    def test_existing_chat_and_accounts(self):
        self.models = [WINDOWS]
        self.chat = dict(id="chat", title="Conversation", machine="mac", provider="custom", status="done",
                         model=WINDOWS["id"], earlier_count=0, updated_at=100, messages=[
                             dict(request_id="r", provider="custom", model=WINDOWS["id"], created_at=100,
                                  text="Hello", reply="Hi", status="done")])
        self.open()
        self.page.evaluate("kestir.openChat('chat')")
        expect(self.q(".byline")).to_contain_text("Ollama")
        expect(self.q(".byline")).to_contain_text("Windows PC")
        self.q("#message").fill("Stay here")
        self.via_accounts()
        self.button("Ollama…").click()
        self.choose(LOCAL)
        expect(self.q("#message")).to_have_value("Stay here")
        self.assertEqual(self.page.evaluate("kestir.slot"), "chat")
        expect(self.q("#model-face")).to_contain_text("This computer")
        expect(self.q(".byline")).to_contain_text("Windows PC")
        self.assertFalse(any(path == "messages" for path, _ in self.requests))

    def test_onboarding_and_compact_native_windows(self):
        self.first = True
        self.targets = ["mac"]
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.add_init_script("window.kestirWindows=true")
        self.open()
        self.page.evaluate("theme('light')")
        start = self.q("#starter [data-assistant=ollama]")
        expect(start).to_be_visible()
        self.snapshot("ollama-welcome-390")
        self.assertEqual(self.scans, [])
        start.click()
        expect(self.q("#ollama-targets")).to_be_hidden()
        expect(self.q("[data-ollama-target=pc]")).to_have_count(0)
        expect(self.q("#account-key")).to_have_count(0)
        self.choose(SMALL)
        self.assertTrue(self.page.evaluate("kestir.slot.startsWith('~new:')"))
        expect(self.q("#message")).to_have_value("")
        expect(self.q("#api-notice")).to_contain_text("this computer")
        self.assertEqual(self.scans, [dict(target="mac", action="list")])
        self.assertFalse(any(path == "messages" for path, _ in self.requests))
        self.assertTrue(self.q("#composer").evaluate("d=>d.scrollWidth<=d.clientWidth"))

    def test_refresh_errors_and_recovery(self):
        self.states["mac"] = "missing"
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.open()
        self.page.evaluate("theme('light')")
        self.picker()
        expect(self.q("#ollama-status")).to_contain_text("Install and open")
        self.pc()
        self.choose(WINDOWS)
        self.q("#message").fill("Keep me")
        self.states["pc"] = "offline"
        self.picker()
        self.pc()
        expect(self.q("#ollama-status")).to_contain_text("offline")
        expect(self.q("#send")).to_be_disabled()
        self.snapshot("ollama-offline-390")
        for state in ("failed", "error"):
            self.states["pc"] = state
            self.q("#ollama-refresh").click()
            expect(self.q("#ollama-refresh")).to_be_enabled()
            expect(self.q("#ollama-status")).to_contain_text("Could not check")
            expect(self.q("#ollama-start")).to_have_count(0)
        self.states["pc"] = "ready"
        self.installed["pc"] += [model("pc", "long", "example/very-long-chat-model-name-without-spaces:latest")]
        self.q("#ollama-refresh").click()
        expect(self.q("[data-ollama-model]")).to_have_count(2)
        self.assertTrue(self.manager.evaluate("d=>d.scrollWidth<=d.clientWidth"))
        active = self.q('[data-ollama-model][aria-current=true] svg use')
        expect(active).to_have_attribute("href", "#ollama-check")
        self.assertTrue(active.evaluate("el => el.getBBox().width > 0"))
        self.snapshot("ollama-390")
        self.choose(WINDOWS)
        expect(self.q("#send")).to_be_enabled()
        expect(self.q("#message")).to_have_value("Keep me")
        self.snapshot("ollama-composer-390")

    def test_late_scan_keeps_the_chosen_computer(self):
        self.open()
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.evaluate("""() => {
            const request=kestir.api;
            kestir.api=async (path, body)=>{
                const data=await request(path,body);
                if (path==='ollama' && body.target==='pc') {
                    await new Promise(resolve=>{window.finishScan=resolve});
                }
                return data;
            };
        }""")
        self.picker()
        self.snapshot("ollama-local-390")
        self.q('[data-ollama-target="pc"]').click()
        self.page.wait_for_function("typeof window.finishScan==='function'")
        expect(self.q("#ollama-refresh")).to_be_disabled()
        expect(self.q("#ollama-models button")).to_have_count(0)
        self.q('[data-ollama-target="mac"]').click()
        expect(self.q("#ollama-models button")).to_have_count(2)
        self.page.evaluate("window.finishScan()")
        expect(self.q("[data-ollama-target=mac]")).to_have_attribute("aria-pressed", "true")
        expect(self.q("[data-ollama-model=ollama-remote]")).to_have_count(0)
        self.choose(LOCAL)

    def test_disabled_and_phone_do_not_offer_local_models(self):
        self.enabled = False
        self.open()
        expect(self.q("#provider option")).to_have_count(2)
        self.enabled = True
        self.open(accounts.ORIGIN.replace("http:", "https:"))
        expect(self.q("#provider option")).to_have_count(2)
        expect(self.manager).to_have_count(0)
        self.assertEqual(self.scans, [])
