import json
import unittest

import events
import live_run

SECRET = "sk-" + "x" * 36


def opts(chat="c1", rid="r1"):
    return {"request_id": rid, "chat_id": chat}


def tool_use(tid, tool="Agent", **data):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": tid, "name": tool, "input": data}]}}


def tool_result(tid, content="ok", is_error=None, meta=None):
    part = {"type": "tool_result", "tool_use_id": tid, "content": content}
    if is_error is not None:
        part["is_error"] = is_error
    event = {"type": "user", "message": {"content": [part]}}
    if meta is not None:
        event["tool_use_result"] = meta
    return event


def codex(kind, tool, receivers=(), states=None, status="completed", camel=False):
    item = {"type": "collab_tool_call", "id": "call-" + tool, "tool": tool, "status": status,
            "prompt": SECRET}
    if camel:
        item.update(receiverThreadIds=list(receivers), agentsStates=states or {})
    else:
        item.update(receiver_thread_ids=list(receivers), agents_states=states or {})
    return {"type": kind, "item": item}


class SubagentTests(unittest.TestCase):
    def setUp(self):
        with events._LOCK:
            events._AGENTS.clear()
            events._PROGRESS.clear()
            events._ACTIONS.clear()

    def test_claude_sync_done_and_fields(self):
        events.progress(opts(), tool_use("tu1", description="Review module", prompt="do X " + SECRET))
        [row] = events.subagents("c1")
        self.assertEqual(set(row), set(events._AGENT_FIELDS))
        self.assertEqual((row["name"], row["status"], row["finished_at"]), ("Review module", "running", None))
        self.assertNotIn("tu1", row["id"])
        events.progress(opts(), tool_result("tu1", "raw output /etc/passwd", meta={"status": "completed"}))
        [row] = events.subagents("c1")
        self.assertEqual(row["status"], "done")
        self.assertIsInstance(row["finished_at"], int)
        self.assertEqual(row["summary"], "")
        # The generic Subagent action is kept.
        self.assertEqual(events.visible_activity("c1")["r1"], ["Subagent"])

    def test_claude_error_and_name_redaction(self):
        events.progress(opts(), tool_use("tu1", "Task", name="token " + SECRET, description="/tmp/x"))
        [row] = events.subagents("c1")
        self.assertEqual(row["name"], "Claude subagent")
        events.progress(opts(), tool_result("tu1", "boom", is_error=True))
        self.assertEqual(events.subagents("c1")[0]["status"], "error")

    def test_claude_async_and_notification(self):
        events.progress(opts(), tool_use("tu1", name="scout", run_in_background=True))
        events.progress(opts(), tool_result("tu1", "launched", meta={"status": "async_launched"}))
        self.assertEqual(events.subagents("c1")[0]["status"], "running")
        events.progress(opts(), {"type": "system", "subtype": "task_started", "task_id": "t9",
                                 "tool_use_id": "tu1", "task_type": "local_agent", "description": "x"})
        events.progress(opts(), {"type": "result", "result": "x"})
        self.assertEqual(events.subagents("c1")[0]["status"], "unknown")
        events.progress(opts(), {"type": "system", "subtype": "task_notification", "task_id": "t9",
                                 "status": "completed", "summary": "Found three issues in   review"})
        [row] = events.subagents("c1")
        self.assertEqual((row["status"], row["summary"]), ("done", "Found three issues in review"))

    def test_notification_summary_redacted_and_shell_ignored(self):
        events.progress(opts(), tool_use("tu1", description="Scan"))
        events.progress(opts(), {"type": "system", "subtype": "task_notification", "tool_use_id": "tu1",
                                 "task_type": "local_bash", "status": "completed", "summary": "shell"})
        self.assertEqual(events.subagents("c1")[0]["status"], "running")
        events.progress(opts(), {"type": "system", "subtype": "task_notification", "tool_use_id": "tu1",
                                 "status": "failed", "summary": "wrote ~/.ssh/config " + SECRET})
        [row] = events.subagents("c1")
        self.assertEqual((row["status"], row["summary"]), ("error", ""))

    def test_child_events_stay_out_of_parent_text(self):
        events.progress(opts(), tool_use("tu1", description="Scan"))
        events.progress(opts(), {"type": "stream_event", "parent_tool_use_id": "tu1",
                                 "event": {"delta": {"type": "text_delta", "text": "child secret"}}})
        state = events.read("r1")
        self.assertNotIn("child secret", json.dumps(state))
        self.assertNotIn("child", json.dumps(events.public_trace("r1")))

    def test_codex_spawn_wait_close(self):
        events.progress(opts(), codex("item.started", "spawn_agent", status="in_progress"))
        self.assertEqual(events.subagents("c1"), [])
        events.progress(opts(), codex("item.completed", "spawn_agent", ["th-a"],
                                      {"th-a": {"status": "completed"}}))
        events.progress(opts(), codex("item.completed", "spawn_agent", ["th-b"],
                                      {"th-b": {"status": "pending_init"}}))
        rows = events.subagents("c1")
        self.assertEqual(len(rows), 2)
        # A completed spawn means the agent started, the agent state says it finished.
        self.assertEqual([r["status"] for r in rows], ["done", "running"])
        events.progress(opts(), codex("item.completed", "wait", ["th-b", "th-x"],
                                      {"th-b": {"status": "errored", "message": SECRET},
                                       "th-x": {"status": "completed"}}))
        self.assertEqual([r["status"] for r in events.subagents("c1")], ["done", "error"])
        self.assertNotIn("th-", json.dumps(events.subagents("c1")))
        self.assertNotIn(SECRET, json.dumps([events.subagents("c1"), events.activity(), events.read("r1")]))

    def test_codex_camel_and_close(self):
        events.progress(opts(), codex("item.completed", "spawnAgent", ["th-c"], {}, camel=True))
        events.progress(opts(), codex("item.completed", "spawnAgent", ["th-c"], {}, camel=True))
        self.assertEqual(len(events.subagents("c1")), 1)
        events.progress(opts(), codex("item.completed", "closeAgent", ["th-c"], {}, camel=True))
        self.assertEqual(events.subagents("c1")[0]["status"], "stopped")

    def test_codex_turn_end_unknown(self):
        events.progress(opts(), codex("item.completed", "spawn_agent", ["th-a"], {"th-a": "running"}))
        events.progress(opts(), {"type": "turn.completed"})
        self.assertEqual(events.subagents("c1")[0]["status"], "unknown")

    def test_chats_separated_and_copies(self):
        events.progress(opts("c1", "r1"), tool_use("tu1", description="One"))
        events.progress(opts("c2", "r2"), tool_use("tu1", description="Two"))
        self.assertEqual([r["name"] for r in events.subagents("c1")], ["One"])
        self.assertEqual([r["name"] for r in events.subagents("c2")], ["Two"])
        self.assertNotEqual(events.subagents("c1")[0]["id"], events.subagents("c2")[0]["id"])
        events.subagents("c1")[0]["status"] = "done"
        self.assertEqual(events.subagents("c1")[0]["status"], "running")
        events.progress(opts("c2", "r2"), tool_result("tu1", "ok"))
        self.assertEqual(events.subagents("c1")[0]["status"], "running")
        self.assertEqual(events.subagents("c2")[0]["status"], "done")

    def test_subagent_activity_and_thread_notifications_match_spawn_once(self):
        machine = live_run.Codex(lambda frame: None, ('', []), dict(opts(), live_input=None))
        machine.thread, machine.turn = 'root', 'turn'
        def send(item_type, **fields):
            machine.event(dict(method="item/completed", params=dict(threadId="root", turnId="turn",
                          item=dict(type=item_type, id=item_type, **fields))))
        machine.event(dict(method="thread/started", params={"thread":dict(parentThreadId="elsewhere", id="other",
                                                                         agentNickname="Other")}))
        machine.event(dict(method="thread/started", params={"thread":dict(parentThreadId="root", id="child",
                                                                         agentNickname="Inspect")}))
        send("collabAgentToolCall", tool="spawnAgent", status="completed", receiverThreadIds=["child"],
             agentsStates={"child":{"status":"running"}}, prompt="never export")
        send("subAgentActivity", kind="started", agentThreadId="child", agentPath="/root/check_ui")
        row, = events.subagents("c1")
        self.assertEqual((row["name"],row["status"]),("check ui","running"))
        send("subAgentActivity", kind="completed", agentThreadId="child", agentPath="/root/check_ui")
        send("collabAgentToolCall", tool="closeAgent", status="completed", receiverThreadIds=["child"])
        finished, = events.subagents("c1")
        self.assertEqual((finished["id"],finished["status"]),(row["id"],"done"))
        self.assertNotIn("never export",json.dumps(finished))

    def test_reused_agent_and_task_ids_do_not_cross_turns(self):
        for request in ("first","next"):
            options=opts(rid=request)
            events.progress(options,codex("item.completed","spawn_agent",["same"]))
            events.progress(options,tool_use("same",name="Review",run_in_background=True))
            events.progress(options,dict(type="system",subtype="task_started",task_id="task",tool_use_id="same"))
        events.progress(opts(rid="first"),codex("item.completed","wait",["same"],{"same":"completed"}))
        events.progress(opts(rid="first"),dict(type="system",subtype="task_notification",task_id="task",status="failed"))
        self.assertEqual([r["status"] for r in events.subagents("c1")],["done","error","running","running"])

    def test_no_private_child_details_in_parent_trace(self):
        events.progress(opts(),tool_use("parent",description="Inspect"))
        child=tool_use("nested","Read",file_path="/public/example.txt")
        events.progress(opts(),dict(child,parent_tool_use_id="parent"))
        self.assertEqual(events.visible_activity("c1")["r1"],["Subagent"])
        self.assertNotIn("example.txt",json.dumps(events.activity_snapshot("c1",include_details=True)))

    def test_bounded(self):
        for n in range(events._MAX_RUN_AGENTS + 5):
            events.progress(opts(), tool_use(f"tu{n}", description="Many"))
        self.assertEqual(len(events.subagents("c1")), events._MAX_RUN_AGENTS)

    def test_codex_completed_state_message_is_a_summary_only(self):
        events.progress(opts(), codex("item.completed", "spawnAgent", ["a", "b"]))
        call = {"type": "collabAgentToolCall", "id": "i", "tool": "wait", "status": "completed",
                "receiverThreadIds": ["a", "b"], "prompt": "private prompt",
                "agentsStates": {"a": {"status": "completed", "message": "Four tests passed."},
                                 "b": {"status": "errored", "message": "private error"}}}
        item = live_run._tool(call)
        self.assertNotIn("private", json.dumps(item))
        events.progress(opts(), {"type": "item.completed", "item": item})
        a, b = events.subagents("c1")
        self.assertEqual((a["summary"], a["summary_kind"]), ("Four tests passed.", "summary"))
        self.assertEqual((b["status"], b["summary"], b["summary_kind"]), ("error", "", ""))
        events.progress(opts(), codex("item.completed", "followupTask", ["a"], {"a": "running"}))
        a, _ = events.subagents("c1")
        self.assertEqual((a["status"], a["summary"], a["summary_kind"]), ("running", "", ""))

    def test_claude_structured_completion_excludes_other_tool_results(self):
        events.progress(opts(), tool_use("tu", name="worker", description="Check settings"))
        events.progress(opts(), tool_result("tu", "private raw output", meta={
            "status": "completed", "prompt": "private input", "content": [
                {"type": "thinking", "text": "private reasoning"},
                {"type": "text", "text": "Settings match."},
                {"type": "tool_result", "text": "private argument"}]}))
        row, = events.subagents("c1")
        self.assertEqual((row["name"], row["summary"], row["summary_kind"]),
                         ("Check settings", "Settings match.", "answer"))
        self.assertNotIn("private", json.dumps(row))

    def test_result_filter_preserves_public_lines_and_is_bounded(self):
        text = ("Verified 4/4 checks.\n\nSee [report](/Users/demo/hidden/file) for details.\n"
                "API_KEY=" + SECRET + "\n```\nprivate code\n```\nAll done.")
        clean = events.agent_summary(text)
        self.assertEqual(clean, "Verified 4/4 checks.\nSee report for details.\nAll done.")
        self.assertEqual(events.agent_summary(clean), clean)
        self.assertLessEqual(len(events.agent_summary("valid sentence. " * 4000)), 8000)
        self.assertEqual(events.agent_summary("~/.ssh/id_rsa\n" + SECRET), "")
        self.assertEqual(events.agent_summary({"text": "unexpected shape"}), "")
        self.assertEqual(events.agent_summary("Password:\nexposed"), "")
        self.assertEqual(events.codex_state({"status": "completed", "message": "Done."}), {"status": "completed"})

    def test_codex_public_timeline_is_scoped_deduplicated_and_bounded(self):
        events.progress(opts(), codex("item.completed", "spawn_agent", ["one", "two"]))
        a, b = events.subagents("c1")
        def child(method, **params):
            events.codex_child(opts(), "one", method, {"turnId": "first", **params})
        def trace():
            return events.agent_activity("c1", a["id"])
        child("turn/started", turn={"id": "first"})
        note = dict(type="agentMessage", id="a", phase="commentary",
                    text="Checking files.\n- [>] Review changes\n- [ ] Run tests\n" + SECRET)
        edit = dict(type="fileChange", id="b", changes=[dict(kind={"type":"update"},
                    path="/private/site/index.html", diff="@@ -1 +1,2 @@\n-private\n+one\n+two")])
        child("item/completed", item=note)
        child("item/started", item=edit)
        self.assertEqual(trace()["entries"][1]["fact"]["status"], "running")
        self.assertEqual(trace()["plan"][0], dict(text="Review changes", status="in_progress"))
        child("item/completed", item=dict(edit, status="completed"))
        child("item/completed", item=dict(note, id="c", text="private", moderation={"moderated":True}))
        child("item/completed", item=dict(type="reasoning", text="private"))
        child("item/completed", item=dict(type="userMessage", text="private"))
        child("item/completed", item=dict(note, id="stale", text="private"), turnId="old")
        child("turn/completed", turn=dict(id="first", status="completed", items=[note, edit]))
        snapshot = trace()
        self.assertEqual(len(snapshot["entries"]), 2)
        self.assertEqual(snapshot["entries"][1]["fact"],
                         dict(title="Edit", target="index.html", status="done", added=2, removed=1))
        self.assertNotIn("private", json.dumps(snapshot))
        self.assertNotIn(SECRET, json.dumps(snapshot))
        self.assertIsNone(events.agent_activity("other", a["id"]))
        self.assertFalse(events.agent_activity("c1", b["id"])["entries"])
        self.assertFalse(events.public_trace("r1"))
        child("turn/started", turn={"id":"second"})
        for i in range(121):
            child("item/completed", turnId="second", item=dict(note, id=str(i), text="Note " + str(i)))
        self.assertTrue(trace()["truncated"])
        self.assertEqual(len(trace()["entries"]), 120)
        self.assertEqual(trace()["entries"][-1], {"note":"Note 120"})

    def test_live_claude_child_progress_is_not_parent_input_or_output(self):
        client = live_run.Claude(lambda _: None, '{}', dict(opts(), live_input=None))
        client.event(tool_use("tu", name="Layout", prompt="private prompt"))
        row, = events.subagents("c1")
        def child(event):
            client.event(dict(event, parent_tool_use_id="tu"))
        child(dict(type="assistant", message={"content":[dict(type="thinking", thinking="private"),
                                                        dict(type="text", text="Checking the layout.")]}))
        child(tool_use("plan", "TodoWrite", todos=[dict(content="Check spacing", status="in_progress")]))
        child(tool_use("read", "Read", file_path="/private/site/view.css"))
        child(tool_result("read", content="private output"))
        child(tool_use("cmd", "Bash", command="pytest test_view.py"))
        child(tool_result("cmd", content="private failure", is_error=True))
        trace = events.agent_activity("c1", row["id"])
        self.assertEqual(trace["plan"][0]["text"], "Check spacing")
        self.assertEqual(trace["entries"][0], dict(note="Checking the layout."))
        self.assertEqual(trace["entries"][1]["fact"], dict(title="Read", target="view.css", lines=1, status="done"))
        self.assertEqual(trace["entries"][2]["fact"]["status"], "error")
        self.assertNotIn("private", json.dumps(trace))
        self.assertEqual(client.tools, {"tu"})
        self.assertNotIn("layout", json.dumps(events.read("r1")))
        self.assertEqual(events.visible_activity("c1")["r1"], ["Subagent"])

    def test_live_run_tool_keeps_only_states(self):
        item = {"type": "collabAgentToolCall", "id": "i1", "tool": "wait", "status": "completed",
                "prompt": SECRET, "senderThreadId": "s", "receiverThreadIds": ["th-a"],
                "agentsStates": {"th-a": {"status": "completed", "message": SECRET}}}
        result = live_run._tool(item)
        self.assertEqual(result["agents_states"], {"th-a": {"status": "completed"}})
        self.assertEqual(result["receiver_thread_ids"], ["th-a"])
        self.assertNotIn(SECRET, json.dumps(result))


if __name__ == "__main__":
    unittest.main()
