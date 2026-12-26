"""action_facts: safe titles, targets and counts for desktop progress rows. Synthetic data only."""
import itertools
import json
import unittest

import events

_IDS = itertools.count()


class Base(unittest.TestCase):
    def setUp(self):
        n = next(_IDS)
        self.chat, self.rid = f"chat-facts-{n}", f"req-facts-{n}"
        self.options = {"request_id": self.rid, "chat_id": self.chat}

    def send(self, event):
        events.progress(self.options, event)

    def facts(self):
        return events.action_facts(self.chat).get(self.rid, [])

    # Claude stream-json
    def tool_use(self, name, data, tool_id="t1"):
        self.send({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": tool_id, "name": name, "input": data}]}})

    def tool_result(self, content, tool_id="t1", is_error=None, meta=None):
        result = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
        if is_error is not None:
            result["is_error"] = is_error
        event = {"type": "user", "message": {"content": [result]}}
        if meta is not None:
            event["tool_use_result"] = meta
        self.send(event)

    # Codex exec JSON
    def command(self, command, output="", exit_code=0, item_id="c1"):
        item = {"id": item_id, "type": "command_execution", "command": command, "status": "in_progress"}
        self.send({"type": "item.started", "item": item})
        self.send({"type": "item.completed", "item": dict(item, aggregated_output=output, exit_code=exit_code,
                                                          status="completed" if exit_code == 0 else "failed")})
        return self.facts()[-1]


class CodexCommands(Base):
    def test_search_behind_zsh_and_cd(self):
        fact = self.command("/bin/zsh -lc \"cd /work/app && rg -n 'TODO' src\"", "a\nb\n", exit_code=1)
        self.assertEqual(fact, {"title": "Search", "target": "src", "status": "error", "lines": 2, "exit_code": 1})

    def test_declined_is_distinct_from_command_failure(self):
        item = dict(type="command_execution", id="denied", command="cat report.py")
        self.send(dict(type="item.started", item=item))
        self.send(dict(type="item.completed", item=dict(item, status="declined", exit_code=1)))
        self.assertEqual(self.facts()[-1], dict(title="Read", target="report.py", status="error", blocked=True))

    def test_sed_read_is_file_name_only(self):
        fact = self.command("/bin/zsh -lc \"sed -n '1,200p' /work/app/events.py\"", "x\ny\nz")
        self.assertEqual(fact, {"title": "Read", "target": "events.py", "status": "done", "lines": 3})

    def test_cat_and_head(self):
        self.assertEqual(self.command("cat src/main.py")["target"], "main.py")
        self.assertEqual(self.command("head -n 20 README.md", item_id="c2")["target"], "README.md")

    def test_tests(self):
        self.assertEqual(self.command("/bin/zsh -lc 'cd app && python -m pytest -q'")["title"], "Run tests")
        self.assertEqual(self.command("npm test", item_id="c2")["target"], "npm")
        self.assertEqual(self.command("bash -lc 'cargo test --all'", item_id="c3")["title"], "Run tests")
        self.assertEqual(self.command("npx vitest run", item_id="c4")["target"], "vitest")

    def test_git_shows_subcommand_not_message(self):
        fact = self.command("git commit -m 'fix the login flow'")
        self.assertEqual((fact["title"], fact["target"]), ("Git", "commit"))
        self.assertNotIn("login", json.dumps(self.facts()))

    def test_list(self):
        self.assertEqual(self.command("ls -la src")["title"], "List")
        self.assertEqual(self.command("rg --files", item_id="c2")["title"], "List")

    def test_heredoc_write(self):
        fact = self.command("/bin/zsh -lc \"cat > notes.txt <<'EOF'\nhello\nEOF\"")
        self.assertEqual((fact["title"], fact["target"]), ("Write", "notes.txt"))

    def test_unknown_and_unparseable(self):
        self.assertEqual(self.command("frobnicate --all")["title"], "Run command")
        self.assertEqual(self.command("echo 'unterminated", item_id="c2")["title"], "Run command")

    def test_argv_list(self):
        self.assertEqual(self.command(["/bin/bash", "-lc", "pytest tests"])["title"], "Run tests")

    def test_running_then_turn_boundary(self):
        self.send({"type": "item.started", "item": {"id": "c9", "type": "command_execution", "command": "ls"}})
        self.assertEqual(self.facts()[-1]["status"], "running")
        self.send({"type": "turn.failed"})
        self.assertEqual(self.facts()[-1]["status"], "unknown")

    def test_no_leak(self):
        self.command("curl -H 'Authorization: Bearer abc123' https://example.invalid/x")
        self.command("rg 'customer-name' /Users/someone/private/repo", item_id="c2")
        self.command("cat /Users/someone/.ssh/id_ed25519", item_id="c3")
        self.command("cat secret_notes.txt", item_id="c4")
        text = json.dumps(self.facts())
        for fragment in ("Bearer", "abc123", "example", "customer", "someone", "private", "id_ed25519", "secret"):
            self.assertNotIn(fragment, text)
        self.assertEqual([fact["title"] for fact in self.facts()], ["Fetch", "Search", "Read", "Read"])


class CodexFileChanges(Base):
    def complete(self, changes, status="completed"):
        self.send({"type": "item.completed",
                   "item": {"id": "f1", "type": "file_change", "changes": changes, "status": status}})
        return self.facts()[-1]

    def test_unified_diff_and_added_file(self):
        diff = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1,3 +1,4 @@\n line\n-old\n+new\n+more\n line\n"
        fact = self.complete([{"path": "/w/src/a.py", "kind": "update", "diff": diff},
                              {"path": "/w/b.txt", "kind": "add", "diff": "x\ny\n"}])
        self.assertEqual(fact, {"title": "Edit", "target": "2 files", "added": 4, "removed": 1, "status": "done"})

    def test_single_file(self):
        fact = self.complete([{"path": "src/app.py", "kind": "update", "diff": "@@ -2 +2 @@\n-a\n+b\n"}])
        self.assertEqual(fact, {"title": "Edit", "target": "app.py", "added": 1, "removed": 1, "status": "done"})

    def test_truncated_or_missing_diff_has_no_counts(self):
        fact = self.complete([{"path": "src/app.py", "kind": "update", "diff": "@@ -1,3 +1,3 @@\n-a\n+b\n"}])
        self.assertNotIn("added", fact)
        self.setUp()
        fact = self.complete([{"path": "src/app.py", "kind": "update"}, {"path": "b.py", "kind": "update",
                                                                         "diff": "@@ -1 +1 @@\n-a\n+b\n"}])
        self.assertNotIn("added", fact)

    def test_failed_change(self):
        fact = self.complete([{"path": "a.py", "kind": "update", "diff": "@@ -1 +1 @@\n-a\n+b\n"}], "failed")
        self.assertEqual(fact["status"], "error")
        self.assertNotIn("added", fact)

    def test_sensitive_path_and_kinds(self):
        fact = self.complete([{"path": "/w/.env", "kind": "add", "diff": "A=1\n"}])
        self.assertEqual(fact["title"], "Write")
        self.assertNotIn("target", fact)

    def test_malformed(self):
        for changes in ("nope", [1, 2], [{"path": 5}], [{"path": "a.py", "kind": [], "diff": 7}]):
            self.setUp()
            fact = self.complete(changes)
            self.assertEqual(fact["title"], "Edit")
            self.assertNotIn("added", fact)


class ClaudeTools(Base):
    def test_read(self):
        self.tool_use("Read", {"file_path": "/Users/someone/proj/src/app.py"})
        self.assertEqual(self.facts(), [{"title": "Read", "target": "app.py", "status": "running"}])
        self.tool_result("     1\tfoo\n     2\tbar\n")
        self.assertEqual(self.facts(), [{"title": "Read", "target": "app.py", "status": "done", "lines": 2}])

    def test_read_num_lines(self):
        self.tool_use("Read", {"file_path": "a.py"})
        self.tool_result("x", meta={"type": "text", "file": {"numLines": 40}})
        self.assertEqual(self.facts()[0]["lines"], 40)

    def test_edit_structured_patch(self):
        self.tool_use("Edit", {"file_path": "/p/src/app.py", "old_string": "a\nb", "new_string": "a\nc\nd"})
        self.tool_result("ok", meta={"structuredPatch": [{"lines": [" a", "-b", "+c", "+d"]}]})
        self.assertEqual(self.facts()[0], {"title": "Edit", "target": "app.py", "status": "done",
                                           "added": 2, "removed": 1})

    def test_edit_fallback_and_replace_all(self):
        self.tool_use("Edit", {"file_path": "x.py", "old_string": "a\nb", "new_string": "a\nc\nd"})
        self.tool_result("ok")
        self.assertEqual((self.facts()[0]["added"], self.facts()[0]["removed"]), (2, 1))
        self.setUp()
        self.tool_use("Edit", {"file_path": "x.py", "old_string": "a", "new_string": "b", "replace_all": True})
        self.tool_result("ok")
        self.assertNotIn("added", self.facts()[0])

    def test_edit_error(self):
        self.tool_use("Edit", {"file_path": "x.py", "old_string": "a", "new_string": "b"})
        self.tool_result("String not found", is_error=True)
        self.assertEqual(self.facts()[0], {"title": "Edit", "target": "x.py", "status": "error"})

    def test_write_create(self):
        self.tool_use("Write", {"file_path": "docs/new.md", "content": "1\n2\n3\n"})
        self.tool_result("ok", meta={"type": "create", "structuredPatch": []})
        self.assertEqual(self.facts()[0], {"title": "Write", "target": "new.md", "status": "done",
                                           "added": 3, "removed": 0})

    def test_write_without_evidence(self):
        self.tool_use("Write", {"file_path": "docs/new.md", "content": "1\n"})
        self.tool_result("ok")
        self.assertNotIn("added", self.facts()[0])

    def test_meta_ignored_with_several_results(self):
        self.tool_use("Read", {"file_path": "a.py"}, "t1")
        self.tool_use("Read", {"file_path": "b.py"}, "t2")
        self.send({"type": "user", "tool_use_result": {"file": {"numLines": 99}}, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "x"},
            {"type": "tool_result", "tool_use_id": "t2", "content": [{"type": "text", "text": "y\nz"}]}]}})
        self.assertEqual([fact["lines"] for fact in self.facts()], [1, 2])

    def test_bash_and_others(self):
        self.tool_use("Bash", {"command": "cd /repo && git status"}, "t1")
        self.tool_use("Grep", {"pattern": "password"}, "t2")
        self.tool_use("Glob", {"pattern": "**/*.py"}, "t3")
        self.tool_use("mcp__srv__lookup", {"q": "x"}, "t4")
        self.tool_use("Bash", {"command": 42}, "t5")
        titles = [(fact["title"], fact.get("target")) for fact in self.facts()]
        self.assertEqual(titles, [("Git", "status"), ("Search", None), ("List", None), ("Tool", "lookup"),
                                  ("Shell", None)])
        self.assertNotIn("password", json.dumps(self.facts()))

    def test_unconfirmed_after_result(self):
        self.tool_use("Bash", {"command": "pytest"})
        self.send({"type": "result"})
        self.assertEqual(self.facts()[0]["status"], "unknown")
        self.tool_result("late")
        self.assertEqual(self.facts()[0]["status"], "unknown")

    def test_malformed_events(self):
        for event in ({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "z", "name": ["x"],
                                                                     "input": "s"}]}},
                      {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "z",
                                                                "is_error": "yes", "content": 5}]}},
                      {"type": "item.completed", "item": {"id": "q", "type": ["x"]}},
                      {"type": "item.started", "item": {"id": "w", "type": "command_execution",
                                                        "command": ["bad", 1]}},
                      {"type": "item.completed", "item": {"id": "w", "type": "command_execution",
                                                          "exit_code": True, "aggregated_output": 5}}):
            self.send(event)
        self.assertEqual(self.facts(), [{"title": "Tool", "status": "unknown"},
                                        {"title": "Run command", "status": "done"}])


