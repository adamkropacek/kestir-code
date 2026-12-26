"""Regression coverage for actual delivery, progress stability and sidebar activity."""
import time
import unittest

from playwright.sync_api import expect

import events
import migrate_sidebar
import test_browser


class ConversationUI(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site
    setUp = test_browser.BrowserTest.setUp

    def test_stream_and_disclosures_survive_updates_and_collapse_on_finish(self):
        with self.site(self.playwright.webkit, 1150, 770) as (p,server):
            q=p.locator
            q("#message").fill(test_browser.PROMPT)
            q("#send").click()
            expect(q("#thread [data-status=running]")).to_be_visible()
            opts=self.calls[0][-1]
            command=dict(type="command_execution", id="command-a", command="echo '<b>test</b>'")
            events.progress(opts,dict(type="item.started",item=command))
            expect(q(".tool-steps[open]")).to_have_count(0)
            q(".run-toggle").click()
            q(".tool-detail summary").click()
            expect(q(".tool-detail pre")).to_have_text(command["command"])
            expect(q(".tool-detail b")).to_have_count(0)
            events.progress(opts,dict(type="item.completed",item=command))
            events.progress(opts,dict(type="item.started",item=dict(type="file_change",id="edit",
                            changes=[dict(kind="update",path="notes.md")])))
            expect(q(".tool-detail")).to_have_count(2)
            expect(q(".tool-detail pre").first).to_be_visible()
            q(".tool-detail summary").last.click()
            expect(q(".tool-detail pre").last).to_contain_text("notes.md")
            events.progress(opts,dict(type="item.completed",item=dict(type="file_change",id="edit")))
            events.progress(opts,dict(type="item.completed",item=dict(type="agent_message",text="**Partial** reply")))
            expect(q(".live strong")).to_have_text("Partial")
            q("#stop").click()
            expect(q("#thread [data-status=stopped]")).to_be_visible()
            expect(q(".live")).to_have_count(0)
            expect(q(".tool-steps[open]")).to_have_count(0)
            q(".tool-steps > summary").click()
            expect(q(".tool-detail")).to_have_count(2)

    def test_promote_on_send_preserve_progress_and_labels(self):
        with self.site(self.playwright.webkit, 1420, 875) as (p,server):
            q=p.locator
            now=int(time.time()*1000)
            with server.chat.lock, server.chat.db as db:
                db.executemany("""INSERT INTO chats(id,title,provider,updated_at,pinned,pin_rank,source_seen,source_machine)
                            VALUES (?,?, 'codex',?,1,?,?,?)""",
                    [(f'demo{n}',title,now-3000*n,n,now-3000*n,device) for n,(title,device) in enumerate(
                        [('Deploy preview','cloud'),('Client review','pc'),('Refine the sidebar','mac')])])
            p.evaluate('kestir.reload()')
            expect(q('.chat').first).to_have_attribute('data-chat-id','demo0')
            self.assertEqual(len(set(q('.host-mark').evaluate_all("els=>els.map(e=>getComputedStyle(e).color)"))),3)
            q('[data-chat-id=demo2]').click()
            expect(q('#permission')).to_be_enabled()
            q('#message').fill(test_browser.PROMPT)
            q('#send').click()
            expect(q('.chat').first).to_have_attribute('data-chat-id','demo2')
            expect(q('#thread [data-status=running]')).to_be_visible()
            rid=q('#thread .turn').last.get_attribute('data-request-id')
            events.progress(dict(request_id=rid,chat_id='demo2'),
                             {'type':'item.started','item':{'type':'command_execution'}})
            expect(q('.queue-state')).to_contain_text('Running a command')
            expect(q('.tool-steps summary')).to_have_text('One action in progress')
            expect(q('.tool-steps')).to_be_hidden()
            q('.run-toggle').click()
            p.evaluate("""() => {
              window.marker=document.querySelector('.queue-state');
              window.edits=0;
              new MutationObserver(r=>window.edits+=r.length).observe(marker,{childList:true,subtree:true,characterData:true});
            }""")
            q('#message').press_sequentially('A follow up message',delay=16)
            p.evaluate("kestir.flushDrafts()")
            expect(q('.tool-steps[open]')).to_have_count(1)
            self.assertTrue(p.evaluate("marker===document.querySelector('.queue-state') && !edits"))
            expect(q('#composer-usage')).to_have_count(0)
            expect(q('#context-usage')).to_be_visible()
            q('#stop').click()
            expect(q('#stop')).to_be_hidden()
            q('[data-chat-id=demo1]').click()
            expect(q('#permission')).to_be_enabled()
            q('#effort').select_option('high')
            p.evaluate('kestir.flushDrafts()')
            p.reload()
            expect(q('.chat').first).to_have_attribute('data-chat-id','demo2')
            q('[data-chat-id=demo2]').click()
            expect(q('#message')).to_have_value('A follow up message')
            self.assertEqual(len(self.calls),1)

    def test_promoted_item_leaves_hidden_queue_and_presents_elapsed_time(self):
        with self.site(self.playwright.webkit, 1280, 780) as (p,server):
            q=p.locator
            cid=server.chat.submit(dict(request_id="promotion-test", text=test_browser.PROMPT, provider="codex"))["chat_id"]
            with server.chat.lock:
                server.chat.lock.wait_for(lambda: cid in server.chat.executing and
                                         server.chat.executing[cid].started is not None, timeout=1)
                job=server.chat.executing[cid]
                job.started-=83
            # Reproduce a list/detail response made just before the worker took the item.
            p.evaluate('kestir.reload()')
            snapshot=server.chat.detail(cid,40)
            snapshot.update(status="queued", queued_count=1)
            snapshot["messages"][-1]["status"]="queued"
            p.evaluate("""data => {
                const send = window.fetch;
                window.fetch=(url,options)=>String(url).startsWith('/api/changes/') ?
                  Promise.resolve(new Response('{"changed":false}')) : send(url,options);
                kestir.openChat(data.id,false,data);
            }""",snapshot)
            expect(q("#thread [data-status=running]")).to_be_visible()
            expect(q("#queued")).to_be_hidden()
            expect(q(".run-clock")).to_contain_text("No output for 1m")
            self.assertRegex(q(".run-clock").inner_text(),r"^1:[2-4]\d")
            events.progress(dict(request_id=job.rid,chat_id=cid),
                            {"type":"item.started","item":{"type":"command_execution"}})
            expect(q(".run-clock")).not_to_contain_text("No output for")
            expect(q(".queue-state")).to_contain_text("Running a command")
            q("#stop").click()
            expect(q(".run-clock")).to_have_count(0)
            self.assertEqual(len(self.calls),1)

    def test_busy_chat_tracks_external_queue_and_does_not_jump_when_reading(self):
        with self.site(self.playwright.webkit, 1200, 795) as (p,server):
            q=p.locator
            with server.chat.lock, server.chat.db as db:
                db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('long','Code review','codex',100)")
                db.executemany("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                    VALUES (?,'long',randomblob(32),'Review the last change',0,?,'done','No issues found.')""",
                    [(f"old-{i}",i) for i in range(60)])
            def submit(key,text):
                server.chat.submit(dict(chat_id="long",request_id=key,provider="codex",text=text))
            submit("active-long",test_browser.PROMPT)
            # Other messages are follow-ups only once the initial request has actually started.
            with server.chat.lock:
                self.assertTrue(server.chat.lock.wait_for(lambda: "long" in server.chat.executing, 2))
            for i in range(3):
                submit("external-"+str(i),f"Follow up {i}")
            p.evaluate("kestir.reload()")
            q('[data-chat-id=long]').click()
            expect(q("#queue-count")).to_have_text("3 queued")
            expect(q(".run-clock")).to_be_in_viewport()
            feed=q("#messages")
            distance="el=>el.scrollHeight-el.scrollTop-el.clientHeight"
            self.assertLessEqual(feed.evaluate(distance),1)
            p.evaluate("kestir.openChat(null)")
            expect(q("#queued")).to_be_hidden()
            q('[data-chat-id=long]').click()
            expect(q("#queue-count")).to_have_text("3 queued")
            expect(q(".run-clock")).to_be_in_viewport()
            self.assertLessEqual(feed.evaluate(distance),1)
            feed.evaluate("el=>el.scrollTop=150")
            submit("external-3","Added by another client")
            expect(q("#queue-count")).to_have_text("4 queued")
            expect(q("#queue-list")).to_contain_text("Added by another client")
            self.assertAlmostEqual(feed.evaluate("el=>el.scrollTop"),150,delta=1)
            q("#stop").click()
            expect(q("#queued")).to_be_hidden()
            expected = ["Follow up 0", "Follow up 1", "Follow up 2", "Added by another client"]
            self.assertEqual([call[1] for call in self.calls], [test_browser.PROMPT, "\n\n---\n\n".join(expected)])
            self.assertEqual(len(self.requests),0)

    def test_sidebar_queue_tool_and_saved_times(self):
        with self.site(self.playwright.webkit,1340,820) as (p,server):
            q=p.locator
            now=int(time.time()*1000)
            with server.chat.lock,server.chat.db as db:
                db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('wall','Build overview','codex',?)",(now,))
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                    VALUES ('old-import','wall',randomblob(32),'Earlier note',0,?,'imported','Saved text')""",(now-999000,))
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,started_at,finished_at,status,reply)
                    VALUES ('completed','wall',randomblob(32),'Build the preview',0,?,?,?,'done','The preview is ready.')""",
                    (now-600000,now-480000,now-138000))
            def submit(key,text):
                server.chat.submit(dict(chat_id="wall",request_id=key,provider="codex",text=text))
            submit("timed-run",test_browser.PROMPT)
            with server.chat.lock:
                server.chat.lock.wait_for(lambda: "wall" in server.chat.executing and
                                         server.chat.executing["wall"].started is not None, timeout=1)
                job=server.chat.executing["wall"]
                job.started-=67
                with server.chat.db as db:
                    db.execute("UPDATE turns SET created_at=?,started_at=? WHERE request_id='timed-run'",(now-111000,now-67000))
            submit("waiting","Check the links")
            options=dict(request_id=job.rid,chat_id="wall")
            record=dict(id="demo-tool",type="command_execution")
            events.progress(options,dict(type="item.started",item=record))
            p.evaluate('kestir.reload()')
            q('[data-chat-id=wall]').click()
            expect(q('[data-request-id=old-import] .turn-duration')).to_have_count(0)
            expect(q('.turn-duration')).to_have_text('Ran 5:42 · Queued 2:00')
            expect(q('.run-info')).to_contain_text('Queued 0:44')
            expect(q('.chat time[data-since]')).to_be_visible()
            expect(q('.queue-duration')).to_be_visible()
            expect(q('.tool-steps')).to_be_hidden()
            q('.run-toggle').click()
            live=q('.tool-duration')
            expect(live).to_be_visible()
            for loc in [q('.chat time[data-since]'),q('.queue-duration'),live]:
                self.assertRegex(loc.inner_text(),r'^\d+:\d\d$')
            expect(live).not_to_have_text("0:00")
            events.progress(options,dict(type="item.completed",item=record))
            expect(q('.tool-duration[data-since]')).to_have_count(0)
            expect(q('.tool-steps[open]')).to_have_count(1)
            q('#stop').click()
            expect(q('#queued')).to_be_hidden()
            expect(q('[data-request-id=timed-run] .turn-duration')).to_contain_text('Ran 1:')
            expect(q('#thread time[data-since]')).to_have_count(0)
            expect(q('.chat time[data-since]')).to_have_count(0)
            p.reload()
            q('[data-chat-id=wall]').click()
            expect(q('[data-request-id=completed] .turn-duration')).to_have_text('Ran 5:42 · Queued 2:00')
            expect(q('[data-request-id=old-import] .turn-duration')).to_have_count(0)

    def test_old_error_is_history_not_current_status(self):
        with self.site(self.playwright.chromium, 1240, 780) as (p,server):
            q=p.locator
            with server.chat.lock,server.chat.db as db:
                db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('old','Test','codex',10)")
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,error)
                              VALUES ('sent','old',randomblob(32),'Review project settings',0,10,'error',
                              'No reply from the provider. Check the selected workspace and your CLI sign-in.')""")
            p.evaluate('kestir.reload()')
            q('[data-chat-id=old]').click()
            expect(q('#thread .error')).to_contain_text("No final reply was saved")
            expect(q('#status')).to_be_empty()
            q('#message').fill('Current draft')
            q('.recover-prompt').click()
            q('.recover-prompt').click()
            expect(q('#message')).to_have_value("Current draft\n\nReview project settings")
            self.assertFalse(self.calls)
            self.assertFalse(self.requests)

    def test_original_device_badges_never_select_a_machine(self):
        for host,expected in [('Test-MacBook-Pro','mac'),('desktop','pc'),('vps9','cloud'),('unknown',None)]:
            self.assertEqual(migrate_sidebar.original_machine({'host':host}),expected)
