"""Local by default. Optional SSH checks replace both providers with an in-memory Python fixture."""

import base64
import http.client
import json
import os
from pathlib import Path
import secrets
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import core
import mobile
import providers
import server_host as host
import server_worker as worker

MODELS = [dict(id="server-model", name="Server model", efforts=["medium", "high"])]
ONLINE = dict(online=True, providers=["codex", "claude"], models=MODELS, folders=["/srv"])
MESSAGE = dict(machine="server", provider="codex", model="server-model", permission="read-only",
               effort="high", text="A café menu", server_workspace="/srv")
ECHO = r"""
import json, os, sys
body = sys.stdin.buffer.read().decode()
assert body.endswith("A café menu")
assert sys.argv[-1] == '-' and '--json' in sys.argv
assert sys.argv[sys.argv.index('--model')+1]=='server-model'
assert 'model_reasoning_effort="high"' in sys.argv
assert sys.argv[sys.argv.index('--sandbox')+1]=='read-only'
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text=os.getcwd()+' OK'))))
"""


def fixture(code, *, live=False):
    # Substitute a harmless process in the actual worker. Never use an installed model in tests.
    source = Path(worker.__file__).read_text()
    start = 'args = [exe, *request["args"]]'
    assert source.count(start) == 1
    source = source.replace(start, f'args = [sys.executable, "-IBu", "-c", {code!r}, *request["args"]]')
    if live:
        return [*host.ssh_command("server", host.ServerError), "exec /usr/bin/python3 -I -B -u -c " + shlex.quote(source)]
    source = source.replace('if os.geteuid() == 0 or os.getuid() != os.geteuid():', 'if False:')
    source = source.replace('if not exe:', 'if name not in TOOLS:')
    return [sys.executable, "-IBu", "-c", source]


def invoke(path, code=ECHO, *, live=False, cancel=None, name="codex", image=None):
    with patch.object(host, "_command", return_value=fixture(code, live=live)):
        opts = dict(MESSAGE, workspace=path, request_id="server-fixture", model=MESSAGE["model"] if name=="codex" else "")
        return host.run(name, MESSAGE["text"], [], image, cancel or threading.Event(), options=opts)


