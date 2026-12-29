"""Model and speed controls with synthetic catalogs, temporary stores and no live inference."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import expect

import core
import extensions
import providers
import test_browser as browser

GPT = [
    dict(id="gpt-example", name="GPT Example", efforts=["medium", "high", "ultra"], speeds=["standard", "fast"]),
    dict(id="gpt-sol", name="GPT Sol", efforts=["low", "medium", "ultra"], speeds=["standard", "fast", "ultrafast"]),
    dict(id="gpt-base", name="GPT Basic", efforts=["medium"]),
]
CLAUDE = [
    dict(id="claude-opus-5-5", name="Opus 5.5", efforts=["medium", "high", "max"]),
    dict(id="claude-sonnet-5-5", name="Sonnet 5.5", efforts=["low", "medium", "high"]),
    dict(id="claude-haiku-4-5", name="Haiku 4.5", efforts=[]),
]


class Catalog(unittest.TestCase):
    def test_full_context(self):
        for maximum in (872000,1000000,200000):
            row=dict(context_window=120000,max_context_window=maximum,effective_context_window_percent=95)
            self.assertEqual(providers.model_details(row)["context"],maximum)
        self.assertEqual(providers.model_details(dict(max_context_window=False,context_window=200000))["context"],200000)

    def test_tiers_and_cli_arguments(self):
        for row in ({"service_tiers":[{"id":"priority"}, {"id":"ultrafast"}, {"id":"unknown"}]},
                    {"additional_speed_tiers":["ultrafast","fast"]}):
            self.assertEqual(providers.speed_options(row), {"speeds":["standard","fast","ultrafast"]})
        self.assertEqual(providers.speed_options({"service_tiers":[None, {"id":"unknown"}]}), {})
        for speed, tier in (("fast","priority"), ("ultrafast","ultrafast"), ("standard",None)):
            opts = dict(model="gpt-sol", speed=speed, effort="ultra")
            args, payload = providers.provider_request("codex","Hello",[],None,opts)
            self.assertEqual([x for x in args if x.startswith("service_tier=")],
                             [f'service_tier="{tier}"'] if tier else [])
            self.assertIn('model_reasoning_effort="ultra"', args)
        opts = dict(model="claude-opus-5-5", effort="max")
        args, data = providers.provider_request("claude","Next",[("Q","A")],None,opts)
        self.assertEqual(args[args.index("--model")+1], opts["model"])
        self.assertEqual(args[args.index("--effort")+1], "max")
        self.assertEqual(json.loads(data)["message"]["content"], [{"type":"text","text":"Next"}])
        for invalid in (dict(model="gpt-sol"),dict(model="--danger"),dict(speed="fast"),dict(effort="ultra")):
            with self.assertRaises(ValueError):
                providers.provider_request("claude","hey",[],None,opts | invalid)
        args, _ = providers.provider_request("claude","Hi",[],None,dict(model="claude-haiku-4-5", effort="auto"))
        self.assertNotIn("--effort", args)

    def test_active_catalog_is_scoped_and_filtered(self):
        self.enterContext(patch.object(providers, "cli_aliases", return_value={}))
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        folder = home / ".claude/cache/model-catalog"
        folder.mkdir(parents=True)
        org = "00000000-0000-0000-0000-000000000001"
        (home/".claude.json").write_text(json.dumps({"oauthAccount":{"organizationUuid":org}}))
        item = dict(id="claude-sample", name="Sample", section="main", private="unused",
                    runtime=dict(effort_levels=["low","ultra","max"]))
        def document(items):
            return json.dumps(dict(catalog=dict(surface="cc",config=dict(models=items))))
        active = folder/(org+"-test-cc.json")
        active.write_text(document([item, dict(item,section="hidden"),dict(item,id="--oops")]))
        (folder/("1"*36+"-other-cc.json")).write_text(document([dict(item, name="Wrong")]))
        self.assertEqual(providers.claude_models(),[dict(id="claude-sample",name="Sample",efforts=["low","max"])])
        active.write_text("invalid")
        self.assertEqual(providers.claude_models(), providers.claude_aliases())

    def write_catalog(self, models, targets):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        folder = home / ".claude/cache/model-catalog"
        folder.mkdir(parents=True)
        org = "00000000-0000-0000-0000-000000000001"
        (home/".claude.json").write_text(json.dumps({"oauthAccount":{"organizationUuid":org}}))
        (folder/(org+"-test-cc.json")).write_text(json.dumps(dict(catalog=dict(surface="cc",
            config=dict(models=models, provider_alias_targets=targets)))))

    def test_catalog_aliases_become_named_rows(self):
        new = dict(id="claude-opus-9", name="Opus 9", short_name="Opus", section="main",
                   runtime=dict(effort_levels=["high"], context_window=1000000, capabilities=["mm_pdf"]))
        old = dict(new, id="claude-opus-8", name="Opus 8", section="overflow")
        targets = dict(opus=dict(default="claude-opus-9"), fable=dict(default="claude-missing"), other=dict(default="claude-opus-8"))
        self.write_catalog([new, old], targets)
        self.enterContext(patch.object(providers, "cli_aliases", return_value={}))
        latest = dict(id="opus", name="Opus 9", efforts=["high"], context=1000000, features=["mm_pdf"], resolved="claude-opus-9")
        rows = providers.claude_models()
        self.assertEqual([m["id"] for m in rows], ["opus","claude-opus-9","claude-opus-8"])
        self.assertEqual(rows[0], latest)
        self.assertTrue(rows[1]["shadowed"])
        self.assertNotIn("shadowed", rows[2])
        remote = {k: v for k, v in latest.items() if k != "resolved"} | dict(name="Opus · latest")
        self.assertEqual(providers.claude_aliases(), [remote])
        args, _ = providers.provider_request("claude","Hi",[],None,dict(model="fable"))
        self.assertEqual(args[args.index("--model")+1], "fable")
        with self.assertRaises(ValueError):
            providers.provider_request("codex","Hi",[],None,dict(model="fable"))

    def test_local_cli_names_a_version_missing_from_the_catalog(self):
        old = dict(id="claude-opus-9", name="Opus 9", short_name="Opus", section="main",
                   runtime=dict(effort_levels=["high"], context_window=1000000))
        self.write_catalog([old], dict(opus=dict(default="claude-opus-9")))
        reading = dict(opus=dict(model="claude-opus-9-1", name="Opus 9.1", efforts=["low","high","max"]))
        self.enterContext(patch.object(providers, "cli_aliases", return_value=reading))
        rows = providers.claude_models()
        self.assertEqual([(m["id"], m["name"], m.get("shadowed")) for m in rows],
                         [("opus","Opus 9.1",None), ("claude-opus-9","Opus 9",None)])
        self.assertEqual((rows[0]["context"], rows[0]["efforts"], rows[0]["resolved"]),
                         (1000000, ["low","high","max"], "claude-opus-9-1"))

    def test_cli_reading_parses_initialize_and_is_cached(self):
        models = [dict(value="default", resolvedModel="claude-opus-9-1", description="Opus 9.1 · Default"),
                  dict(value="opus", resolvedModel="claude-opus-9-1", description="Opus 9.1 · For work",
                       supportedEffortLevels=["low","high","ultra"]),
                  dict(value="haiku", resolvedModel="claude-haiku-9-20990101", description="Haiku 9 · Fast"),
                  dict(value="sonnet", resolvedModel="--bad", description="Sonnet 9 · No")]
        lines = [b"not json", json.dumps(dict(type="system")).encode(),
                 json.dumps(dict(type="control_response", response=dict(request_id="kestir-models",
                     subtype="success", response=dict(models=models)))).encode()]
        done = unittest.mock.Mock(stdout=b"\n".join(lines))
        cli = Path(self.enterContext(tempfile.TemporaryDirectory())) / "claude"
        cli.write_text("")
        self.enterContext(patch.object(providers, "cli_command", return_value=[str(cli)]))
        self.enterContext(patch.dict(providers._alias_cache, clear=True))
        with patch.object(providers.subprocess, "run", return_value=done) as run:
            first = providers.cli_aliases()
            self.assertIs(providers.cli_aliases(), first)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["request"], {"subtype":"initialize"})
        self.assertEqual(first, dict(opus=dict(model="claude-opus-9-1", name="Opus 9.1", efforts=["low","high"]),
                                     haiku=dict(model="claude-haiku-9-20990101", name="Haiku 9", efforts=[])))
        cli.write_text("updated CLI")
        with patch.object(providers.subprocess, "run", side_effect=providers.subprocess.TimeoutExpired("claude", 15)):
            self.assertEqual(providers.cli_aliases(), {})

    def test_pre_switch_history_keeps_its_identity_and_counts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        chat = core.Chat(root, lambda *args: "test")
        self.addCleanup(chat.close)
        chat.claude_models = CLAUDE
        with chat.lock, chat.db as db:
            db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('old','Old','codex',1)")
            db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                          VALUES ('past','old',randomblob(32),'Hello',0,1,'done','OK')""")
        chat.edit("old", dict(provider="claude",model="claude-sonnet-5-5"))
        self.assertEqual(chat.detail("old")["messages"][0]["provider"], "codex")
        self.assertEqual(extensions.activity(chat)["stats"]["codex"],1)
        chat.submit(dict(request_id="next",chat_id="old",text="Next",provider="claude"))
        with chat.lock:
            self.assertTrue(chat.lock.wait_for(lambda:not chat.busy(),timeout=3))
        chat.edit("old", dict(provider="codex"))
        self.assertEqual(chat.detail("old",1)["messages"][0]["provider"], "claude")
        self.assertEqual(chat.detail("old",1,"next")["messages"][0]["provider"], "codex")
        stats = extensions.activity(chat)["stats"]
        self.assertEqual((stats["codex"],stats["claude"]), (1,1))


