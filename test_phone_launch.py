"""Approved phone, real loopback requests, isolated storage and synthetic assistants."""
from contextlib import contextmanager
import time
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import machines
import mobile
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
            mac.locator('#session-options').click()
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

    def test_context_after_phone_reload(self):
        import events
        original = self.provider
        def provider(*args, **kwargs):
            events.progress(kwargs['options'], dict(type='usage', usage=dict(input_tokens=152817),
                total=dict(inputTokens=4861608,outputTokens=17000)))
            return original(*args, **kwargs)
        self.provider = provider
        with self.paired() as (phone, service):
            service.models[0]['context'] = 872000
            phone.evaluate('kestir.loadModels()')
            p = phone.locator
            p('#model').select_option('mac-model')
            p('#message').fill('Review the release')
            p('#send').tap()
            expect(p('.reply')).to_have_count(1)
            expect(p('#context-usage')).to_have_text('18%')
            options = self.calls[0][-1]
            events.forget_chat(options['chat_id'], [options['request_id']])
            phone.reload()
            expect(p('#open-sidebar')).to_be_visible()
            p('#open-sidebar').tap()
            p(f'.chat[data-chat-id="{options["chat_id"]}"]').tap()
            expect(p('#context-usage')).to_have_text('18%')
            for width in (320,390):
                phone.set_viewport_size(dict(width=width,height=740))
                p('#context-usage').tap()
                expect(p('#context-reading')).to_have_text('152,817 of 872,000 tokens used (18%). 719,183 tokens remaining.')
                expect(p('#context-close')).to_be_in_viewport()
                phone.screenshot(path=QA/f'context-{width}.png')
                p('#context-close').tap()
            p('#open-sidebar').tap()
            p('#new-chat').tap()
            expect(p('#context-usage')).to_have_text('-')

    def test_phone_shared_tree_and_refresh(self):
        with self.paired() as (phone, service):
            now = int(time.time()*1000)
            with service.lock, service.db as db:
                db.executemany("""INSERT INTO chats(id,title,group_name,provider,updated_at,remote_enabled,parent_id,is_subsession)
                    VALUES (?,?,'Studio','codex',?,?,?,?)""",
                    [('root','Website redesign',now,1,None,0), ('child','Mobile navigation',now,1,'root',1),
                     ('other','Release notes',now-1,1,None,0), ('hidden','Private',now,0,'root',1)])
                for cid in ('root','hidden'):
                    db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,started_at)
                        VALUES (?,?,randomblob(32),'Check',0,?,'running',?)""",(cid,cid,now-80000,now-80000))
                    db.execute("""INSERT INTO agent_results(id,request_id,name,status,created_at,finished_at,summary,summary_kind)
                        VALUES (?,?,?,'done',?,?,'internal result','result')""",
                        (cid,cid,'Review layout' if cid=='root' else 'Private agent',now-60000,now-10000))
            phone.evaluate("kestir.reload()")
            p=phone.locator
            p('#open-sidebar').tap()
            child=p('#chats [data-chat-id=child]')
            expect(child).to_have_attribute('data-subsession','true')
            expect(p('.sidebar-agent')).to_have_count(1)
            expect(p('.sidebar-agent')).to_contain_text('Review layout')
            self.assertNotIn('internal result',phone.evaluate("async()=>JSON.stringify(await kestir.api('phone-agents'))"))
            expect(p('[data-chat-id=hidden]')).to_have_count(0)
            for width in (320,390,1024):
                phone.set_viewport_size(dict(width=width,height=1366 if width==1024 else 844))
                expect(child).to_be_in_viewport()
                self.assertTrue(child.evaluate('e=>e.scrollWidth<=e.clientWidth+1'))
                close = p("#close-sidebar").bounding_box()
                panel = p("#sidebar").bounding_box()
                self.assertLessEqual(close["x"]+close["width"], panel["x"]+panel["width"]+1)
                if width == 1024:
                    self.assertGreaterEqual(panel["width"], 320)
                phone.screenshot(path=QA/f'tree-{width}.png')
            phone.set_viewport_size(dict(width=390,height=844))
            expect(p('#sidebar')).to_be_hidden()
            p('#open-sidebar').tap()
            p('.sidebar-agent').tap()
            expect(p('#chats [data-chat-id=root]')).to_have_attribute('aria-current','true')
            p('#open-sidebar').tap()
            child.tap()
            expect(p('#chats [data-chat-id=child]')).to_have_attribute('aria-current','true')
            p('#open-sidebar').tap()
            p('#phone-settings').tap()
            expect(p('#phone-refresh small')).to_have_text('v'+mobile.PHONE_VERSION)
            phone.screenshot(path=QA/'reload.png')
            phone.evaluate('dictating={}')
            p('#phone-refresh').tap()
            expect(p('#phone-refresh-note')).to_contain_text('dictation')
            phone.evaluate("dictating=null; draftFor(active).text='Draft'")
            p('#phone-refresh').tap()
            expect(p('#phone-refresh-note')).to_contain_text('draft')
            phone.evaluate("draftFor(active).text=''")
            with phone.expect_navigation():
                p('#phone-refresh').tap()
            expect(p('#chats [data-chat-id=child]')).to_have_attribute('aria-current','true')
            phone.route('**/api/phone-version',lambda r:r.fulfill(json={'version':'next'}))
            phone.evaluate("dictating={}; window.dispatchEvent(new Event('online'))")
            expect(p('#message')).to_be_visible()
            phone.wait_for_timeout(350)
            self.assertTrue(phone.evaluate('!!dictating'))
            with phone.expect_navigation():
                phone.evaluate("dictating=null; document.activeElement.blur(); window.dispatchEvent(new Event('online'))")
            expect(p('#chats [data-chat-id=child]')).to_have_attribute('aria-current','true')

    def test_phone_accounts_settings_and_compact_controls(self):
        with self.paired() as (phone, service):
            p = phone.locator
            p("#message").fill("Keep this draft")
            p("#open-sidebar").tap()
            expect(p("#usage [data-provider=codex] .weekly")).to_have_text("31%")
            expect(p("#usage [data-provider=claude] .session")).to_have_text("9%")
            for width, height in ((320, 568), (390, 844), (430, 932)):
                phone.set_viewport_size(dict(width=width, height=height))
                expect(p("#phone-settings")).to_be_in_viewport()
                expect(p("#new-chat")).to_be_in_viewport()
                self.assertEqual(p("#sidebar").bounding_box()["width"], width)
                if height < 680:
                    expect(p("#phone-account-link")).to_be_visible()
                    self.assertGreater(p("#chat-space").bounding_box()["height"], 0)
                    p("#phone-account-link").tap()
                    expect(p("#account-body time")).to_have_count(4)
                    p("#account-close").tap()
                else:
                    p("#usage [data-provider=codex]").tap()
                    expect(p("#account-caption")).to_have_text("Codex")
                    expect(p("#account-body time")).to_have_count(2)
                    p("#account-close").tap()
                p("#phone-settings").tap()
                expect(p("#phone-accounts [data-provider=codex] .session")).to_have_text("12%")
                p("#phone-accounts [data-provider=claude]").tap()
                expect(p("#account-caption")).to_have_text("Claude")
                expect(p("#account-body")).to_contain_text("22% used")
                expect(p("#account-close")).to_be_in_viewport()
                p("#account-close").tap()
                expect(p("#phone-options")).to_be_visible()
                p("#phone-options h2 button").tap()
            phone.route("**/api/usage", lambda r: r.fulfill(status=503, json={"error":"Unavailable"}))
            p("#phone-settings").tap()
            expect(p("#phone-accounts .no-reading")).to_have_count(2)
            expect(p("#phone-accounts")).not_to_contain_text("0%")
            phone.unroute("**/api/usage")
            p("#phone-accounts [data-provider=codex]").tap()
            expect(p("#account-body")).to_contain_text("31% used")
            phone.touchscreen.tap(22, 80)
            expect(p("#account-details")).to_be_hidden()
            expect(p("#phone-options")).to_be_visible()
            phone.touchscreen.tap(22, 80)
            expect(p("#phone-options")).to_be_hidden()
            p("#close-sidebar").tap()
            expect(p("#message")).to_have_value("Keep this draft")
            self.assertFalse(self.calls)

    def test_first_target_tap_while_loading_and_retry(self):
        with self.paired() as (phone, service):
            p = phone.locator
            stalled = []
            # Stall the first request, then return the same failure for automatic retries.
            phone.route("**/api/phone-options", lambda r: r.fulfill(status=503, json={"error":"Offline"}))
            phone.route("**/api/phone-options", lambda route: stalled.append(route), times=1)
            phone.reload()
            expect(p("#phone-destination")).to_be_visible()
            p("#phone-destination").tap()
            expect(p("#phone-launch")).to_be_visible()
            expect(p("#phone-availability")).to_contain_text("Loading computers")
            self.assertEqual(len(stalled), 1)
            stalled.pop().fulfill(status=503, json={"error":"Offline"})
            expect(p("#phone-apply")).to_have_text("Try again")
            phone.unroute("**/api/phone-options")
            p("#phone-apply").tap()
            expect(p("#phone-folders")).to_contain_text("Workspace")
            p("#phone-launch h2 button").tap()
            phone.route("**/api/phone-options", lambda route: stalled.append(route))
            phone.reload()
            p("#phone-destination").tap()
            expect(p("#phone-launch")).to_be_visible()
            self.assertEqual(len(stalled), 1)
            stalled.pop().fallback()
            expect(p("#phone-folders")).to_contain_text("Workspace")
            p("#phone-launch h2 button").tap()
            self.assertFalse(self.calls)

    def test_folder_tap_during_background_refresh(self):
        with self.paired() as (phone, service):
            with service.lock, service.db as db:
                db.executemany("""INSERT INTO chats(id,title,group_name,provider,updated_at,remote_enabled)
                               VALUES (?,?,?,'codex',?,1)""",
                               [("item", "Notes", "Studio", 3), ("other", "Other chat", "", 2)])
            phone.evaluate("kestir.reload()")
            p = phone.locator
            p("#open-sidebar").tap()
            folder = p(".custom-group .group")
            original = folder.element_handle()
            touch = phone.context.new_cdp_session(phone)
            for _ in range(2):
                previous = folder.get_attribute("aria-expanded")
                box = folder.bounding_box()
                touch.send("Input.dispatchTouchEvent", {"type":"touchStart", "touchPoints":[
                    {"x":box["x"]+60, "y":box["y"]+box["height"]/2}]})
                with service.lock, service.db as db:
                    db.execute("UPDATE chats SET updated_at=updated_at+1 WHERE id='other'")
                phone.evaluate("kestir.reload()")
                self.assertTrue(original.evaluate("el=>el.isConnected"))
                touch.send("Input.dispatchTouchEvent", {"type":"touchEnd", "touchPoints":[]})
                expect(folder).to_have_attribute("aria-expanded", "true" if previous=="false" else "false")
            self.assertFalse(self.calls)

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
                self.assertEqual(model, "")  # Use this host’s native default.
                p("#message").fill("Follow up")
                p("#send").tap()
                expect(p(".reply")).to_have_count(2)
                for call in self.calls[-2:]:
                    options = call[4]
                    self.assertEqual((options["machine"], options["workspace"], options["permission"],
                                      options["model"], options["chat_id"]), (host, path, mode, model, cid))
                p("#quick-new").tap()

    def test_collapsed_unread_stays_local_to_phone(self):
        with self.paired() as (phone, service):
            now = int(time.time() * 1000)
            with service.lock, service.db as db:
                db.executemany('''INSERT INTO chats(id,title,group_name,provider,updated_at,remote_enabled,
                               sidebar_parent,parent_id,is_subsession,unread_request_id)
                               VALUES (?,?,'Studio','codex',?,?,'',?,?,?)''',
                               [('main','Release',now,1,None,0,'reply'),
                                ('sub','Parallel',now,1,'main',1,'side'),
                                ('private','Private',now,0,None,0,None),
                                ('branch','Branch',now,1,'private',0,'fork')])
                db.executemany('''INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                               VALUES (?,?,randomblob(32),'Check',0,?,'done','Complete')''',
                               [('reply','main',now), ('side','sub',now), ('fork','branch',now)])
            phone.evaluate('kestir.reload()')
            rows = phone.evaluate("async()=> (await kestir.api('chats')).chats")
            self.assertEqual(len(rows), 3)
            for row in rows:
                self.assertIs(row['unread'], True)
                self.assertNotIn('unread_request_id', row)
            stamp = f"3-{sum(row['updated_at'] for row in rows)}"
            for suffix in ('', '-3'):
                self.assertFalse(phone.evaluate("s=>kestir.api('changes/'+s)", stamp+suffix)['changed'])
            p = phone.locator
            p('#open-sidebar').tap()
            folder = p('[data-group="Studio"] .group')
            folder.tap()
            expect(p('#chats .chat')).to_have_count(1)
            expect(p('#conversation-heading ~ .tree-row .chat')).to_have_count(0)
            main = p('[data-chat-id=main][data-unread]')
            expect(main.locator('.session-dot[data-state=done]')).to_be_visible()
            main.tap()
            expect(p('#thread .reply')).to_contain_text('Complete')
            p('#open-sidebar').tap()
            phone.evaluate('kestir.reload()')
            expect(p('#chats .chat')).to_have_count(0)
            self.assertEqual(service.detail('main')['unread_request_id'], 'reply')
            with phone.expect_response('**/api/changes/*') as response:
                phone.evaluate('checkList()')
            self.assertTrue(response.value.url.endswith('/'+stamp+'-3'))
            self.assertFalse(response.value.json()['changed'])
            with service.lock, service.db as db:
                db.execute("UPDATE chats SET updated_at=updated_at+1,unread_request_id='fresh' WHERE id='main'")
                db.execute('''INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                              VALUES ('fresh','main',randomblob(32),'Check',0,?,'done','Another answer')''', (now+1,))
            expect(main).to_be_visible()
            service.mark_read({'chat_id':'main', 'request_id':'fresh'})
            expect(p('#chats .chat')).to_have_count(0)
            expect(folder).to_have_attribute('aria-expanded', 'false')

    def test_phone_folder_alignment_and_nested_running_chat(self):
        with self.paired() as (phone, service):
            now = int(time.time() * 1000)
            rows = [("root", "Build", "Studio", ""), ("child", "Check the package", "Studio", "root"),
                    ("sibling", "Documentation", "Studio", ""), ("short", "Notes", "AI", ""),
                    ("long", "Copy", "A long folder name that does not fit on a small phone", "")]
            with service.lock, service.db as db:
                db.executemany("""INSERT INTO chats(id,title,group_name,sidebar_parent,provider,updated_at,remote_enabled)
                               VALUES (?,?,?,?,'codex',?,1)""", [(*row, now-i) for i, row in enumerate(rows)])
                db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,started_at)
                           VALUES ('job','child',randomblob(32),'Check',0,?,'running',?)""", (now-60000, now-59000))
            phone.evaluate("kestir.reload()")
            p = phone.locator
            p("#open-sidebar").tap()
            buttons = p("#chats .custom-group .group")
            studio = p('[data-group="Studio"] .group')
            child = p('[data-chat-id="child"]')
            root = p('[data-chat-id="root"]')
            expect(buttons).to_have_count(3)
            expect(studio).to_have_attribute("aria-expanded", "true")
            expect(studio.locator(".group-count")).to_have_text("3")
            expect(p("#chats .chat")).to_have_count(5)
            expect(p("#conversation-heading")).to_be_hidden()
            for width in (320, 390, 430):
                phone.set_viewport_size(dict(width=width, height=844))
                self.assertTrue(buttons.evaluate_all("""rows => {
                  const box=(r,s)=>r.querySelector(s).getBoundingClientRect();
                  const left=box(rows[0],'.truncate').left;
                  return rows.every(row=>{
                    const r=row.getBoundingClientRect(), icon=box(row,'svg:not(.twist)'), label=box(row,'.truncate'),
                      count=box(row,'.group-count'), arrow=box(row,'.twist');
                    return r.height>=44 && r.right<=innerWidth && row.scrollWidth<=row.clientWidth+1 &&
                      Math.abs(left-label.left)<1 && icon.left-r.left<16 && icon.right<label.left &&
                      label.width>80 && label.right<count.left && count.right<arrow.left && arrow.right<=r.right;
                  });
                }"""), width)
                child_title = child.locator(".truncate").bounding_box()
                self.assertGreater(child_title["x"], root.locator(".truncate").bounding_box()["x"])
                self.assertGreater(child_title["width"], 80)
                self.assertTrue(root.evaluate("""chat=>{
                  const icon=chat.querySelector('svg').getBoundingClientRect();
                  const toggle=chat.previousElementSibling.getBoundingClientRect();
                  return icon.width>0 && toggle.width>=44 && toggle.right<=icon.left;
                }"""), width)
            studio.tap()
            expect(studio).to_have_attribute("aria-expanded", "false")
            expect(root).to_have_count(0)
            expect(child.locator("time[data-since]")).to_be_visible()
            expect(child).to_have_count(1)
            expect(p('[data-group="Studio"] + .tree-row .chat')).to_have_attribute("data-chat-id", "child")
            expect(p("#conversation-heading ~ .tree-row .chat")).to_have_count(0)
            p("#sidebar").screenshot(path=QA / "running-folder.png", animations="disabled")
            p("#toggle-search").tap()
            p("#search").fill("Documentation")
            expect(p("#chats .chat")).to_have_count(1)
            expect(p("#chats .chat")).to_have_attribute("data-chat-id", "sibling")
            p("#toggle-search").tap()
            expect(studio).to_have_attribute("aria-expanded", "false")
            expect(root).to_have_count(0)
            with service.lock, service.db as db:
                db.execute("UPDATE turns SET status='done',reply='Complete' WHERE request_id='job'")
                db.execute("UPDATE chats SET updated_at=updated_at+1 WHERE id='child'")
            phone.evaluate("kestir.reload()")
            expect(child).to_have_count(0)
            expect(studio).to_have_attribute("aria-expanded", "false")
            expect(p("#conversation-heading ~ .tree-row .chat")).to_have_count(0)
            studio.tap()
            expect(child).to_have_count(1)
            expect(p('[data-group="Studio"] + .tree-row .chat')).to_have_attribute("data-chat-id", "root")
            expect(p("#conversation-heading ~ .tree-row .chat")).to_have_count(0)
            p(".tree-row:has([data-chat-id=root]) .toggle").tap()
            expect(child).to_have_count(0)
            p(".tree-row:has([data-chat-id=root]) .toggle").tap()
            child.tap()
            expect(p("#sidebar")).to_be_hidden()
            expect(p(".reply")).to_contain_text("Complete")
            self.assertFalse(self.calls)

    def test_composer_is_the_only_provider_picker(self):
        with self.paired() as (phone, service):
            p = phone.locator
            p("#message").fill("Check this folder")
            p("#provider").select_option("claude")
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=server]').tap()
            p("#phone-folders button").filter(has_text="Website").tap()
            expect(p("#phone-launch select")).to_have_count(1)
            expect(p("#phone-launch")).not_to_contain_text("Assistant")
            expect(p("#phone-permission option[value=bypass]")).to_have_count(0)
            mode = "workspace-write" if phone_targets.DEFAULT_PERMISSION == "bypass" else "read-only"
            expect(p("#phone-permission")).to_have_value(mode)
            p("#phone-apply").tap()
            expect(p("#provider")).to_have_value("claude")
            p("#provider").select_option("codex")
            expect(p("#phone-destination")).not_to_contain_text("Bypass")
            p("#send").tap()
            expect(p(".reply")).to_have_count(1)
            call, = self.calls
            self.assertEqual((call[0], call[4]["machine"], call[4]["permission"]), ("codex", "server", mode))

    def test_changed_availability_retry_and_cancel(self):
        with self.paired() as (phone, service):
            p = phone.locator
            p("#message").fill("Keep this draft")
            service.pc_info["providers"] = []
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            expect(p("#phone-availability")).to_contain_text("Codex or Claude Code")
            expect(p("#phone-selection")).to_be_hidden()
            service.pc_info["providers"] = ["claude"]
            p("#phone-apply").tap()
            expect(p("#phone-apply")).to_have_text("Use PC with Claude")
            expect(p("#phone-permission")).to_have_value("read-only")
            p("#phone-launch h2 button").tap()
            expect(p("#provider")).to_have_value("codex")
            expect(p("#phone-destination")).to_contain_text("MacBook")
            expect(p("#message")).to_have_value("Keep this draft")
            self.assertFalse(self.calls)
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            p("#phone-folders button").filter(has_text="Studio").tap()
            p("#phone-apply").tap()
            expect(p("#provider")).to_have_value("claude")
            expect(p("#provider option[value=codex]")).to_be_disabled()
            expect(p("#phone-destination")).to_contain_text("Read-only")
            p("#send").tap()
            expect(p(".reply")).to_have_count(1)
            call, = self.calls
            self.assertEqual((call[0], call[4]["machine"], call[4]["permission"]), ("claude", "pc", "read-only"))

    def test_same_model_keeps_effort_on_another_machine(self):
        with self.paired() as (phone, service):
            service.pc_info["models"] = online("Windows", [])["models"] + service.models
            p = phone.locator
            p("#message").fill("Review the project")
            p("#model").select_option("mac-model")
            p("#effort").select_option("high")
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            p("#phone-folders button").filter(has_text="Studio").tap()
            p("#phone-apply").tap()
            expect(p("#model")).to_have_value("mac-model")
            expect(p("#effort")).to_have_value("high")
            p("#send").tap()
            expect(p(".reply")).to_have_count(1)
            call, = self.calls
            self.assertEqual((call[4]["machine"], call[4]["model"], call[4]["effort"]), ("pc", "mac-model", "high"))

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
            p("#provider").select_option("claude")
            p("#phone-destination").tap()
            p('#phone-computers [data-machine=pc]').tap()
            p("#phone-folders button").filter(has_text="Studio").tap()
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