class Configuration(unittest.TestCase):
    def test_accepts_only_private_explicit_destinations(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "remotes.json"
        self.assertEqual(host._load_remotes(path), {})
        entry = dict(host="server.example.invalid", user="tester", port=2222)
        config = dict(server=entry, loops_host="timers.example.invalid")
        path.write_text(json.dumps(config))
        path.chmod(0o600)
        self.assertEqual(host._load_remotes(path), config)
        link = directory / "alias"
        link.symlink_to(path)
        self.assertEqual(host._load_remotes(link), {})
        path.chmod(0o644)
        self.assertEqual(host._load_remotes(path), {})
        path.chmod(0o600)
        for bad in (dict(host="-oProxyCommand=x"), dict(host="host"), dict(user="root"),
                    dict(user="tester@other"), dict(port=True), dict(port=0), dict(port=65536),
                    dict(host="other.invalid/path"), dict(proxy="other.invalid")):
            path.write_text(json.dumps(dict(server=entry | bad)))
            self.assertEqual(host._load_remotes(path), {})
        for bad in ('{"loops_host":"a.invalid","loops_host":"b.invalid"}', '[]', '{', '{"loops_host":"a.invalid:443"}'):
            path.write_text(bad)
            self.assertEqual(host._load_remotes(path), {})

    def test_no_default_or_cross_target_fallback(self):
        with patch.object(host, "REMOTES", {"pc": {"host":"pc.example.invalid", "user":"tester"}}), \
                patch("server_host.subprocess.run") as query, patch("server_host.subprocess.Popen") as run:
            self.assertFalse(host.status()["configured"])
            with self.assertRaisesRegex(host.ServerError, "not configured"):
                host.check_folder("/srv")
            with self.assertRaisesRegex(host.ServerError, "not configured"):
                host.run("codex", "message", [], None, threading.Event())
            query.assert_not_called()
            run.assert_not_called()


class Transport(unittest.TestCase):
    def setUp(self):
        entry = {"host": "server.example.invalid", "user": "tester", "port": 2222}
        self.enterContext(patch.object(host, "REMOTES", {"server": entry}))

    def test_default_folder_comes_from_the_worker(self):
        for path in ("/home/tester/.local/share/kestir-core/workspace", "../invalid", None):
            with patch.object(host, "_query", return_value=dict(ONLINE, default_folder=path)):
                self.assertEqual(host.status().get("default_folder"), path if worker.valid_path(path) else None)

    def test_fixed_target_and_public_catalog(self):
        data = dict(ONLINE, folders=["/srv", "/", "/dev/fd", "~/private"],
                    models=[dict(MODELS[0], internal="omit"), dict(MODELS[0], id="--fake")])
        with patch("server_host.subprocess.run", return_value=subprocess.CompletedProcess([],0,json.dumps(data).encode())) as ssh:
            self.assertEqual(host.status(), dict(ONLINE, machine_label="server.example.invalid"))
            args = ssh.call_args.args[0]
            self.assertEqual((args[0],args[-2]), ("/usr/bin/ssh","server.example.invalid"))
            for opt in ("-T","-a","-x","BatchMode=yes","StrictHostKeyChecking=yes","ClearAllForwardings=yes"):
                self.assertIn(opt,args)
            self.assertEqual(json.loads(ssh.call_args.kwargs["input"]), {"action":"status"})
            self.assertEqual(args[args.index("-S")+1], "none")
            self.assertNotIn("shell", ssh.call_args.kwargs)
            self.assertEqual(args[args.index("-F")+1], "/dev/null")
            self.assertEqual(args[-6:-2], ["-p", "2222", "-l", "tester"])
            ssh.return_value.stdout=b'true'
            path="/srv/Folder and 'quotes' $()"
            self.assertTrue(host.check_folder(path))
            self.assertNotIn(path, str(ssh.call_args.args[0]))
            self.assertEqual(json.loads(ssh.call_args.kwargs["input"])["path"],path)

    def test_bad_path_offline_and_cancel_before_launch(self):
        with patch("server_host.subprocess.run", side_effect=OSError("private")) as call, patch("server_host.subprocess.Popen") as popen:
            for path in (None, 42, ".", "default", "/", "~/site", "//srv", "/srv/../etc", "/srv/./a", "/srv/~/a",
                         "/a//b", "/a\0b", "/a\nb", "/proc/self", "/sys/a", "C:/Project"):
                self.assertFalse(host.check_folder(path))
            call.assert_not_called()
            self.assertFalse(host.status()["online"])
            with self.assertRaisesRegex(host.ServerError, "reach the server"):
                host.check_folder("/srv")
            with self.assertRaisesRegex(host.ServerError, "Workspace write"):
                host.run("claude", "x", [], None, threading.Event(), options={"permission":"bypass"})
            cancel=threading.Event()
            cancel.set()
            with self.assertRaises(InterruptedError):
                host.run("codex","x",[],None,cancel)
            popen.assert_not_called()

    def test_codex_remote_excludes_local_session(self):
        local = dict(native_thread="private-thread", resume_thread="private-thread",
                     live_input=object(), guard=object(), role_history=["private-history"],
                     work_instructions="private-rules", local_agents={"private-agent": {}})
        with patch.object(host, "_invoke", return_value="ok") as run:
            host.run("codex", "hello", [], None, threading.Event(),
                     options=dict(local, machine="server", permission="read-only"))
        packet, _, options = run.call_args.args
        self.assertEqual(options["machine"], "server")
        self.assertFalse(local.keys() & options.keys())
        args = json.loads(packet)["args"]
        for flag in ("--ephemeral", "--ignore-user-config", "features.hooks=false", "--sandbox", "read-only"):
            self.assertIn(flag, args)
        self.assertNotIn("resume", args)
        self.assertNotIn(b"private-", packet)

    def test_default_workspace_keeps_restrictions_and_does_not_duplicate_hook_config(self):
        opts = dict(permission="read-only", workspace="default",
                    work_instructions="Review only", native_thread="private-thread")
        with patch.object(host, "_invoke", return_value="ok") as run:
            host.run("codex", "hello", [], None, threading.Event(), options=opts)
        args = json.loads(run.call_args.args[0])["args"]
        self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
        self.assertEqual(args.count("features.hooks=false"), 1)
        self.assertIn("features.shell_tool=false", args)
        self.assertIn("features.unified_exec=false", args)
        self.assertNotIn("private-thread", args)

    def test_request_body_and_args_are_separate(self):
        with patch.object(host,"_invoke",return_value="ok") as run:
            opts=dict(MESSAGE, workspace="/srv/name $()", permission="bypass")
            self.assertEqual(host.run("codex","x",[("first","reply")],b"png",threading.Event(),options=opts),"ok")
            payload=json.loads(run.call_args.args[0])
            self.assertEqual(payload["workspace"],opts["workspace"])
            self.assertNotIn(payload["workspace"],payload["args"])
            self.assertIn("--dangerously-bypass-approvals-and-sandbox",payload["args"])
            self.assertEqual(base64.b64decode(payload["body"]), b"x")
            self.assertEqual(base64.b64decode(payload["png"]),b"png")

    def test_real_worker_with_local_provider_substitute(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            path=root / "café $() 'a'"
            path.mkdir()
            self.assertEqual(invoke(str(path)),str(path)+" OK")
            (root/"link").symlink_to(path)
            for bad in (root/"link",root/"missing"):
                with self.assertRaisesRegex(host.ServerError,"folder"):
                    invoke(str(bad))
            self.assertFalse((root/"missing").exists())
            png_fixture = """import sys
from pathlib import Path
assert Path(sys.argv[sys.argv.index('--image')+1]).read_bytes()==b'picture'
""" + ECHO
            self.assertEqual(invoke(str(path),png_fixture,image=b"picture"),str(path)+" OK")
            claude_fixture = """import base64, json, sys
r=json.load(sys.stdin)
assert base64.b64decode(r['message']['content'][1]['source']['data'])==b'picture'
assert 'dontAsk' in sys.argv and 'Read,Grep,Glob' in sys.argv
print(json.dumps(dict(type='result',subtype='success',result='Claude OK')))"""
            self.assertEqual(invoke(str(path),claude_fixture,name="claude",image=b"picture"),"Claude OK")

    def test_terminal_failure_is_sanitized(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(providers.ProviderError) as err:
                invoke(str(Path(d).resolve()),"raise ValueError('private')")
            self.assertNotIn("private",str(err.exception))

    def test_stop_local_worker(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            stop=threading.Event()
            code="""import json, signal, time, pathlib
def finish(*a):
    pathlib.Path('stopped').touch()
    raise SystemExit()
signal.signal(signal.SIGTERM, finish)
print(json.dumps({'type':'item.started'}),flush=True)
time.sleep(20)"""
            with patch("providers.progress",side_effect=lambda *_:stop.set()), self.assertRaises(InterruptedError):
                invoke(str(root),code,cancel=stop)
            for _ in range(40):
                if (root/"stopped").exists():
                    break
                time.sleep(.05)
            self.assertTrue((root/"stopped").exists())


class Routing(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(providers,"codex_models",return_value=[dict(MODELS[0],id="mac-model")]))

    def test_offline_model_and_permission_rejected_before_commit(self):
        chat=core.Chat(self.home,core.native_provider)
        self.addCleanup(chat.close)
        body=dict(MESSAGE,request_id="bad")
        with patch("server_host.run") as run, patch("pc.run") as pc, patch("providers._invoke") as mac:
            with self.assertRaisesRegex(core.Problem,"offline"):
                chat.submit(body)
            chat.server_info=ONLINE
            for extra in (dict(provider="claude",model="",permission="bypass"), dict(model="mac-model"),
                          dict(model="--fake"), dict(effort="ultra"), dict(machine="unknown"), dict(server_workspace="/")):
                with self.assertRaises(core.Problem):
                    chat.submit(body|extra)
            chat.server_info=dict(ONLINE,models=[])
            with self.assertRaises(core.Problem):
                chat.submit(body|dict(model="mac-model"))
            self.assertFalse(chat.list_chats()["chats"])
            run.assert_not_called()
            mac.assert_not_called()
            pc.assert_not_called()

    def test_queue_snapshot_and_history_after_switch(self):
        chat=core.Chat(self.home,core.native_provider)
        started,release=threading.Event(),threading.Event()
        def fake(*args, **kwargs):
            started.set()
            release.wait(5)
            return "OK"
        try:
            chat.server_info=ONLINE
            with patch("server_host.run",side_effect=fake) as run,patch("pc.run") as pc,patch("providers._invoke") as mac:
                body=dict(MESSAGE,request_id="one",pc_workspace="C:/Folder")
                cid=chat.submit(body)["chat_id"]
                self.assertTrue(started.wait(2))
                two=dict(body,chat_id=cid,request_id="two",server_workspace="/opt",effort="medium")
                chat.submit(two)
                chat.submit(two)
                chat.edit(cid,dict(machine="mac",model="mac-model"))
                self.assertEqual(chat.detail(cid)["active_machine"],"server")
                self.assertEqual(chat.detail(cid)["active_workspace"],"/srv")
                self.assertNotIn("active_workspace", mobile.mobile_chat(chat.detail(cid)))
                release.set()
                with chat.lock:
                    self.assertTrue(chat.lock.wait_for(lambda:not chat.busy(),timeout=3))
                self.assertEqual([x.kwargs["options"]["workspace"] for x in run.call_args_list],["/srv","/opt"])
                self.assertNotIn("pc_workspace",run.call_args.kwargs["options"])
                self.assertEqual(run.call_args.args[2],[])  # A different server folder has no inherited history.
                self.assertEqual(chat.detail(cid)["machine"],"mac")
                pc.assert_not_called()
                mac.assert_not_called()
        finally:
            release.set()
            chat.close()

    def test_migration_restart_branch_and_phone(self):
        with sqlite3.connect(self.home/"chat.sqlite3") as db:
            db.execute("CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT,provider TEXT,updated_at INTEGER)")
            db.execute("INSERT INTO chats VALUES ('old','old','codex',1)")
        chat=core.Chat(self.home,lambda *a: "OK")
        try:
            self.assertEqual(chat.detail("old")["server_workspace"],"default")
            chat.save_draft(dict(MESSAGE,draft_id="draft"))
            chat.server_info=ONLINE
            chat.edit("old",{k:v for k,v in MESSAGE.items() if k not in ("provider","text")})
        finally:
            chat.close()
        chat=core.Chat(self.home,lambda *a:"OK")
        self.addCleanup(chat.close)
        for row in (chat.detail("old"),chat.branch(dict(chat_id="old")),chat.drafts()["drafts"][0]):
            self.assertEqual((row["server_workspace"],row["machine"]),("/srv","server"))
        phone=mobile.mobile_chat(chat.detail("old"))
        self.assertTrue(phone["phone_locked"])
        self.assertNotIn("server_workspace",phone)
        for path,body in (("/api/server",None),("/api/server-folder",dict(path="/srv")),
                          ("/api/messages",dict(chat_id="old",text="Hello",provider="codex",request_id="phone"))):
            with self.assertRaises(core.Problem):
                mobile.chat_route(chat,path,body)

    def test_desktop_api_cache_and_folder(self):
        key=secrets.token_hex(32)
        with core.make_server(state_dir=self.home,port=0,capability=key) as srv:
            thread=threading.Thread(target=srv.serve_forever,args=(.05,),daemon=True)
            thread.start()
            def call(path, cap=key, body=None):
                con=http.client.HTTPConnection("127.0.0.1",srv.server_port,timeout=3)
                headers={"Cookie":"kestir="+cap,"X-Kestir":"1","Content-Type":"application/json",
                         "Origin":"http://127.0.0.1:"+str(srv.server_port)}
                con.request("GET" if body is None else "POST",path,None if body is None else json.dumps(body),headers)
                r=con.getresponse()
                result=r.status,json.loads(r.read())
                con.close()
                return result
            try:
                with patch("server_host.status",return_value=ONLINE) as check,patch("server_host.check_folder",return_value=True) as folder:
                    self.assertEqual(call("/api/server","bad")[0],403)
                    self.assertEqual(call("/api/server-folder","bad",dict(path="/srv"))[0],403)
                    folder.assert_not_called()
                    check.assert_not_called()
                    for _ in range(2):
                        self.assertEqual(call("/api/server"),(200,ONLINE))
                    check.assert_called_once()
                    self.assertEqual(call("/api/server-folder",body=dict(path="/srv")),(200,dict(path="/srv")))
                    folder.assert_called_once_with("/srv")
            finally:
                srv.shutdown()
                thread.join()


@unittest.skipUnless(os.environ.get("KESTIR_SERVER_SMOKE")=="1","opt-in SSH without model calls")
class ServerSmoke(unittest.TestCase):
    def test_status_and_synthetic_request(self):
        data=host.status()
        self.assertTrue(data["online"])
        self.assertTrue(data["providers"])
        self.assertTrue(host.check_folder("/srv"))
        self.assertEqual(invoke("/srv",live=True),"/srv OK")
        with self.assertRaisesRegex(host.ServerError,"folder"):
            invoke("/srv/missing-kestir-fixture-51687",live=True)

    def test_stop(self):
        seen=[]
        cancel=threading.Event()
        code="""import json, os, time
print(json.dumps(dict(type='item.started', pid=os.getpid())), flush=True)
time.sleep(45)"""
        def stop(options,event):
            seen.append(int(event["pid"]))
            cancel.set()
        with patch("providers.progress",side_effect=stop), self.assertRaises(InterruptedError):
            invoke("/srv",code,live=True,cancel=cancel)
        self.assertEqual(len(seen),1)
        check="import json,os,sys; print('false' if os.path.exists('/proc/'+str(json.load(sys.stdin)['pid'])) else 'true')"
        cmd=[*host.ssh_command("server", host.ServerError),"/usr/bin/python3 -IB -c "+shlex.quote(check)]
        with patch.object(host,"_command",return_value=cmd):
            self.assertTrue(host._query(pid=seen[0]))


if __name__=="__main__":
    unittest.main()
