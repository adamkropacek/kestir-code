"""Provider event fixtures only. No shell, user database, model or network access."""
from collections import OrderedDict, deque
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import events
import live_run


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.ms = 1_800_000_000_000
        self.opts = {"chat_id": "chat", "request_id": "turn"}
        clock = SimpleNamespace(time_ns=lambda: self.ms * 1_000_000, monotonic=lambda: self.ms / 1000)
        self.enterContext(patch.multiple(events, _ACTIONS=deque(maxlen=150), _PROGRESS=OrderedDict(),
                                         _PROCESSES=OrderedDict(), _AGENTS=OrderedDict(), time=clock))

    def send(self, kind, **data):
        events.progress(self.opts, dict(type=kind, **data))

    def codex(self, phase, key, command=None, **data):
        self.send("item." + phase, item=dict(type="command_execution", id=key, command=command, **data))

    def bash(self, key="tool", command="git status", **data):
        self.send("assistant", message={"content": [dict(type="tool_use", name="Bash", id=key,
                                                      input=dict(command=command, **data))]})

    def result(self, key="tool", meta=None, **data):
        self.send("user", tool_use_result=meta, message={"content": [
            dict(type="tool_result", tool_use_id=key, content="private-output", **data)]})

    def rows(self):
        return events.processes(self.opts["chat_id"])

    def progress_at(self, seconds, chat="chat"):
        self.ms += seconds * 1000
        return events.read("turn", started=1_800_000_000, chat_id=chat)

    def test_long_commands_survive_short_checks_and_scroll_out_of_activity(self):
        for key in ("first", "second", "third"):
            self.codex("started", key, "sleep 600")
        self.assertNotIn("pending_commands", self.progress_at(59))
        for i in range(90):
            self.codex("started", str(i), "pwd")
            self.codex("completed", str(i), exit_code=0)
        self.assertNotIn("pending_commands", self.progress_at(1, "other"))
        self.assertEqual(self.progress_at(0)["pending_commands"], 3)
        self.codex("completed", "second", exit_code=1)
        self.assertEqual(self.progress_at(290)["pending_commands"], 2)
        self.codex("completed", "third", exit_code=0)
        self.assertEqual(self.progress_at(290)["pending_commands"], 1)
        self.send("turn.failed")
        self.assertNotIn("pending_commands", self.progress_at(60))

    def test_live_output_updates_only_its_active_command_clock(self):
        client = live_run.Codex(lambda _: None, ("test", None), dict(self.opts, live_input=None))
        client.thread, client.turn = "thread", "turn"
        def send(method, **params):
            client.event(dict(method=method, params={"threadId":"thread", "turnId":"turn", **params}))
        item = dict(type="commandExecution", id="cmd", command="sleep 300")
        send("item/started", item=item)
        self.assertEqual(self.progress_at(95)["silent_s"], 95)
        delta = "item/commandExecution/outputDelta"
        for override in (dict(turnId="other"), dict(threadId="other"), dict(itemId="orphan"),
                         dict(itemId=[]), dict(delta=""), dict(turnId=None)):
            send(delta, **{"itemId":"cmd", "delta":"DO_NOT_STORE", **override})
        self.assertEqual(self.progress_at(1)["silent_s"], 96)
        send(delta, itemId="cmd", delta="DO_NOT_STORE")
        state = self.progress_at(3)
        self.assertEqual((state["pending_commands"], state["silent_s"]), (1, 3))
        self.assertNotIn("DO_NOT_STORE", repr((state, events._PROGRESS, events._PROCESSES)))
        send("item/completed", item=dict(item, status="completed", exitCode=0))
        self.assertNotIn("pending_commands", self.progress_at(1))
        send(delta, itemId="cmd", delta="AFTER")
        self.assertEqual(self.progress_at(8)["silent_s"], 9)

    def test_background_result_and_stop_do_not_invent_completion(self):
        self.bash(run_in_background=True)
        self.result(meta={"backgroundTaskId":"job"})
        self.assertEqual(self.progress_at(80)["pending_commands"], 1)
        self.send("system", subtype="task_notification", task_id="job", status="completed")
        self.assertNotIn("pending_commands", self.progress_at(1))
        self.codex("started", "next", "sleep 200")
        self.assertNotIn("pending_commands", self.progress_at(10))
        self.send("turn.completed")
        self.assertNotIn("pending_commands", self.progress_at(90))

    def test_codex_public_fields_reverse_order_and_replays(self):
        item = dict(type="commandExecution", id="internal-1", command="/bin/zsh -lc 'git status'", status="inProgress")
        self.send("item.started", item=live_run._tool(item))
        [start] = self.rows()
        self.assertEqual(start, dict(id=start["id"], request_id="turn", created_at=self.ms, finished_at=None,
                                     status="running", title="Git", target="status", command="git status",
                                     exit_code=None, completion_only=False))
        self.assertNotIn("internal", start["id"])
        self.ms += 10
        self.send("item.started", item=live_run._tool(item))
        self.codex("started", "second", "npm test")
        self.ms += 90
        self.codex("completed", "second", status="completed", exit_code=2)
        self.ms += 100
        self.send("item.completed", item=live_run._tool(dict(item, exitCode=0, status="completed",
                                                              aggregatedOutput="private-output")))
        before = self.rows()
        self.ms += 500
        self.codex("completed", "second", status="completed", exit_code=0)
        self.assertEqual(self.rows(), before)
        failed, done = before
        self.assertEqual((failed["status"], failed["exit_code"], failed["finished_at"]), ("error", 2, self.ms - 600))
        self.assertEqual(done, dict(start, status="done", finished_at=self.ms - 500, exit_code=0))
        self.assertNotEqual(failed["id"], done["id"])
        done["status"] = "changed"
        self.assertEqual(self.rows()[1]["status"], "done")

    def test_orphan_completion_does_not_invent_duration_or_add_activity(self):
        for _ in range(2):
            self.codex("completed", "once", ["/bin/bash", "-lc", "ls -la"], exitCode=0)
        self.send("command.completed", id="direct", command="pwd", status="failed")
        failed, done = self.rows()
        self.assertEqual((done["command"], done["status"], failed["status"]), ("ls -la", "done", "error"))
        for row in (failed, done):
            self.assertTrue(row["completion_only"])
            self.assertEqual((row["created_at"], row["finished_at"]), (self.ms, self.ms))
        self.assertFalse(events.activity())
        self.assertFalse(events.tool_timings("chat"))

    def test_incomplete_or_malformed_events(self):
        self.result("orphan")
        for key in (None, "", [], " ", "x" * 257):
            self.codex("started", key, "ls")
            self.codex("completed", key, "ls")
            self.bash(key)
        self.assertFalse(self.rows())
        self.codex("started", "missing")
        self.codex("completed", "missing", "cat main.py", status="completed", exit_code=0)
        self.codex("completed", "bad", ["cat", 2], status=["bad"], exitCode=True)
        self.codex("started", "unfinished", "npm test")
        self.send("turn.failed")
        unfinished, bad, done = self.rows()
        self.assertEqual((done["title"], done["command"]), ("Read", "cat main.py"))
        self.assertEqual((bad["status"], bad["exit_code"], bad["command"]), ("unknown", None, ""))
        self.assertEqual((unfinished["status"], unfinished["finished_at"]), ("unknown", None))

    def test_codex_action_without_command_supplies_only_a_filtered_target(self):
        for key, path, target in (("read", "/work/project/index.html", "index.html"),
                                  ("hidden", "/work/.ssh/id_ed25519", "")):
            self.codex("started", key)
            self.codex("completed", key, status="completed", commandActions=[
                dict(type="read", path=path, name="private-name", query="private-query", command="private-command")])
            row = self.rows()[0]
            self.assertEqual((row["command"], row["title"], row["target"]), ("", "Read", target))
        self.assertNotIn("private-", repr(self.rows()))
        self.assertNotIn("/work", repr(self.rows()))

    def test_only_shell_tools_and_no_child_data(self):
        for name in ("Read", "BashOutput", "Agent", "KillShell", "Task", "mcp__tools__Bash"):
            self.send("assistant", message={"content": [dict(type="tool_use", id=name, name=name,
                                                           input={"command": "ls"})]})
        self.send("assistant", parent_tool_use_id="sub", message={"content": [
            dict(type="tool_use", id="sub-child", name="Bash", input={"command": "ls"})]})
        for name in ("web_search", "file_change", "mcp_tool_call", "collab_tool_call", "reasoning"):
            self.send("item.started", item=dict(type=name, id=name, command="ls"))
        self.assertFalse(self.rows())

    def test_scope_and_provider_isolation(self):
        for self.opts in (dict(chat_id="other", request_id="turn"), dict(chat_id="chat", request_id="first"),
                          dict(chat_id="chat", request_id="turn")):
            self.bash("same", "npm test")
            self.codex("started", "same", "git status")
        self.result("same", is_error=True)
        self.codex("completed", "same", exit_code=0)
        self.assertEqual([r["status"] for r in self.rows()], ["done", "error", "running", "running"])
        self.assertEqual([r["status"] for r in events.processes("other")], ["running", "running"])
        self.assertEqual(events.processes("absent"), [])

    def test_foreground_results_and_ambiguous_meta(self):
        self.bash("one")
        self.bash("two")
        self.send("user", message={"content": [
            dict(type="tool_result", tool_use_id="two", is_error=True),
            dict(type="tool_result", tool_use_id="one", content="")]}, tool_use_result={"exitCode": 73})
        self.bash("three")
        self.result("three", meta={"interrupted": True})
        self.bash("four")
        self.result("four", is_error="no")
        self.assertEqual([r["status"] for r in self.rows()], ["unknown", "error", "error", "done"])
        self.assertTrue(all(r["exit_code"] is None for r in self.rows()))

    def test_bash_ack_is_not_completion_and_late_notification_is_scoped(self):
        for rid in ("first", "turn"):
            self.opts["request_id"] = rid
            self.bash(run_in_background=True)
            self.send("system", subtype="task_started", task_type="local_bash", tool_use_id="tool", task_id="job")
            self.result(meta={"backgroundTaskId": "job", "stdout": "private-output"}, is_error=False)
        self.assertTrue(all(r["status"] == "running" and r["finished_at"] is None for r in self.rows()))
        self.send("system", subtype="task_notification", task_type="local_agent", task_id="job", status="failed")
        self.send("result")
        self.assertEqual([r["status"] for r in self.rows()], ["unknown", "running"])
        self.ms += 100
        self.send("system", subtype="task_notification", task_id="job", status="completed", summary="private-output")
        self.send("system", subtype="task_notification", task_id="job", status="failed")
        done, other = self.rows()
        self.assertEqual((done["status"], done["finished_at"], other["status"]), ("done", self.ms, "running"))
        self.assertFalse(events.subagents("chat"))

    def test_automatic_background_and_launch_failure(self):
        self.bash("auto")
        self.result("auto", meta={"backgroundTaskId": "detached"})
        self.send("system", subtype="task_notification", tool_use_id="auto", task_id="wrong", status="completed")
        self.send("system", subtype="task_notification", task_id="detached", status="in_progress")
        self.send("system", subtype="task_notification", task_id="detached", status=[])
        self.assertEqual(self.rows()[0]["status"], "running")
        self.send("system", subtype="task_notification", task_id="detached", status="failed", exit_code=7)
        self.bash("bad", run_in_background=True)
        self.result("bad", is_error=True)
        self.assertEqual([(r["status"], r["exit_code"]) for r in self.rows()], [("error", None), ("error", 7)])

    def test_numeric_wait_and_test_names_survive_login_shell(self):
        for expected in ("sleep 10", "python3 -B -m unittest test_processes", "pytest -q tests/test_app.py"):
            self.codex("started", expected, f"/bin/zsh -lc '{expected}'")
            self.assertEqual(self.rows()[0]["command"], expected)

    def test_powershell_paths_and_search_query(self):
        for expected in ("Get-ChildItem docs,tests,experiments", "Get-ChildItem -File -Exclude *.lnk",
                         "Get-Content lean2026.ps1 -Encoding UTF8", 'Get-ChildItem "$HOME/Desktop/4"',
                         r"Get-Content .\src\main.ps1"):
            command = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -Command '" + expected + "'"
            self.codex("started", expected, command)
            self.assertEqual(self.rows()[0]["command"], expected)
        self.bash("search", "Select-String -Path lean2026.ps1 -Pattern 'private-query'")
        self.assertEqual(self.rows()[0]["command"], "Select-String -Path lean2026.ps1")
        self.assertNotIn("private-query", repr(self.rows()))
        self.assertNotIn("Get-Content", repr(events.activity_snapshot("chat", include_details=True)))

    def test_no_private_payloads_or_command_details_in_other_views(self):
        for i, command in enumerate((
                "git commit -m private-message", "rg 'private-query' src", "echo private-text",
                "cat .env", "cat keys.pem", "cat src/x.py && echo private-text", "ls\nprivate-value",
                "ls -la --token private-value", "python3 -c 'print(42)'", "git status; ./private-script",
                "node app.js private-argument", "python3 -m pytest -m private-query",
                "Get-Content Env:PRIVATE_VALUE", r"Get-Content C:\Users\me\.ssh\id_ed25519",
                "Get-Content foo.ps1 'private-argument'", "Get-ChildItem -File -Include *.pfx",
                "Get-ChildItem $env:PRIVATE_VALUE", "Get-Content x.ps1 | Write-Host private-text",
                "Select-String private-query main.py", "pwsh -Command 'Get-Content .env'",
                "Get-ChildItem ../keys.json", "Get-Content $($env:PRIVATE_VALUE)", "ls " + "x" * 2050)):
            self.codex("started", str(i), command)
            self.assertFalse(self.rows()[0]["command"], command)
        self.bash("internal-provider-id", "git status")
        self.result("internal-provider-id", meta={"stderr": "private-error", "stdout": "private-out"})
        for marker in ("private-", "internal-provider", "PRIVATE_VALUE", "id_ed25519", ".env"):
            self.assertNotIn(marker, repr(self.rows()))
        self.assertNotIn("private-", repr(events._PROCESSES))
        self.assertNotIn("git status", repr((events.activity(), events.read("turn"), events.public_trace("turn"),
                                            events.activity_snapshot("chat"), events.action_facts("chat"))))

    def job(self, text=b"", key="tool", task="job", age=0, **data):
        """Start a background command the way the CLI reports it, with a real output file."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))/"tasks"
        folder.mkdir()
        path = folder/(task + ".output")
        path.write_bytes(text)
        os.utime(path, (self.ms/1000 - age,)*2)
        self.bash(key, "python3 long.py", run_in_background=True, **data)
        self.result(key, meta={"backgroundTaskId": task, "backgroundOutputPath": str(path)}, is_error=False)
        return path

    def output(self):
        return events.command_output("chat", "turn")

    def test_background_output_shows_only_the_last_line_and_its_age(self):
        path = self.job(b"start\npart 1 of 6\npart 2 of 6\n", age=12, description="Copy the maps")
        [row] = self.output()
        self.assertEqual((row["label"], row["output"], row["age_s"]), ("Copy the maps", "part 2 of 6", 12))
        self.assertEqual(events.command_output("other", "turn") + events.command_output("chat", "other"), [])
        for data, expected in ((b"", ""), (b"\n \n", ""), (b"10 %\r55 %\r", "55 %"),
                               (b"\x1b[2K\x1b[32mframe= 12 fps=30\x1b[0m\n", "frame= 12 fps=30"),
                               (b"-"*60 + b"\n", "-"*60), (b"x y "*100, ("x y "*100)[:159] + "\u2026"),
                               ("ho\u0159\u00ed 5\u00a0%".encode(), "ho\u0159\u00ed 5 %"), (b"old line\n"*5000 + b"new\n", "new")):
            with self.subTest(data=data[:30]):
                path.write_bytes(data)
                self.assertEqual(self.output()[0]["output"], expected)
        # The line itself must not reach stored or shared state.
        path.write_bytes(b"DO_NOT_STORE\n")
        self.assertEqual(self.output()[0]["output"], "DO_NOT_STORE")
        self.assertNotIn("DO_NOT_STORE", repr((events._PROGRESS, events._PROCESSES, events.read("turn"), self.rows())))
        self.assertNotIn(str(path), json.dumps([self.rows(), self.output()]))
        self.send("system", subtype="task_notification", task_id="job", status="completed")
        self.assertEqual(self.output(), [])

    def test_background_output_hides_possible_secrets(self):
        path = self.job()
        for line in ("password: hunter2", "Password:\nhunter2", "STRIPE_KEY=abc", "https://me:pw@example.com/x",
                     "Authorization: Basic x", "ghp_abc", "sk_live_abc", "a1"*20, "x"*9000,
                     "-----BEGIN PRIVATE KEY-----\nabc"):
            with self.subTest(line=line[:30]):
                path.write_text(line)
                [row] = self.output()
                self.assertEqual((row["output"], row.get("hidden")), ("", True))
        self.job(key="named", task="named", description="Use token abc")
        self.assertNotIn("abc", repr(self.output()))

    def test_background_output_reads_only_the_file_of_that_task(self):
        path = self.job(b"line\n")
        other = path.with_name("other.output")
        other.write_text("private")
        link = path.with_name("link.output")
        link.symlink_to(other)
        fifo = path.with_name("fifo.output")
        os.mkfifo(fifo)
        for i, (task, target) in enumerate((("job", other), ("link", link), ("fifo", fifo), ("gone", path.with_name("gone.output")),
                                            ("job", "tasks/job.output"), ("job", f"{path.parent}/../tasks/job.output"),
                                            ("../job", path), (["job"], path), ("job", None))):
            with self.subTest(task=task, target=str(target)):
                self.bash(str(i), "sleep 9", run_in_background=True)
                self.result(str(i), meta={"backgroundTaskId": task, "backgroundOutputPath": target and str(target)}, is_error=False)
                self.assertEqual([row["output"] for row in self.output()], ["line"])

    def test_bound_and_late_completion_after_activity_eviction(self):
        self.bash("long", "sleep 20", run_in_background=True)
        before = self.rows()[0]["id"]
        for i in range(events._MAX_PROCESSES + 5):
            self.codex("started", str(i), "pwd")
            self.codex("completed", str(i), exit_code=0)
        self.assertEqual(len(self.rows()), events._MAX_PROCESSES)
        self.result("long", meta={"backgroundTaskId": "job"})
        self.send("system", subtype="task_notification", task_id="job", status="completed")
        self.assertEqual((self.rows()[-1]["id"], self.rows()[-1]["status"]), (before, "done"))


if __name__ == "__main__":
    unittest.main()
