"""Regression for a long desktop turn. No real account, user data or model calls."""
import threading
import unittest

from playwright.sync_api import expect

import events
import live_run
import test_browser


class ActivityUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    site = test_browser.BrowserTest.site
    guard_view = test_browser.BrowserTest.guard_view

    def provider(self, model, text, history, image, cancel, *, options):
        self.calls.append(options)
        if not self.finish.wait(30):
            raise TimeoutError("fixture not released")
        return "I fixed how the chat displays steps. You can review just the file changes or failed attempts."

    def send(self, kind, **data):
        events.progress(self.calls[0],dict(type=kind,**data))

    def step(self, key, command=None, *, failed=False, active=False, **fields):
        item=dict(type="commandExecution",id=str(key),command=command,status="inProgress",**fields)
        self.send("item.started",item=live_run._tool(item))
        if not active:
            item.update(status="failed" if failed else "completed",exitCode=int(failed))
            self.send("item.completed",item=live_run._tool(item))

    def begin(self,p):
        p.evaluate("document.documentElement.dataset.theme='dark'")
        p.locator('#message').fill('Improve the progress display in chat and test it on a longer task.')
        p.locator('#message').press('Enter')
        expect(p.locator('#thread [data-status=running]')).to_be_visible()

    def test_long_turn_collapses_earlier_steps_and_keeps_real_activity(self):
        directory = test_browser.QA / 'activity'
        directory.mkdir(exist_ok=True,parents=True)
        self.finish=threading.Event()
        with self.site(self.playwright.webkit,1340,864) as (p,server):
            q=p.locator
            try:
                self.begin(p)
                self.send("commentary",text="Earlier steps are collapsed. I am checking that the list stays collapsed after the next update.", complete=True)
                for i in range(29):
                    if i in (13,14):
                        self.send("item.started",item=dict(type="web_search",id=str(i)))
                        self.send("item.completed",item=dict(type="web_search",id=str(i)))
                    else:
                        self.step(i)
                self.step("read","/bin/zsh -lc 'cat index.html'",commandActions=[dict(type="read",path="src/index.html")],
                          aggregatedOutput="sample\n"*74)
                self.send("item.completed",item=live_run._tool(dict(type="fileChange",status="completed",id="edit",
                          changes=[dict(kind={"type":"update"},path="src/events.py",
                                        diff="@@ -1,2 +1,8 @@\n-a\n-b\n"+"+line\n"*8)])))
                self.step("tests","python3 -m unittest test_activity_ui",active=True)
                steps=[dict(text=text,status=status) for text,status in (
                    ("Review the tool list","completed"),("Collapse earlier steps","completed"),
                    ("Check progress over 32 steps","in_progress"),("Review the final reply","pending"))]
                self.send("item.updated",item=dict(type="todo_list",items=steps))
                expect(q('.tool-steps > summary')).to_contain_text("32 actions")
                self.assertIn('Ran 27 commands',q('.tool-steps > summary').get_attribute('title'))
                expect(q('.tool-recent .added')).to_have_text("+8")
                expect(q('.tool-recent .removed')).to_have_text("-2")
                expect(q('.tool-steps[open]')).to_have_count(0)
                expect(q('.tool-recent .tool-target:visible')).to_have_text(['index.html','events.py','unittest'])
                expect(q('.tool-recent .tool-dot:visible')).to_have_count(3)
                expect(q('.tool-recent [data-state=running] .tool-name')).to_have_text('Run tests')
                expect(q('.run-info')).to_contain_text("Working")
                q('.tool-recent .tool-detail summary').first.click()
                expect(q('.tool-recent pre').first).to_have_text('cat index.html')
                q('.tool-recent .tool-detail summary').first.click()
                expect(q('.work-plan [data-step=completed]')).to_have_count(2)
                expect(q('.work-plan [data-step=in_progress]')).to_be_visible()
                expect(q('.run-info')).to_be_in_viewport()
                self.guard_view(p)
                p.screenshot(path=directory/'running.png')
                q('.tool-steps > summary').focus()
                p.keyboard.press('Enter')
                trace=q('.activity-trace > li')
                expect(trace).to_have_count(6)
                expect(q('.activity-trace > .tool-run > details > summary .tool-name')).to_have_text(
                    ["Ran 13 commands", "Searched 2 times", "Ran 14 commands"])
                expect(trace.nth(3).locator('.tool-name')).to_have_text("Read")
                expect(trace.nth(3).locator('.tool-target')).to_have_text("index.html")
                expect(trace.nth(4).locator('.added')).to_have_text("+8")
                expect(trace.nth(5)).to_have_attribute('data-state','running')
                expect(q('.activity-trace details[open]')).to_have_count(0)
                p.screenshot(path=directory/'expanded.png')
                read=trace.nth(3).locator('.tool-detail')
                read.locator('summary').click()
                expect(read.locator('pre')).to_have_text("cat index.html")
                detail=read.locator('pre').bounding_box()
                line=read.locator('summary').bounding_box()
                self.assertLessEqual(detail["x"]+detail["width"],line["x"]+line["width"]+1)
                p.screenshot(path=directory/'detail.png')
                trace.nth(0).locator('summary').first.click()
                expect(trace.nth(0).locator('.tool-list .tool-line')).to_have_count(13)
                self.send("item.started",item=dict(type="web_search",id="late"))
                self.send("item.completed",item=dict(type="web_search",id="late"))
                expect(read.locator('pre')).to_be_visible()
                expect(trace.nth(0).locator('details').first).to_have_attribute('open','')
                trace.nth(0).locator('summary').first.click()
                read.locator('summary').click()
                q('.tool-steps > summary').click()
                p.set_viewport_size(dict(width=390,height=844))
                expect(q('#sidebar')).to_be_hidden()
                self.guard_view(p)
                expect(q('.tool-recent > li').last).to_have_attribute('data-state','running')
                p.screenshot(path=directory/'narrow.png')
                p.set_viewport_size(dict(width=1340,height=864))
                expect(q('#sidebar')).to_be_visible()
                self.send('item.completed',item=dict(type="command_execution",id="tests",status="completed",
                          aggregated_output="ok\n",exit_code=0))
                self.send('item.updated',item=dict(type="todo_list",items=[dict(s,status='completed') for s in steps]))
                self.send("reply",text="I fixed how the chat displays steps.")
                expect(q('.live')).to_contain_text("I fixed")
                expect(q('.tool-recent .tool-line:visible')).to_have_count(0)
                expect(q('.live .stream-cursor')).to_be_visible()
                expect(q('.run-info')).to_be_hidden()
                expect(q('.work-plan:visible,.run-notes:visible')).to_have_count(0)
                expect(q('.tool-steps > summary')).to_contain_text('33 actions')
                self.finish.set()
                expect(q('.reply-actions')).to_be_visible()
                expect(q('.tool-steps[open]')).to_have_count(0)
                expect(q('.tool-recent')).to_be_hidden()
                expect(q('.tool-steps > summary .added')).to_have_text("+8")
                expect(q('.tool-steps > summary .removed')).to_have_text("-2")
                expect(q('#thread .turn > details:visible')).to_have_count(1)
                expect(q('.work-plan:visible,.run-notes:visible')).to_have_count(0)
                self.guard_view(p)
                p.screenshot(path=directory/'answer.png')
                p.reload()
                q('.chat').first.click()
                expect(q('.tool-steps[open]')).to_have_count(0)
                q('.tool-steps > summary').click()
                expect(q('.work-plan [data-step=completed]')).to_have_count(4)
                expect(q('.activity-trace > li .tool-target').filter(has_text='events.py')).to_be_visible()
                expect(q('.activity-trace > .tool-run')).to_have_count(3)
            finally:
                self.finish.set()

    def test_activity_without_a_provider_plan(self):
        self.finish=threading.Event()
        with self.site(self.playwright.chromium,1240,820) as (p,server):
            q=p.locator
            try:
                self.begin(p)
                self.send("commentary",text="Checking the file list",complete=False)
                expect(q(".run-notes > p")).to_have_text("Checking the file list")
                self.send("commentary",text="Checking the file list.",complete=True)
                for i in range(17):
                    self.step(i,"cat view.py")
                for i in range(17,23):
                    self.step(i,"echo sample")
                for i in range(23,26):
                    self.step(i,"rg content main.py")
                self.step("check","python3 -m unittest test_activity_ui",active=True)
                expect(q(".tool-recent .tool-line:visible")).to_have_count(3)
                expect(q(".work-plan [data-step=completed]")).to_have_text(
                    ["Read files · 17 completed", "Search files · 3 completed"])
                expect(q(".work-plan [data-step=in_progress]")).to_have_text("Run tests")
                expect(q(".edit-plan")).to_have_count(0)
                expect(q(".run-notes > p")).to_have_text("Checking the file list.")
                expect(q(".run-notes summary")).to_have_count(0)
                self.guard_view(p)
                p.screenshot(path=test_browser.QA/"observed.png")
                self.send("item.updated",item=dict(type="todo_list",items=[
                    dict(text="Verify output",status="in_progress")]))
                expect(q(".work-plan li")).to_have_text(["Verify output"])
                self.send("item.completed",item=dict(type="command_execution",id="check",
                                                    status="completed",exit_code=0))
                self.send("reply",text="Review complete.")
                expect(q(".live")).to_contain_text("Review complete.")
                expect(q(".tool-recent")).to_be_hidden()
                expect(q(".run-info")).to_be_hidden()
                self.send("reply",text="")
                self.step("again","cat next.py",active=True)
                expect(q(".tool-recent [data-state=running] .tool-target")).to_have_text("next.py")
                expect(q(".run-info")).to_be_visible()
                expect(q(".work-plan")).to_be_visible()
            finally:
                self.finish.set()

    def test_repeated_opaque_calls_keep_their_filtered_details(self):
        self.finish=threading.Event()
        with self.site(self.playwright.webkit,1060,670) as (p,server):
            q=p.locator
            try:
                self.begin(p)
                commands=[f"echo check{i}" for i in range(32)]
                for i,command in enumerate(commands):
                    self.step(i,command)
                expect(q('.tool-steps > summary')).to_have_text("Ran 32 commands")
                q('.tool-steps > summary').click()
                expect(q('.activity-trace > li')).to_have_count(1)
                expect(q('.tool-line:visible')).to_have_count(1)
                q('.tool-run > details > summary').click()
                expect(q('.tool-run .tool-list .tool-line:visible')).to_have_count(32)
                q('.tool-detail summary').nth(28).click()
                expect(q('.tool-detail pre').nth(28)).to_have_text(commands[28])
                self.step('extra','echo extra')
                expect(q('.tool-steps > summary')).to_have_text("Ran 33 commands")
                expect(q('.tool-run > details > summary')).to_have_text("Ran 33 commands")
                expect(q('.tool-detail pre').nth(28)).to_be_visible()
                expect(q('.tool-detail pre').nth(28)).to_have_text(commands[28])
                self.assertEqual(q('.tool-detail pre').all_text_contents(), commands+['echo extra'])
            finally:
                self.finish.set()

    def test_long_claude_run_and_out_of_order_results(self):
        self.finish=threading.Event()
        with self.site(self.playwright.chromium,1120,760) as (p,server):
            q=p.locator
            try:
                self.begin(p)
                def use(i, name, **data):
                    self.send('assistant',message={'content':[dict(type='tool_use',name=name,id=str(i),input=data)]})
                def end(i, failed=False):
                    self.send('user',message={'content':[dict(type='tool_result',tool_use_id=str(i),
                                                         content="private-output",is_error=failed)]})
                use(0,'Bash',command='python3 -m pytest')
                use(1,'Edit',file_path="src/main.py",old_string="old",new_string="x\ny")
                end(1)
                for i in range(2,34):
                    use(i,'Read',file_path=f"src/page{i}.py")
                    end(i, i==5)
                expect(q('.tool-steps>summary')).to_contain_text('one attempt failed')
                expect(q('.tool-recent .added')).to_have_text("+2")
                expect(q('.tool-recent .removed')).to_have_text("-1")
                q('.tool-steps > summary').click()
                failed=q('.activity-trace > li[data-state=error]')
                expect(failed).to_have_count(1)
                expect(q('.activity-trace > li')).to_have_count(3)
                expect(failed.locator('summary .tool-failed').first).to_have_text('1 failed')
                failed.locator('summary').first.click()
                expect(failed.locator('li[data-state=error] .tool-target')).to_have_text('page5.py')
                expect(failed.locator('li[data-state=error] .tool-failed')).to_have_text('Failed')
                def color(state):
                    return failed.locator('li[data-state='+state+'] .tool-dot').first.evaluate('el => getComputedStyle(el).color')
                self.assertNotEqual(color('error'),color('done'))
                q('.tool-steps > summary').click()
                end(0)
                use(34,'Read',file_path='src/next.py')
                expect(q('.tool-recent [data-state=running] .tool-target')).to_have_text('next.py')
                expect(q('.tool-steps[open]')).to_have_count(0)
                self.assertNotIn("private-output",q('#thread').text_content())
                self.guard_view(p)
                end(34)
            finally:
                self.finish.set()

    def test_many_actions_keep_errors_accessible_without_a_log_dump(self):
        directory = test_browser.QA / "activity"
        directory.mkdir(exist_ok=True, parents=True)
        self.finish=threading.Event()
        with self.site(self.playwright.chromium, 1340, 864) as (p,server):
            q=p.locator
            try:
                self.begin(p)
                for i in range(39):
                    command = ("cat src/report%d.py" % i if i%2 else "rg settings src/module%d.py" % i)
                    self.step(i, command, failed=i in {2,4,10,12,15,21,30})
                self.step("check", "python3 -m unittest test_activity_ui", active=True)
                expect(q('.tool-steps>summary')).to_contain_text('7 attempts failed')
                expect(q('.tool-steps>summary')).not_to_contain_text('steps')
                expect(q('.tool-recent .tool-line:visible')).to_have_count(3)
                expect(q('.tool-recent [data-state=running] .tool-name')).to_have_text('Run tests')
                p.screenshot(path=directory/'live.png')
                q('.tool-steps>summary').click()
                expect(q('.activity-trace > li')).to_have_count(2)
                expect(q('.activity-trace > li').last).to_have_attribute('data-state','running')
                self.assertTrue(q('.activity-body').evaluate('b=>b.scrollTop+b.clientHeight>=b.scrollHeight-2'))
                q('.tool-steps>summary').click()
                q('.tool-steps>summary').click()
                run=q('.activity-trace > li.tool-run')
                expect(run).to_have_count(1)
                expect(run.locator('summary .tool-name').first).to_have_text('Searched 20 times, read 19 files')
                expect(run.locator('summary .tool-failed').first).to_have_text('7 failed')
                run.locator('summary').first.click()
                expect(run.locator('li[data-state=error]')).to_have_count(7)
                first=run.locator('li[data-state=error]').first
                first.locator('.tool-detail summary').click()
                expect(first.locator('pre')).to_contain_text("module2.py")
                expect(first.locator('.exit-code')).to_have_text("Exit code 1")
                box=q('.activity-body').bounding_box()
                self.assertLessEqual(box["height"], 441)
                p.set_viewport_size(dict(width=390,height=844))
                expect(q('#sidebar')).to_be_hidden()
                self.guard_view(p)
                p.screenshot(path=directory/'failed-phone.png')
                self.send("item.completed",item=dict(type="command_execution",id="check",status="completed",exit_code=0))
                self.finish.set()
                expect(q('.reply-actions')).to_be_visible()
                expect(q('.tool-steps[open]')).to_have_count(0)
                p.screenshot(path=directory/'reply-phone.png')
                p.set_viewport_size(dict(width=1340,height=864))
                expect(q('#sidebar')).to_be_visible()
                p.screenshot(path=directory/'reply.png')
                q('.tool-steps>summary').click()
                expect(q('.activity-trace')).to_be_visible()
                p.screenshot(path=directory/'groups.png')
                expect(q('.tool-steps>summary')).to_have_attribute('title','Show all 40 actions')
                expect(q('.activity-trace > li')).to_have_count(2)
                expect(q('.activity-trace > li').first.locator('summary .tool-name').first).to_have_text('Searched 20 times, read 19 files')
            finally:
                self.finish.set()