class Alignment(Base):
    def test_same_order_and_length_as_labels(self):
        self.tool_use("Read", {"file_path": "a.py"}, "t1")
        self.send({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "p", "name": "TodoWrite", "input": {"todos": []}}]}})
        self.tool_use("Bash", {"command": "ls"}, "t2")
        labels = events.activity_snapshot(self.chat)[0][self.rid]
        facts = self.facts()
        self.assertEqual(len(labels), len(facts))
        self.assertEqual([fact["title"] for fact in facts], ["Read", "List"])
        self.assertEqual(events.action_facts("chat-facts-none"), {})


class Plan(Base):
    def test_codex_statuses_kept(self):
        self.send({"type": "item.updated", "item": {"id": "p", "type": "todo_list", "items": [
            {"text": "A", "completed": True}, {"text": "B", "completed": False},
            {"text": "C", "completed": False, "status": "in_progress"}, {"text": "D", "status": "inProgress"}]}})
        plan = events.read(self.rid)["plan"]
        self.assertEqual([step["status"] for step in plan], ["completed", "pending", "in_progress", "in_progress"])

    def test_claude_statuses(self):
        self.send({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "p", "name": "TodoWrite",
                   "input": {"todos": [{"content": "A", "status": "completed"},
                                       {"content": "B", "status": "in_progress"},
                                       {"content": "C", "status": "pending"},
                                       {"content": "D", "status": "bogus"}]}}]}})
        self.assertEqual([step["status"] for step in events.read(self.rid)["plan"]],
                         ["completed", "in_progress", "pending"])


if __name__ == "__main__":
    unittest.main()
