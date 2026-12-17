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
        return "I fixed how the chat displays steps. Long tasks now show the current activity and the most recent file change."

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
                expect(q('.tool-recent .tool-name')).to_have_text(["Read","Edit","Run tests"])
                expect(q('.tool-recent .tool-target')).to_have_text(["index.html","events.py","unittest"])
                expect(q('.tool-recent .added')).to_have_text("+8")
                expect(q('.tool-recent .removed')).to_have_text("-2")
                expect(q('.tool-steps > summary')).to_have_text("27 commands, 2 web searches")
                expect(q('.tool-steps[open]')).to_have_count(0)
                expect(q('.tool-line:visible')).to_have_count(3)
                expect(q('.work-plan [data-step=completed]')).to_have_count(2)
                expect(q('.work-plan [data-step=in_progress]')).to_be_visible()
                expect(q('.run-info')).to_be_in_viewport()
                self.guard_view(p)
                p.screenshot(path=directory/'running.png')
                q('.tool-steps > summary').focus()
                p.keyboard.press('Enter')
                expect(q('.tool-steps .tool-name')).to_have_text(['13 commands','2 web searches','14 commands'])
                expect(q('.tool-steps .tool-line:visible')).to_have_count(3)
                p.screenshot(path=directory/'expanded.png')
                q('.tool-steps > summary').click()
                q('.tool-recent .tool-detail summary').first.click()
                expect(q('.tool-recent pre').first).to_have_text("cat index.html")
                detail=q('.tool-recent pre').first.bounding_box()
                line=q('.tool-recent summary').first.bounding_box()
                self.assertLessEqual(detail["x"]+detail["width"],line["x"]+line["width"]+1)
                p.screenshot(path=directory/'detail.png')
                q('.tool-recent .tool-detail summary').first.click()
                p.set_viewport_size(dict(width=390,height=844))
                expect(q('#sidebar')).to_be_hidden()
                self.guard_view(p)
                p.screenshot(path=directory/'narrow.png')
                p.set_viewport_size(dict(width=1340,height=864))
                expect(q('#sidebar')).to_be_visible()
                self.send('item.completed',item=dict(type="command_execution",id="tests",status="completed",
                          aggregated_output="ok\n",exit_code=0))
                self.send('item.updated',item=dict(type="todo_list",items=[dict(s,status='completed') for s in steps]))
                self.send("reply",text="I fixed how the chat displays steps.")
                expect(q('.live')).to_contain_text("I fixed")
                expect(q('.tool-line:visible')).to_have_count(0)
                expect(q('.work-plan:visible,.run-notes:visible')).to_have_count(0)
                expect(q('.tool-steps > summary')).to_contain_text("32 steps")
                self.finish.set()
                expect(q('.reply-actions')).to_be_visible()
                expect(q('.tool-steps[open]')).to_have_count(0)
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
                expect(q('.tool-steps .tool-target')).to_have_text(["index.html","events.py","unittest"])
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
                expect(q('.tool-steps > summary')).to_have_text("32 commands")
                expect(q('.tool-line:visible')).to_have_count(0)
                q('.tool-steps > summary').click()
                expect(q('.tool-line:visible')).to_have_count(1)
                q('.tool-detail summary').click()
                self.assertEqual(q('.tool-detail pre').inner_text().splitlines(),commands)
                self.step('read','cat src/main.py')
                expect(q('.tool-recent .tool-target')).to_have_text('main.py')
                expect(q('.tool-detail pre').first).to_be_visible()
                self.assertEqual(q('.tool-detail pre').first.inner_text().splitlines(),commands)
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
                expect(q('.tool-recent .tool-target')).to_have_text(["pytest","main.py","page5.py"])
                expect(q('.tool-recent .tool-failed')).to_have_text("Failed")
                expect(q('.tool-recent .added')).to_have_text("+2")
                expect(q('.tool-recent .removed')).to_have_text("-1")
                expect(q('.tool-steps[open]')).to_have_count(0)
                q('.tool-steps > summary').click()
                expect(q('.tool-steps .tool-line')).to_have_count(31)
                q('.tool-steps > summary').click()
                end(0)
                use(34,'Read',file_path='src/next.py')
                expect(q('.tool-recent .tool-target').last).to_have_text('next.py')
                expect(q('.tool-steps[open]')).to_have_count(0)
                self.assertNotIn("private-output",q('#thread').text_content())
                self.guard_view(p)
                end(34)
            finally:
                self.finish.set()