class SwitchUI(unittest.TestCase):
    setUpClass = classmethod(browser.BrowserTest.setUpClass.__func__)
    provider = browser.BrowserTest.provider
    site = browser.BrowserTest.site
    guard_view = browser.BrowserTest.guard_view

    def setUp(self):
        browser.BrowserTest.setUp(self)
        self.enterContext(patch.object(providers, "codex_models", return_value=GPT))
        self.enterContext(patch.object(providers, "claude_models", return_value=CLAUDE))

    def test_alias_rows_use_real_names_and_hide_their_pinned_twin(self):
        rows = [dict(id="opus", name="Opus 9.1", efforts=["high"], context=1000000, resolved="claude-opus-9-1"),
                dict(id="fable", name="Fable 9", efforts=["high"], resolved="claude-fable-9"),
                dict(id="claude-opus-9", name="Opus 9", efforts=["high"]),
                dict(id="claude-fable-9", name="Fable 9", efforts=["high"], shadowed=True)]
        self.enterContext(patch.object(providers, "claude_models", return_value=rows))
        with self.site(self.playwright.chromium,1250,830) as (p,server):
            q=p.locator
            q("#provider").select_option("claude")
            self.assertEqual(q("#model option").all_text_contents(), ["Agent default","Opus 9.1","Fable 9","Opus 9"])
            p.evaluate("""() => { const s=document.querySelector('#model'); s.add(new Option('x','claude-fable-9')); }""")
            q("#model").select_option("claude-fable-9")
            q("#message").fill("Pinned twin")
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            self.assertEqual(self.calls[-1][4]["model"], "claude-fable-9")
            expect(q("#model")).to_have_value("claude-fable-9")
            self.assertEqual(q("#model option").all_text_contents().count("Fable 9"), 2)

    def test_agent_defaults_and_manual_override(self):
        def row(key):
            return dict(id=key, name=key, efforts=["low","medium","high"])
        models=[row("gpt-6.9-example"),row("gpt-6.10-example"),row("gpt-6.10-small")]
        self.enterContext(patch.object(providers, "codex_models", return_value=models))
        self.enterContext(patch.object(providers, "claude_models", return_value=list(reversed(CLAUDE))))
        with self.site(self.playwright.chromium,1250,830) as (p,server):
            q=p.locator
            expect(q("#model")).to_have_value("")
            expect(q("#effort")).to_have_value("default")
            for key in ("model","effort"):
                self.assertIn("Agent default", q("#"+key+" option").all_text_contents())
            q("#provider").select_option("claude")
            expect(q("#model")).to_have_value("")
            expect(q("#effort")).to_have_value("default")
            q("#message").fill("Check the selected model")
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            self.assertEqual((self.calls[-1][4]["model"],self.calls[-1][4]["effort"]),("","default"))
            q("#provider").select_option("codex")
            q("#model").select_option(models[0]["id"])
            q("#effort").select_option("low")
            q("#message").fill("Keep my selection")
            q("#send").click()
            expect(q(".reply")).to_have_count(2)
            self.assertEqual((self.calls[-1][4]["model"],self.calls[-1][4]["effort"]),(models[0]["id"],"low"))
            cid=p.evaluate("kestir.active")
            p.reload()
            p.evaluate("id=>kestir.openChat(id)",cid)
            expect(q("#model")).to_have_value(models[0]["id"])
            expect(q("#effort")).to_have_value("low")

    def test_switch_existing_chat_and_restore(self):
        with self.site(self.playwright.webkit,1380,860) as (p,server):
            q=p.locator
            q("#model").select_option("gpt-example")
            expect(q("#speed-face")).to_have_text("Standard")
            q("#speed").click()
            expect(q("#speed-menu button")).to_have_count(2)
            q("#speed-menu [aria-label=Fast]").click()
            q("#effort").select_option("ultra")
            q("#message").fill("First")
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            cid=p.evaluate("kestir.active")
            q("#message").fill("Continue with this")
            q("#file").set_input_files(dict(name="test.png",mimeType="image/png",buffer=browser.PNG))
            expect(q(".shot")).to_have_count(1)
            q("#provider").click()
            expect(q("#provider-menu")).to_contain_text("ChatGPT")
            q("#provider-menu [aria-label=Claude]").click()
            expect(q("#model-face")).to_have_text("Agent default")
            expect(q("#speed-trigger")).to_be_hidden()
            q("#model").click()
            q("#model-menu [aria-label='Sonnet 5.5']").click()
            q("#effort").select_option("high")
            expect(q("#message")).to_have_value("Continue with this")
            expect(q(".shot")).to_have_count(1)
            q("#send").click()
            expect(q(".reply")).to_have_count(2)
            self.assertEqual(p.evaluate("kestir.active"),cid)
            self.assertEqual(len(server.chat.list_chats()["chats"]),1)
            self.assertEqual(self.calls[1][0],"claude")
            self.assertEqual(self.calls[1][2], [])  # Native sessions do not replay another provider.
            self.assertEqual(self.calls[1][3],browser.PNG)
            self.assertEqual(self.calls[1][4]["model"],"claude-sonnet-5-5")
            q("#provider").select_option("codex")
            expect(q("#speed-face")).to_have_text("Fast")
            expect(q("#effort-face")).to_have_text("Ultra")
            q("#model").select_option("gpt-sol")
            q("#speed").select_option("ultrafast")
            p.evaluate("kestir.flushDrafts()")
            p.reload()
            p.evaluate("cid=>kestir.openChat(cid)",cid)
            expect(q("#speed-face")).to_have_text("Ultrafast")
            expect(q("#model-face")).to_have_text("GPT Sol")
            expect(q(".turn-model")).to_have_text(["GPT Example · Ultra · Fast", "Sonnet 5.5 · High"])
            expect(q(".turn").first).to_have_attribute("data-provider","codex")
            expect(q(".turn").last).to_have_attribute("data-provider","claude")
            q("#model").select_option("gpt-base")
            expect(q("#effort-face")).to_have_text("Agent default")
            expect(q("#speed")).to_be_disabled()
            expect(q("#speed-face")).to_have_text("Standard")
            q("#provider").select_option("claude")
            q("#model").select_option("claude-haiku-4-5")
            expect(q("#effort-trigger")).to_be_hidden()
            q("#message").fill("Last")
            q("#send").click()
            expect(q(".reply")).to_have_count(3)
            self.assertEqual(self.calls[-1][4]["effort"],"default")
            self.guard_view(p)

    def test_existing_mac_chat_keeps_permission_between_agents(self):
        with self.site(self.playwright.chromium, 1250, 830) as (p, server):
            q = p.locator
            expect(q("#permission")).to_have_value("read-only")
            q("#permission").select_option("bypass")
            q("#message").fill("Start")
            q("#send").click()
            expect(q(".reply")).to_have_count(1)
            cid = p.evaluate("kestir.active")
            for number, (agent, mode) in enumerate((
                    ("claude", "bypass"), ("codex", "bypass"), ("claude", "bypass"),
                    ("codex", "read-only"), ("claude", "workspace-write")), 2):
                if mode != "bypass":
                    q("#permission").select_option(mode)
                q("#provider").select_option(agent)
                expect(q("#permission")).to_have_value(mode)
                q("#message").fill(f"Switch {number}")
                q("#send").click()
                expect(q(".reply")).to_have_count(number)
                self.assertEqual((self.calls[-1][0], self.calls[-1][4]["permission"]), (agent, mode))
                self.assertEqual(p.evaluate("kestir.active"), cid)
                self.assertEqual(server.chat.detail(cid)["permission"], mode)
            p.reload()
            p.evaluate("id=>kestir.openChat(id)", cid)
            expect(q("#permission")).to_have_value("workspace-write")
            # A new chat keeps the Read-only default when the agent changes.
            q("#new-chat").click()
            q("#permission").select_option("bypass")
            q("#provider").select_option("claude")
            expect(q("#permission")).to_have_value("read-only")

    def test_running_and_queued_keep_original_model(self):
        with self.site(self.playwright.chromium,1250,830) as (p,server):
            q=p.locator
            q("#model").select_option("gpt-example")
            q("#speed").select_option("fast")
            q("#message").fill(browser.PROMPT)
            q("#send").click()
            expect(q("#status")).to_contain_text("GPT Example · Fast")
            q("#provider").select_option("claude")
            q("#model").select_option("claude-sonnet-5-5")
            q("#message").fill("Second")
            q("#send").click()
            expect(q(".queue-model")).to_contain_text("Sonnet 5.5")
            q("#provider").select_option("codex")
            q("#model").select_option("gpt-sol")
            q("#speed").select_option("ultrafast")
            expect(q("#status")).to_contain_text("GPT Example · Fast")
            p.evaluate("kestir.flushDrafts()")
            q("#stop").click()
            expect(q(".reply")).to_have_count(1)
            self.assertEqual([c[0] for c in self.calls],["codex","claude"])
            self.assertEqual(self.calls[-1][4]["model"],"claude-sonnet-5-5")
            self.assertEqual(self.calls[-1][4]["speed"],"standard")
            self.assertEqual(self.calls[-1][2], [])  # Interrupted prompts stay on the original thread.
            self.assertEqual(server.chat.list_chats()["chats"][0]["speed"],"ultrafast")

    def test_draft_and_narrow_composer(self):
        with self.site(self.playwright.webkit,390,780) as (p,server):
            q=p.locator
            q("#model").select_option("gpt-sol")
            q("#speed").select_option("ultrafast")
            q("#message").fill("Unsent")
            p.evaluate("kestir.flushDrafts()")
            p.evaluate("sessionStorage.clear()")
            p.reload()
            expect(q("#message")).to_have_value("Unsent")
            expect(q("#speed")).to_have_value("ultrafast")
            for width in (320,390,530,600,770,980,1100,1440):
                p.set_viewport_size(dict(width=width,height=760))
                self.guard_view(p)
                for name in ("provider","speed","model","effort"):
                    label=q("#"+name+"-face span")
                    if name in ("provider", "speed") and label.is_hidden():
                        expect(q("#"+name+"-face svg:not(.choice-arrow)")).to_be_visible()
                        expect(q("#"+name+"-trigger")).to_be_visible()
                        continue
                    self.assertTrue(label.evaluate("el=>el.clientWidth>0 && el.scrollWidth<=el.clientWidth+1"),
                                    (name,width))
            self.assertFalse(self.calls)
