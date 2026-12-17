"""Synthetic provider events only. No chat database or provider process."""
from collections import OrderedDict, deque
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import events


class ToolTiming(unittest.TestCase):
    def setUp(self):
        self.ms = 1_800_000_000_000
        self.opts = {"chat_id": "chat", "request_id": "turn"}
        clock = SimpleNamespace(time_ns=lambda: self.ms * 1_000_000, monotonic=lambda: self.ms / 1000)
        isolated = patch.multiple(events, _ACTIONS=deque(maxlen=150), _PROGRESS=OrderedDict(), time=clock)
        isolated.start()
        self.addCleanup(isolated.stop)

    def codex(self, phase, key, name="command_execution", **scope):
        item = {"type": name, "id": key, "command": "private-command", "output": "private-output"}
        events.progress(dict(self.opts, **scope), {"type": "item." + phase, "item": item})

    def claude(self, role, *items):
        events.progress(self.opts, {"type": role, "message": {"content": list(items)}})

    def test_codex_parallel_reverse_completion_and_replays(self):
        start = self.ms
        self.codex("started", "a")
        self.ms += 10
        self.codex("started", "a")
        self.codex("started", "b", "collab_tool_call")
        self.ms += 80
        self.codex("completed", "b", "collab_tool_call")
        self.assertEqual(events.activity_snapshot("chat"), (
            {"turn": ["Command", "Subagent"]},
            {"turn": [{"started_at": start, "finished_at": None},
                      {"started_at": start + 10, "finished_at": start + 90}]}))
        self.ms += 110
        self.codex("completed", "b", "collab_tool_call")
        self.codex("completed", "a")
        events.progress(self.opts, {"type": "turn.completed"})
        self.assertEqual(events.tool_timings("chat")["turn"], [
            {"started_at": start, "finished_at": start + 200},
            {"started_at": start + 10, "finished_at": start + 90}])

    def test_claude_requires_corresponding_result(self):
        start = self.ms
        self.claude("assistant", {"type": "tool_use", "name": "Agent", "id": "sub"},
                    {"type": "tool_use", "name": "Read", "id": "read"},
                    {"type": "tool_use", "name": "Write"})
        self.ms += 25
        self.claude("user", {"type": "tool_result", "tool_use_id": "other"}, {"type": "tool_result"})
        self.assertEqual(events.tool_timings("chat"), {"turn": [None, None, None]})
        self.ms += 50
        self.claude("user", {"type": "tool_result", "tool_use_id": "read", "is_error": True})
        self.ms += 25
        self.claude("user", {"type": "tool_result", "tool_use_id": "sub"})
        self.assertEqual(events.visible_activity("chat"), {"turn": ["Subagent", "Read file", "Write file"]})
        self.assertEqual(events.tool_timings("chat"), {"turn": [
            {"started_at": start, "finished_at": start + 100},
            {"started_at": start, "finished_at": start + 75}, None]})

    def test_scope_and_missing_ids(self):
        self.codex("completed", "orphan")
        self.codex("started", "same")
        self.codex("completed", "same", request_id="other")
        self.codex("completed", "same", chat_id="other")
        self.claude("user", {"type": "tool_result", "tool_use_id": "same"})
        for key in (None, "", " ", [], "x" * 257):
            self.codex("started", key)
            self.codex("completed", key)
        self.assertEqual(events.tool_timings("other"), {})
        self.assertEqual(events.tool_timings("chat"), {"turn": [
            {"started_at": self.ms, "finished_at": None}, None, None, None, None, None]})
        events.progress(self.opts, {"type": "turn.failed"})
        self.assertEqual(events.tool_timings("chat"), {"turn": [None] * 6})

    def test_no_arguments_in_memory_or_provider_ids_in_public_views(self):
        self.codex("started", "internal-codex-id")
        self.claude("assistant", {"type": "tool_use", "id": "internal-claude-id", "name": "Bash",
                                  "input": {"command": "private-input"}})
        self.claude("user", {"type": "tool_result", "tool_use_id": "internal-claude-id",
                             "content": "private-result"})
        self.assertNotIn("private-", repr((events._ACTIONS, events._PROGRESS)))
        public = events.activity(), events.read("turn"), events.activity_snapshot("chat")
        self.assertNotIn("internal-", repr(public))
        self.assertEqual(set(public[0][0]), {"chat_id", "request_id", "kind", "created_at", "label"})
        self.ms += 3000
        state = events.read("turn", started=self.ms / 1000 - 4)
        self.assertEqual((state["elapsed_s"], state["silent_s"]), (4, 3))
        self.assertNotIn("_last_output", state)

    def test_desktop_details_are_aligned_and_do_not_include_output(self):
        events.progress(self.opts, {"type": "item.started", "item": {
            "id": "cmd", "type": "command_execution", "command": "/bin/zsh -lc 'git status'",
            "aggregated_output": "private-output"}})
        self.claude("assistant", {"type": "tool_use", "name": "Agent", "input": {"prompt": "private-prompt"}},
                    {"type": "tool_use", "name": "Edit", "input": {
                        "file_path": "src/main.py", "new_string": "private-content"}},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "ls -la"}})
        patch_item = {"type": "file_change", "id": "patch", "changes": [
            {"kind": "add", "path": "notes.md"}, {"kind": "update", "path": ".env"}]}
        for _ in range(2):
            events.progress(self.opts, {"type": "item.completed", "item": patch_item})
        labels, timings, details = events.activity_snapshot("chat", include_details=True)
        self.assertEqual(labels["turn"], ["Command", "Subagent", "Edit file", "Command", "File changes"])
        self.assertIsNone(timings["turn"][-1])
        self.assertEqual(details["turn"], ["git status", "", "src/main.py", "ls -la", "add  notes.md"])
        self.assertNotIn("private-", repr(events._ACTIONS))
        self.assertNotIn("git status", repr((events.activity(), events.read("turn"), events.activity_snapshot("chat"))))
        self.assertEqual(events.activity_snapshot("other", include_details=True)[2], {})

    def test_sensitive_or_oversized_previews_are_omitted(self):
        for command in ("cat .env", "echo API_KEY=private-value", "git clone https://u:private-value@host",
                        "/bin/zsh -lc 'custom-command private-value'", "/bin/zsh -lc 'cat .env'",
                        "bash -c 'curl -H Authorization:private-value'", "echo " + "x " * 2048,
                        "cat file\nprivate-value", {"invalid": True}):
            self.claude("assistant", {"type": "tool_use", "name": "Bash", "input": {"command": command}})
        self.assertFalse(any(events.activity_snapshot("chat", include_details=True)[2]["turn"]))
        self.assertNotIn("private-", repr(events._ACTIONS))

    def test_eviction_does_not_reassign_times(self):
        self.codex("started", "old")
        for n in range(150):
            self.ms += 1
            self.codex("started", str(n), "web_search")
        self.codex("completed", "old")
        labels, timings = events.activity_snapshot("chat")
        self.assertEqual(labels, {"turn": ["Search"] * 150})
        self.assertEqual(timings, {"turn": [{"started_at": self.ms - 149 + n, "finished_at": None}
                                            for n in range(150)]})


if __name__ == "__main__":
    unittest.main()
