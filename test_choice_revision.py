"""Revisions to draft choices must preserve user text and other answers."""
import os
import unittest
from playwright.sync_api import expect
import test_run_workflow_ui as base

@unittest.skipIf(os.environ.get("CODEX_SANDBOX")=="seatbelt", "No browser in a restricted session")
class ChoiceRevision(unittest.TestCase):
    setUpClass = classmethod(base.IntegrityUI.setUpClass.__func__)
    setUp = base.IntegrityUI.setUp
    site = base.IntegrityUI.site
    guard_view = base.IntegrityUI.guard_view
    paired = base.IntegrityUI.paired
    phone = base.IntegrityUI.phone

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append(text)
        options["run_receipt"]["checks"]["input_question"]=True
        return ("Which format?\n1. PDF - Print\n2. HTML - Web\n\n"
                "Which theme?\n1. Light\n2. Dark")

    def exercise(self, page):
        draft=page.locator("#message")
        draft.fill("Choose a layout")
        page.locator("#send").click()
        last=page.locator("#thread .turn").last
        expect(last.locator(".reply")).to_be_visible()
        expect(last.locator(".queue-state")).to_have_count(0)
        groups=last.locator(".draft-choices")
        expect(groups).to_have_count(2)
        draft.fill("Do not change my introduction.")
        first, second = groups.first, groups.last
        first.locator("button").first.click()
        second.locator("button").last.click()
        first.locator("button").last.click()
        expected="Do not change my introduction.\n\n1. HTML\n\n2. Dark"
        self.assertEqual(draft.input_value(),expected)
        first.locator("button").last.click()
        self.assertEqual(draft.input_value(),expected)
        edited="I chose another format.\n\n1. HTML, local only."
        draft.fill(edited)
        second.locator("button").first.click()
        self.assertEqual(draft.input_value(),edited+"\n\n2. Light")
        draft.fill("1. PDF")
        first.locator("button").first.click()
        self.assertEqual(draft.input_value(),"1. PDF")
        self.assertEqual(self.calls,["Choose a layout"])
        self.guard_view(page)

    def test_change_answer(self):
        with self.site(self.playwright.chromium,1360,850) as (page, server):
            self.exercise(page)

    def test_phone_change_answer(self):
        with self.paired() as (page, service):
            self.exercise(page)

    def test_numbered_questions_and_ambiguous_labels(self):
        from pathlib import Path
        source=(Path(__file__).parent/"index.html").read_text()
        fn=source[source.index('function addDraftChoices('):source.index('function recoverPrompt(')]
        browser=self.playwright.chromium.launch(channel="chrome",headless=True)
        self.addCleanup(browser.close)
        page=browser.new_page(viewport={"width":390,"height":780},offline=True)
        page.set_content('<article class="turn" data-request-id="q"><main></main></article>')
        page.evaluate("""() => {
            const node=(t,c,text)=>{const el=document.createElement(t);el.className=c;el.textContent=text||'';return el};
            const recoverPrompt=m=>{window.text=m.text};
            """+fn+"""
            window.test=reply=>{
              const main=document.querySelector('main');
              main.replaceChildren();
              addDraftChoices(main,reply,true);
              return Array.from(main.querySelectorAll('button'),b=>b.textContent);
            };
        }""")
        numbered="1. Format?\n1. PDF\n2. HTML\n\n2. Theme?\n1. Dark\n2. Light"
        with self.subTest("numbered"):
            self.assertEqual(page.evaluate("t=>test(t)",numbered),["PDF","HTML","Dark","Light"])
            page.locator("button").last.click()
            self.assertEqual(page.evaluate("text"),"2. Light")
        with self.subTest("ambiguous"):
            self.assertEqual(page.evaluate("t=>test(t)","Choose\n1. Tool - A\n2. Tool - B"),[])
