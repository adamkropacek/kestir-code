"""Desktop composer, status indicators and provider checklists on isolated loopback."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from playwright.sync_api import expect
import events
import test_browser as b
from test_multi_images import DATA


class Screens(unittest.TestCase):
    setUpClass = classmethod(b.BrowserTest.setUpClass.__func__)
    provider = b.BrowserTest.provider
    site = b.BrowserTest.site
    setUp = b.BrowserTest.setUp
    guard_view = b.BrowserTest.guard_view

    def test_select_paste_drop_delete_and_retry(self):
        for engine in (self.playwright.webkit, self.playwright.chromium):
            with self.subTest(engine=engine.name), self.site(engine, 1250, 800) as (p, _):
                q = p.locator
                self.assertTrue(q("#file").evaluate("el=>el.multiple"))
                q("#file").set_input_files([dict(name=f"shot{i}.png", mimeType="image/png", buffer=data)
                                             for i, data in enumerate(DATA)])
                expect(q(".shot")).to_have_count(2)
                self.assertFalse(p.evaluate("kestir.readyForUpdate()"))
                q("#message").fill("Compare these screenshots")
                p.evaluate("""() => {
                  for (const [kind,name] of [['paste','first'],['paste','second'],['drop','third']]) {
                    const data=new DataTransfer();
                    for(const img of document.querySelectorAll('.shot img')){
                      const raw=atob(img.src.split(',')[1]);
                      data.items.add(new File([Uint8Array.from(raw,c=>c.charCodeAt(0))],name+'.png',{type:'image/png'}));
                    }
                    const e=new Event(kind,{bubbles:true,cancelable:true});
                    Object.defineProperty(e,kind==='paste'?'clipboardData':'dataTransfer',{value:data});
                    document.getElementById('message').dispatchEvent(e);
                  }
                }""")
                expect(q(".shot")).to_have_count(8)
                q("#file").set_input_files(dict(name="extra.png", mimeType="image/png", buffer=DATA[1]))
                expect(q(".shot")).to_have_count(9)
                expect(q("#attachment-summary")).to_have_text("9 images")
                expect(q("#notice")).to_be_hidden()
                q(".shot button").nth(2).click()
                expect(q(".shot img").nth(4)).to_have_attribute("alt", "5. second.png")
                expect(q(".shot img").last).to_have_attribute("alt", "8. extra.png")
                q("#new-chat").click()
                expect(q("#attachment")).to_be_hidden()
                q(".draft-open").filter(has_text="Compare these screenshots").click()
                expect(q(".shot")).to_have_count(8)
                p.route("**/api/messages",lambda route:route.fulfill(status=400,json={"error":"Try again"}),times=1)
                q("#send").click()
                expect(q("#notice")).to_contain_text("Try again")
                expect(q(".shot")).to_have_count(8)
                q("#send").click()
                expect(q(".user").locator(".sent-image img")).to_have_count(8)
                expect(q("#attachment")).to_be_hidden()
                self.assertEqual(self.calls[-1][3], DATA + (DATA[1],) + DATA * 2 + (DATA[1],))
                p.reload()
                q(".chat").first.click()
                expect(q(".user").locator(".sent-image img")).to_have_count(8)
                self.guard_view(p)

    def test_working_indicator_follows_theme_and_motion_preference(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p, _):
            q = p.locator
            p.emulate_media(reduced_motion="no-preference")
            q("#message").fill(b.PROMPT)
            q("#send").click()
            state = q(".run-info [role=status]")
            expect(state).to_have_text("Working…")
            for theme in ("dark", "light"):
                p.evaluate("value => document.documentElement.dataset.theme = value", theme)
                purple = q("#machine-trigger .choice-mark").evaluate("el => getComputedStyle(el).color")
                self.assertEqual(purple, "rgb(189, 171, 210)" if theme == "dark" else "rgb(114, 89, 135)")
                expect(state).to_have_css("color", purple)
                self.assertEqual(state.evaluate("""el => {
                    const icon = getComputedStyle(el, '::before');
                    return [icon.color, icon.animationName, icon.animationIterationCount, icon.animationTimingFunction];
                }"""), [purple, "working-orbit", "infinite", "linear"])
            p.emulate_media(reduced_motion="reduce")
            self.assertEqual(state.evaluate("el => getComputedStyle(el, '::before').animationName"), "none")
            expect(state).to_be_visible()
            q("#stop").click()
            expect(state).to_have_count(0)

    def test_status_and_provider_plan(self):
        with self.site(self.playwright.webkit, 1320, 840) as (p,server):
            q=p.locator
            now=int(time.time()*1000)
            with server.chat.lock,server.chat.db as db:
                for i,(title,status,reply) in enumerate([('Add an export option','done','**Would you also like a PDF?**'),
                          ('Switch models','done','Your selection is saved.'),('Connect a server','error',None),
                          ('Export format','waiting','Should I use PDF or CSV?')]):
                    db.execute("INSERT INTO chats(id,title,provider,updated_at,unread_request_id) VALUES (?,?,'codex',?,?)",
                               (f'row{i}',title,now-i*60000,f'step{i}' if reply else None))
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply,options)
                                  VALUES (?,?,randomblob(32),'Check',0,?,?,?,'{"permission":"read-only"}')""",
                               (f'step{i}',f'row{i}',now-i*60000,status,reply))
            p.evaluate('kestir.reload()')
            for i,state in enumerate(('done','done','error','done')):
                dot=q(f'[data-chat-id=row{i}] .session-dot')
                expect(dot).to_have_attribute('data-state',state)
                expect(dot).to_be_visible()
            q('#message').fill(b.PROMPT)
            q('#send').click()
            expect(q('.chat').first.locator('.session-dot')).to_have_attribute('data-state','running')
            expect(q('#chats .group').filter(has_text='Running')).to_have_count(0)
            opts=self.calls[0][-1]
            def item(data):
                events.progress(opts,dict(type="item.updated",item=dict(type="todo_list",items=data)))
            item([dict(text="Check the inputs",completed=True),dict(text="Inspect UI",completed=False)])
            expect(q('.work-plan li')).to_have_count(2)
            expect(q('.work-plan li').first).to_have_attribute('data-step','completed')
            item([dict(text="Inspect UI",completed=True)])
            expect(q('.work-plan li')).to_have_count(1)
            events.progress(opts,dict(type="assistant",message={"content":[dict(type="tool_use",name="TodoWrite",
                input={"todos":[dict(content="Check <b>labels</b>",status="in_progress"),
                                dict(content="token=secret",status="pending")]})]}))
            expect(q('.work-plan [data-step=in_progress]')).to_have_text("Check <b>labels</b>")
            expect(q('.work-plan b')).to_have_count(0)
            expect(q('.work-plan li')).to_have_count(1)
            q('#stop').click()
            expect(q('.turn[data-status=stopped] .plan-view')).to_be_visible()
            expect(q('.work-plan')).to_be_hidden()
            expect(q('.run-info')).to_have_count(0)
            q('.plan-view summary').click()
            expect(q('.work-plan li')).to_have_text('Check <b>labels</b>')
            self.assertEqual(q('.work-plan li').evaluate("el=>getComputedStyle(el,'::before').animationName"),'none')

    def test_background_command_shows_its_last_line_and_age(self):
        with tempfile.TemporaryDirectory() as folder, self.site(self.playwright.webkit, 1320, 840) as (p,server):
            q=p.locator
            path=Path(folder)/"tasks"/"job.output"
            path.parent.mkdir()
            path.write_text("part 1 of 6 <b>x</b>\n")
            q('#message').fill(b.PROMPT)
            q('#send').click()
            expect(q('#thread [data-status=running] [role=status]')).to_be_visible()
            opts=self.calls[0][-1]
            events.progress(opts,dict(type="assistant",message={"content":[dict(type="tool_use",name="Bash",id="t",
                input=dict(command="python3 long.py",description="Copy the maps",run_in_background=True))]}))
            events.progress(opts,dict(type="user",tool_use_result={"backgroundTaskId":"job","backgroundOutputPath":str(path)},
                message={"content":[dict(type="tool_result",tool_use_id="t",content="started",is_error=False)]}))
            row=q('.command-output li')
            expect(row).to_have_count(1)
            expect(row.locator('.command-name')).to_have_text('Copy the maps')
            expect(row.locator('code')).to_have_text('part 1 of 6 <b>x</b>')
            path.write_text("part 2 of 6\n")
            expect(row.locator('code')).to_have_text('part 2 of 6')
            os.utime(path,(time.time()-13*60-5,)*2)
            expect(row.locator('.command-age')).to_have_text('No new output for 13m')
            path.write_text("token=abc")
            expect(row.locator('code')).to_contain_text('Last line hidden')
            self.guard_view(p)
            events.progress(opts,dict(type="system",subtype="task_notification",task_id="job",status="completed"))
            expect(q('.command-output')).to_have_count(0)
            q('#stop').click()

    def test_mixed_selection_and_invalid_jpeg(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p,server):
            q=p.locator
            q('#file').set_input_files(dict(name='broken.jpg',mimeType='image/jpeg',buffer=b'bad'))
            expect(q('#notice')).to_contain_text('Could not read')
            expect(q('.shot')).to_have_count(0)
            jpg=p.locator('#composer').screenshot(type='jpeg')
            q('#file').set_input_files([dict(name='shot.jpg',mimeType='image/jpeg',buffer=jpg),
                                       dict(name='shot.png',mimeType='image/png',buffer=DATA[1])])
            expect(q('.shot')).to_have_count(2)
            q('#send').click()
            expect(q('.reply')).to_be_visible()
            first,second=self.calls[-1][3]
            self.assertTrue(first.startswith(b'\x89PNG'))
            self.assertEqual(second,DATA[1])

    def test_large_files_and_later_pastes_share_the_budget(self):
        from test_multi_images import padded_png
        import base64
        import core
        with self.site(self.playwright.chromium, 1240, 820) as (p, _):
            q = p.locator
            # Valid PNGs with large ancillary chunks need no reduction in resolution.
            def image(n):
                data = base64.b64decode(padded_png(n * 1024 * 1024).split(",")[1])
                return dict(name=f"shot{n}.png", mimeType="image/png", buffer=data)
            q("#file").set_input_files(image(6))
            expect(q(".shot")).to_have_count(1)
            q("#file").set_input_files([image(4)] * 4)
            expect(q(".shot")).to_have_count(5, timeout=15000)
            q("#file").set_input_files([image(4)] * 2)
            expect(q(".shot")).to_have_count(7, timeout=20000)
            expect(q("#attachment-summary")).to_have_text("7 images")
            expect(q("#notice")).to_be_hidden()
            q("#send").click()
            expect(q(".reply")).to_be_visible(timeout=15000)
            images = self.calls[-1][3]
            self.assertEqual(len(images), 7)
            self.assertLessEqual(sum(map(len, images)), core.MAX_IMAGE_TOTAL)
            self.assertTrue(all(i[16:24] == DATA[0][16:24] for i in images))

    def test_wide_webp_and_bad_batch_keep_the_draft(self):
        with self.site(self.playwright.chromium, 1200, 780) as (p, _):
            q = p.locator
            q("#message").fill("Compare the screenshots")
            p.evaluate("""async () => {
                const canvas=document.createElement('canvas');
                canvas.width=9600; canvas.height=120;
                canvas.getContext('2d').fillRect(0,0,500,40);
                const webp=await new Promise(r=>canvas.toBlob(r,'image/webp'));
                attach([new File([webp],'wide.webp',{type:'image/webp'})]);
            }""")
            expect(q("#attachment-summary")).to_have_text("1 image · 1 resized")
            q("#file").set_input_files([dict(name="ok.png",mimeType="image/png",buffer=DATA[1]),
                                        dict(name="bad.jpg",mimeType="image/jpeg",buffer=b"bad")])
            expect(q("#notice")).to_contain_text("Could not read")
            expect(q("#message")).to_have_value("Compare the screenshots")
            expect(q(".shot")).to_have_count(1)
            q("#file").set_input_files(dict(name="ok.png",mimeType="image/png",buffer=DATA[1]))
            expect(q("#attachment-summary")).to_have_text("2 images · 1 resized")
            q("#send").click()
            expect(q(".reply")).to_be_visible()
            first, second = self.calls[-1][3]
            self.assertEqual(int.from_bytes(first[16:20], "big"), 8192)
            self.assertEqual(second, DATA[1])

    def test_touch_navigation_and_removal_across_pages(self):
        with self.site(self.playwright.chromium, 390, 844) as (p, _):
            q = p.locator
            q("#file").set_input_files([dict(name=f"{n}.png", mimeType="image/png", buffer=DATA[n%2])
                                        for n in range(12)])
            expect(q("#attachment-summary")).to_have_text("12 images")
            expect(q("#attachment-range")).to_have_text("10-12")
            expect(q("#attachment-next")).to_be_disabled()
            q("#attachment-prev").tap()
            expect(q("#attachment-range")).to_have_text("7-9")
            remove = q(".shot button").nth(7)
            expect(remove).to_be_in_viewport()
            self.assertTrue(remove.evaluate("e=>e.clientWidth>=44 && e.clientHeight>=44"))
            remove.tap()
            expect(q("#attachment-summary")).to_have_text("11 images")
            expect(q(".shot img").nth(7)).to_have_attribute("alt","8. 8.png")
            q("#send").tap()
            expect(q(".reply")).to_be_visible()
            self.assertEqual(self.calls[-1][3], (DATA*6)[:7]+(DATA*6)[8:])

    def test_image_only_queue(self):
        with self.site(self.playwright.webkit, 390, 844) as (p,server):
            q=p.locator
            q('#message').fill(b.PROMPT)
            q('#send').click()
            # The optimistic Sending preview also uses .run-info, before attachments are enabled.
            expect(q('#thread [data-status=running] .run-info')).to_be_visible()
            expect(q('#attach')).to_be_enabled()
            q('#file').set_input_files([dict(name='shot.png',mimeType='image/png',buffer=data) for data in DATA])
            expect(q('.shot')).to_have_count(2)
            q('#send').click()
            expect(q('#queue-preview')).to_have_text('2 PNGs')
            q('#stop').click()
            expect(q('.user').last.locator(".sent-image img")).to_have_count(2)
            expect(q('.reply')).to_be_visible()
            self.assertEqual(self.calls[-1][3],DATA)
            self.guard_view(p)
