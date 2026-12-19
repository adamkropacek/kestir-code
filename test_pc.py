"""Offline by default. PC probes use local status checks and in-memory fixtures only."""

import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import core
import events
import pc
import providers


class PC(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("server_host.REMOTES", {"pc": {"host": "pc.example.invalid", "user": "tester"}}))

    def test_unconfigured_never_launches_ssh(self):
        with patch("server_host.REMOTES", {}), patch("pc.subprocess.run") as query, patch("pc.subprocess.Popen") as run:
            self.assertFalse(pc.status()["configured"])
            with self.assertRaisesRegex(pc.PCError, "not configured"):
                pc.check_folder("C:/Workspace")
            with self.assertRaisesRegex(pc.PCError, "not configured"):
                pc.run("codex", "message", [], None, threading.Event())
            query.assert_not_called()
            run.assert_not_called()

    def test_windows_paths(self):
        for path in (r"C:\A", "d:/Folder with spaces/café/", r"E:\a & b\[example]"):
            self.assertTrue(pc.valid_path(path), path)
        for path in ("", "default", None, 0, "C:", "C:/", "/", "C:relative", r"\\server\share",
                     r"\\?\C:\Files", r"\\.\Device", "/Users/test", "C:/a/../b", "C:/a/./b", "C://a",
                     "C:/bad:stream", "C:/a\x00b", "C:/a\nb", "C:/a.", "C:/a /b", "C:/aux.txt", "C:/CON",
                     "C:/a/COM1", "C:/wild*card", 'C:/"quoted"', "C:/a|b"):
            self.assertFalse(pc.valid_path(path), repr(path))

    def test_status_and_fixed_transport(self):
        row = dict(id="codex-123", name="Name", efforts=["invalid", "xhigh", "medium"], private="ignore")
        data = dict(providers=["unknown", "claude", "codex"], folders=["C:/Folder", "//server/share"],
                    models=[row, dict(row, id="--fake"), dict(row, efforts=[None])], unrelated="ignore")
        with patch("pc.subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(data).encode())) as call:
            self.assertEqual(pc.status(), dict(online=True, providers=["codex", "claude"], folders=["C:/Folder"],
                models=[dict(id="codex-123", name="Name", efforts=["medium", "xhigh"])]))
            command = call.call_args.args[0]
            self.assertEqual(command[0], "/usr/bin/ssh")
            self.assertEqual(command[-2], "pc.example.invalid")
            for flag in ("-a", "-x", "-T", "StrictHostKeyChecking=yes", "BatchMode=yes",
                         "ClearAllForwardings=yes", "-F", "/dev/null", "-l", "tester"):
                self.assertIn(flag, command)
            self.assertLessEqual(call.call_args.kwargs["timeout"], 10)
            self.assertFalse(call.call_args.kwargs.get("shell"))
            self.assertEqual(call.call_args.kwargs["input"], b"")
        for script in (pc._RUN, pc._STOP, pc._PULSE, pc._STATUS, pc._CHECK):
            self.assertLess(len(pc._command(script)[-1]), 8000)
        self.assertNotIn("KESTIR_DEADLINE", pc._RUN)
        self.assertNotIn("__MAX_SECONDS__", pc._RUN)
        self.assertIn(f"$now - $last -ge {pc._LINK_TIMEOUT}", pc._RUN)

    def test_offline(self):
        with patch("pc.subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 1)) as call:
            self.assertFalse(pc.check_folder("//server/share"))
            call.assert_not_called()
            self.assertEqual(pc.status(), dict(online=False, providers=[], models=[], folders=[]))
            with self.assertRaisesRegex(pc.PCError, "SSH"):
                pc.check_folder("C:/Workspace")
        with patch("pc.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"broken")):
            self.assertFalse(pc.status()["online"])

    def test_only_status_retries_after_transient_disconnect(self):
        state = dict(providers=["claude"], claude_signed_in=True)
        with patch("pc._query", side_effect=[pc.PCError("offline"), state]) as query:
            self.assertTrue(pc.status()["claude_signed_in"])
            self.assertEqual([x.args[0] for x in query.call_args_list], [pc._STATUS, pc._STATUS])
            self.assertLessEqual(query.call_args.kwargs["timeout"], 5)
        with patch("pc._query", return_value=dict(state, claude_signed_in=False)) as query:
            self.assertFalse(pc.status()["claude_signed_in"])
            query.assert_called_once()
        with patch("pc._invoke", side_effect=pc.PCError("offline")) as run, self.assertRaises(pc.PCError):
            pc.run("claude", "once", [], None, threading.Event())
        run.assert_called_once()

    def test_folder_is_input_only(self):
        path = r"C:\café & project (a)"
        with patch("pc.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"true\r\n")) as call:
            self.assertTrue(pc.check_folder(path))
            self.assertEqual(json.loads(call.call_args.kwargs["input"]), {"directory":path})
            self.assertNotIn(path, str(call.call_args.args))
            self.assertNotIn("CreateDirectory(", pc._CHECK[len(pc._COMMON):])
        with patch("pc._query", return_value=False):
            self.assertFalse(pc.check_folder(path))

    def test_reject_bad_options_before_connection(self):
        with patch("pc.subprocess.Popen") as popen:
            for opts in (dict(workspace="/tmp"), dict(model='bad " --opt'), dict(effort="weird"),
                         dict(permission="wrong"), dict(workspace=r"\\server\share")):
                with self.assertRaises((ValueError, pc.PCError)):
                    pc.run("codex", "input", [], None, threading.Event(), options=opts)
            stopped = threading.Event()
            stopped.set()
            with self.assertRaises(InterruptedError):
                pc.run("claude", "input", [], None, stopped)
            popen.assert_not_called()

    def test_codex_remote_excludes_local_session(self):
        local = dict(native_thread="private-thread", resume_thread="private-thread",
                     live_input=object(), guard=object(), role_history=["private-history"],
                     work_instructions="private-rules", local_agents={"private-agent": {}})
        with patch.object(pc, "_invoke", return_value="ok") as run:
            pc.run("codex", "hello", [], None, threading.Event(),
                     options=dict(local, machine="mac", permission="read-only"))
        packet, _, options = run.call_args.args
        self.assertEqual(options["machine"], "pc")
        self.assertFalse(local.keys() & options.keys())
        args = json.loads(packet.splitlines()[0])["args"]
        for flag in ("--ephemeral", "--ignore-user-config", "features.hooks=false", "--sandbox", "read-only"):
            self.assertIn(flag, args)
        self.assertNotIn("resume", args)
        self.assertNotIn(b"private-", packet)

    def test_codex_request(self):
        opts = dict(permission="workspace-write", effort="high", model="codex-123",
                    request_id="pc-test", workspace=r"C:\test & café (1)")
        with patch("pc._invoke", return_value="  OK\n") as invoke:
            result = pc.run("codex", "résumé\n$() & END", [("a", "b")], b"pic", threading.Event(), options=opts)
            self.assertEqual(result, "OK")
            head, body, png, end = invoke.call_args.args[0].splitlines()
            self.assertEqual(end, b"END")
            self.assertEqual(base64.b64decode(png), b"pic")
            self.assertIn('{"role": "user", "content": "a"}', base64.b64decode(body).decode())
            self.assertIn('{"role": "assistant", "content": "b"}', base64.b64decode(body).decode())
            self.assertTrue(base64.b64decode(body).decode().endswith("résumé\n$() & END"))
            header = json.loads(head)
            self.assertEqual(header["workspace"], opts["workspace"])
            self.assertEqual(header["provider"], "codex")
            self.assertIn("--model codex-123", header["args"])
            self.assertIn("--sandbox workspace-write", header["args"])
            self.assertIn("model_reasoning_effort=", header["args"])
            self.assertIn("--json", header["args"])
            self.assertNotIn("café", header["args"])
            self.assertNotIn("résumé", header["args"])
            self.assertNotIn("bypass", header["args"])
            pc.run("codex", "hello", [], None, threading.Event())
            self.assertIn("features.shell_tool=false", json.loads(invoke.call_args.args[0].splitlines()[0])["args"])
            pc.run("codex", "hello", [], None, threading.Event(), options=dict(permission="bypass"))
            self.assertIn("--dangerously-bypass-approvals-and-sandbox",
                          json.loads(invoke.call_args.args[0].splitlines()[0])["args"])

    def test_claude_request(self):
        opts = dict(permission="read-only", request_id="pc-claude")
        with patch("pc._invoke", return_value='{"type":"result","subtype":"success","result":"Text"}') as invoke:
            result = pc.run("claude", "résumé", [], b"picture", threading.Event(), options=opts)
            self.assertEqual(result, "Text")
            head, body, png, end = invoke.call_args.args[0].splitlines()
            self.assertEqual((end, png), (b"END", b""))
            header = json.loads(head)
            self.assertEqual(header["workspace"], "default")
            self.assertIn('--permission-mode dontAsk --tools ""', header["args"])
            self.assertIn("--include-partial-messages", header["args"])
            content = json.loads(base64.b64decode(body))["message"]["content"]
            self.assertEqual(content[0]["text"], "résumé")
            self.assertEqual(base64.b64decode(content[1]["source"]["data"]), b"picture")
            invoke.return_value='{"type":"result","subtype":"error","result":"private details"}'
            with self.assertRaisesRegex(pc.PCError, "without a final reply"):
                pc.run("claude", "a", [], None, threading.Event())

    def test_real_pipes_streaming_and_errors(self):
        # Replace SSH itself. Exercise the real transport reader, writer and event path.
        fixture = """
import sys,json,base64
assert len(sys.stdin.buffer.readline().strip())==32
assert json.loads(sys.stdin.buffer.readline())['workspace']=='default'
assert base64.b64decode(sys.stdin.buffer.readline())==b'x'*200000
sys.stdin.buffer.readline()
assert sys.stdin.buffer.readline()==b'END\\n'
assert sys.stdin.buffer.read()==b''
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'résumé'}}),flush=True)
"""
        with patch("pc._command", return_value=[sys.executable, "-B", "-c", fixture]):
            self.assertEqual(pc.run("codex", "x"*200000, [], None, threading.Event(), options={"request_id":"pc-stream"}), "résumé")
            self.assertEqual(events.read("pc-stream")["text"], "résumé")
        for message, code, error in (("KESTIR_INVALID_FOLDER", 1, "folder"), ("KESTIR_MISSING_CLI", 1, "Install"),
                                    ("KESTIR_LINK_LOST", 1, "SSH"),
                                    ("KESTIR_LAUNCH_FAILED", 1, "could not start"),
                                    ("not public", 255, "SSH"), ("not public", 1, "without a final reply")):
            cmd = [sys.executable, "-B", "-c", f"print({message!r});raise SystemExit({code})"]
            with patch("pc._command", return_value=cmd), patch("providers.native_provider") as local:
                with self.assertRaisesRegex(pc.PCError, error):
                    pc.run("codex", "hello", [], None, threading.Event())
                local.assert_not_called()

    def test_windows_auth_is_private_and_provider_specific(self):
        self.assertIn(pc._PROCESS_ENV, pc._RUN)
        self.assertIn(pc._PROCESS_ENV, pc._STATUS)
        self.assertIn("Set-ToolEnvironment $si $header.provider", pc._RUN)
        self.assertIn("Set-ToolEnvironment $si 'claude'", pc._STATUS)
        self.assertNotIn("ANTHROPIC_API_KEY", pc._PROCESS_ENV)
        for value in (True, False, None, "false", 1):
            with patch("pc._query", return_value={"providers": ["claude", "codex"], "claude_signed_in": value,
                                                  "account": "private", "email": "private"}):
                result = pc.status()
            self.assertTrue(result["online"])
            self.assertIs(result.get("claude_signed_in"), value if type(value) is bool else None)
            self.assertNotIn("private", str(result))
        with patch("pc._invoke", return_value='{"type":"result","subtype":"success","result":"ok"}') as invoke:
            pc.run("claude", "test", [], None, threading.Event())
            self.assertNotIn(b"CLAUDE_CODE_OAUTH_TOKEN", invoke.call_args.args[0])

    def test_stop_retries_signal_only(self):
        cancel = threading.Event()
        def stop(*args, **kwargs):
            cancel.set()
            raise InterruptedError()
        with patch("pc.subprocess.Popen") as popen, patch("providers._stream", side_effect=stop) as stream, \
                patch("pc._query", side_effect=[pc.PCError("offline"), True]) as signal:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = None
            with self.assertRaises(InterruptedError):
                pc.run("claude", "test", [], None, cancel)
            stream.assert_called_once()
            popen.assert_called_once()
            self.assertEqual(len(signal.call_args_list), 2)
            self.assertEqual(signal.call_args_list[0], signal.call_args_list[1])
            self.assertEqual(signal.call_args.args[0], pc._STOP)

    def test_windows_run_limits(self):
        # A CLI event at minute 20 must allow another 20 minutes of work.
        # Noise and transport heartbeats do not count as provider activity.
        # Steady output keeps a run alive well past the former 2 h total limit.
        answer = b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'
        steady = b'{"type":"turn.started"}\n' * 8 + answer
        for data, end, reason in ((answer, 40, None), (b'{"noise":1}\n', 30, "idle"),
                                  (answer, 50, "idle"), (steady, 200, None), (steady, 210, "idle")):
            with self.subTest(end=end), patch("pc.subprocess.Popen") as popen, \
                    patch("pc._query") as signal, patch("providers.time") as clock:
                clock.monotonic.return_value = 0
                output = io.BytesIO(data)
                lines = iter(range(1, 100))
                def read(limit):
                    line = output.readline(limit)
                    if line:
                        clock.monotonic.return_value = next(lines) * 20 * 60
                    return line
                def wait(timeout):
                    clock.monotonic.return_value = end * 60
                    proc.wait.side_effect = None
                    raise subprocess.TimeoutExpired("private", timeout)
                proc = popen.return_value.__enter__.return_value
                proc.stdin, proc.stdout = io.BytesIO(), Mock(readline=read)
                proc.wait.return_value = 0
                proc.wait.side_effect = wait
                proc.poll.return_value = None if reason else 0
                if reason:
                    with self.assertRaises(pc.PCError) as error:
                        pc.run("codex", "hello", [], None, threading.Event())
                    self.assertEqual(str(error.exception), providers.ProviderError.messages[reason])
                    signal.assert_called_once()
                    self.assertEqual(signal.call_args.args[0], pc._STOP)
                else:
                    self.assertEqual(pc.run("codex", "hello", [], None, threading.Event()), "ok")
                    signal.assert_not_called()
                popen.assert_called_once()

    def test_stop_signals_only_the_current_turn(self):
        fixture = """
import sys,json,time
turn=sys.stdin.buffer.readline().decode().strip()
print(json.dumps({'type':'item.started','turn':turn}),flush=True)
time.sleep(.6)
"""
        cancel = threading.Event()
        def stop(options, record):
            cancel.set()
        with patch("pc._command", return_value=[sys.executable, "-B", "-c", fixture]), \
                patch("pc._query") as signal, patch("providers.progress", side_effect=stop) as progress:
            with self.assertRaises(InterruptedError):
                pc.run("codex", "hello", [], None, cancel)
            signal.assert_called_once()
            self.assertEqual(signal.call_args.args[0], pc._STOP)
            self.assertRegex(signal.call_args.args[1], rb"^[a-f0-9]{32}\n$")
            self.assertEqual(signal.call_args.args[1].decode().strip(), progress.call_args.args[1]["turn"])

    def test_pulse_starts_only_after_launch_and_stops_with_turn(self):
        pulse = threading.Event()
        workers = []
        def renew(*args, **kwargs):
            workers.append(threading.current_thread())
            pulse.set()
            raise pc.PCError("temporary")
        def stream(proc, payload, *args, **kwargs):
            self.assertFalse(pulse.wait(.03))
            self.assertEqual(proc.stdout.readline(1024), b"KESTIR_STARTED\r\n")
            self.assertTrue(pulse.wait(1))
            self.assertEqual(signal.call_args.args, (pc._PULSE, payload.splitlines(keepends=True)[0]))
            return "ok"
        with patch("pc.subprocess.Popen") as popen, patch("pc._query", side_effect=renew) as signal, \
                patch.object(pc, "_HEARTBEAT", .01), patch("providers._stream", side_effect=stream):
            proc = popen.return_value.__enter__.return_value
            proc.stdout = io.BytesIO(b"KESTIR_STARTED\r\n")
            proc.poll.return_value = 0
            self.assertEqual(pc.run("codex", "hello", [], None, threading.Event()), "ok")
        self.assertTrue(all(not thread.is_alive() for thread in workers))

    def test_idle_run_releases_next_queued_message(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("providers.codex_models", return_value=[]))
        spawn = self.enterContext(patch("pc.subprocess.Popen"))
        spawn.return_value.__enter__.return_value.poll.return_value = 0
        stream = self.enterContext(patch("providers._stream", side_effect=[providers.ProviderError("idle"), "ok"]))
        chat = core.Chat(root, core.native_provider)
        self.addCleanup(chat.close)
        chat.pc_info = dict(online=True, providers=["codex"])
        message = dict(machine="pc", provider="codex")
        with chat.lock:
            cid = chat.submit(dict(message, request_id="first", text="x"*32000))["chat_id"]
            chat.submit(dict(message, chat_id=cid, request_id="next", text="follow up"))
            self.assertTrue(chat.lock.wait_for(lambda: not chat.executing and not chat.pending, 2))
        first, second = chat.detail(cid)["messages"]
        self.assertEqual((first["status"], first["error"]), ("error", providers.ProviderError.messages["idle"]))
        self.assertEqual((second["status"], second["reply"]), ("done", "ok"))
        self.assertEqual(stream.call_count, 2)
        sent = base64.b64decode(stream.call_args.args[1].splitlines()[2]).decode()
        self.assertTrue(sent.endswith("follow up"))
        self.assertIn(core.UNFINISHED, sent)


@unittest.skipUnless(os.environ.get("KESTIR_PC_SMOKE") == "1", "opt-in read-only test on the paired PC")
class WindowsSmoke(unittest.TestCase):
    def test_claude_environment_isolation(self):
        # Compare inside PowerShell. No credentials, account names or paths leave the PC.
        check = pc._COMMON + pc._PROCESS_ENV + r"""
$env:ANTHROPIC_API_KEY='fixture'
$env:CLAUDE_CODE_OAUTH_TOKEN='fixture'
$env:CLAUDE_CODE_GIT_BASH_PATH="$env:LOCALAPPDATA\Programs\PortableGit\bin\bash.exe"
$result=@{}
foreach ($provider in 'claude','codex') {
    $si=[Diagnostics.ProcessStartInfo]::new()
    Set-ToolEnvironment $si $provider
    $envs=$si.EnvironmentVariables
    $result[$provider]=@{
        oauth=($envs['CLAUDE_CODE_OAUTH_TOKEN'] -eq 'fixture')
        api=[bool]$envs['ANTHROPIC_API_KEY']
        bash=[bool]$envs['CLAUDE_CODE_GIT_BASH_PATH']
    }
}
$result.hasBash=[IO.File]::Exists($env:CLAUDE_CODE_GIT_BASH_PATH)
[Console]::WriteLine(($result | ConvertTo-Json -Compress))
"""
        result = pc._query(check)
        self.assertEqual(result["claude"], dict(oauth=True, api=False, bash=result["hasBash"]))
        self.assertEqual(result["codex"], dict(oauth=False, api=False, bash=False))

    def probe(self, path, js, cancel=None, *, short_watchdog=False):
        # The fixture has no provider executable and never creates a folder or image.
        self.assertTrue(pc.valid_path(path))
        script = pc._RUN.replace("$tool=Tool $header.provider", r'$tool=@{exe="$env:LOCALAPPDATA\Programs\node\node.exe"; prefix=""}')
        self.assertNotIn("$tool=Tool $header.provider", script)
        if short_watchdog:
            script = script.replace(f"$now - $last -ge {pc._LINK_TIMEOUT}", "$now - $last -ge 5")
            self.assertIn("$now - $last -ge 5", script)
        header = dict(provider="probe", workspace=path, args=subprocess.list2cmdline(["-e", js]))
        payload = b"\n".join((json.dumps(header).encode("ascii"), base64.b64encode("A café menu\n".encode()), b"", b"END\n"))
        with patch.object(pc, "_RUN", script):
            return pc._invoke(payload, cancel or threading.Event(), {})

    def test_watchdog(self):
        js = """setTimeout(()=>console.log(JSON.stringify({type:'item.completed',
item:{type:'agent_message',text:'ok'}})),7000)"""
        with patch.object(pc, "_HEARTBEAT", 1):
            self.assertEqual(self.probe(r"C:\Windows", js, short_watchdog=True), "ok")
        with patch.object(pc, "_HEARTBEAT", 10), self.assertRaisesRegex(pc.PCError, "SSH"):
            self.probe(r"C:\Windows", js, short_watchdog=True)

    def test_read_only_probe(self):
        data = pc.status()
        self.assertTrue(data["online"])
        self.assertTrue(data["providers"])
        self.assertTrue(pc.check_folder(data["folders"][0]))
        echo = """const text=require('fs').readFileSync(0,'utf8');
console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text}}))"""
        self.assertEqual(self.probe(r"C:\Windows", echo), "A café menu\n")
        with self.assertRaisesRegex(pc.PCError, "folder"):
            self.probe(r"C:\Windows\KESTIR-no-such-fixture-8a11e", echo)

    def test_stop(self):
        pid = []
        cancel = threading.Event()
        js = """console.log(JSON.stringify({type:'item.started',pid:process.pid}));setTimeout(()=>{},25000)"""
        def stop(options, event):
            pid.append(int(event["pid"]))
            cancel.set()
        with patch("providers.progress", side_effect=stop):
            with self.assertRaises(InterruptedError):
                self.probe(r"C:\Windows", js, cancel)
        self.assertEqual(len(pid), 1)
        check = """$idToCheck=[int][Console]::ReadLine()
try { $null=[Diagnostics.Process]::GetProcessById($idToCheck); [Console]::WriteLine('true') }
catch { [Console]::WriteLine('false') }"""
        self.assertFalse(pc._query(check, str(pid[0]).encode()+b"\n"))


if __name__ == "__main__":
    unittest.main()
