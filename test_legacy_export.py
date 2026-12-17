"""Synthetic public CLI JSON only. No account, CLI process, or real conversations."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import core
import import_history
import legacy_export as legacy

STAMP = 1_760_000_000_000


def page(*items, cursor=None):
    rows = [{"id": sid, "agentId": name, "title": "Example", "permissionMode": "unused",
             "path": "/not-exported", "host": "not-exported"} for sid, name in items]
    return {"v": 1, "ok": True, "kind": "session_list",
            "data": {"sessions": rows, "hasNext": cursor is not None, "nextCursor": cursor}}


def history(sid, *messages):
    rows = [{"id": str(i), "createdAt": STAMP + i, "role": role, "kind": kind, "text": text}
            for i, (role, kind, text) in enumerate(messages)]
    return {"v": 1, "ok": True, "kind": "session_history",
            "data": {"sessionId": sid, "format": "compact", "messages": rows}}


class LegacyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.out = self.root / "new"
        cli = patch.object(legacy.subprocess, "run", side_effect=AssertionError("No subprocess in offline tests"))
        self.run_cli = cli.start()
        self.addCleanup(cli.stop)

    def invoke(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = legacy.main([*map(str, args), "--output", str(self.out)])
        return code, buf.getvalue()

    def store(self, filename, data):
        (self.source / filename).write_text(json.dumps(data))

    def test_roundtrip_two_providers_private_idempotent(self):
        self.store("list-1.json", page(("id-cx", "codex"), ("id-cl", "claude")))
        self.store("history-1.json", history("id-cx", ("user", "text", "Hello"),
                                            ("agent", "codex", "one"), ("agent", "codex", "two"),
                                            ("user", "text", "Follow-up")))
        self.store("history-2.json", history("id-cl", ("user", "text", "Café opening hours"), ("agent", "output", "Yes")))
        code, result = self.invoke("--offline", self.source)
        self.assertEqual(code, 0, result)
        self.assertNotIn("Café", result)
        target = self.out / "history-0001.json"
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        raw = target.read_text()
        self.assertNotIn("not-exported", raw)
        self.assertNotIn("permissionMode", raw)
        payload = json.loads(raw)
        self.assertEqual("one\n\ntwo", payload["chats"][0]["messages"][0]["reply"])
        self.assertIsNone(payload["chats"][0]["messages"][1]["reply"])
        state = self.root / "state"
        core.Chat(state, lambda *args: self.fail()).close()
        with closing(sqlite3.connect(state / "chat.sqlite3")) as db:
            self.assertEqual(import_history.import_history(db, payload)["imported"], 2)
            self.assertEqual(import_history.import_history(db, payload)["skipped"], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 3)
        self.run_cli.assert_not_called()

    def test_mock_read_only_commands_pagination_and_limits(self):
        payloads = [page(("a", "codex"), cursor="p2"), page(("b", "claude")),
                    history("a", *(("user", "text", "sample") for _ in range(250))),
                    history("b", ("user", "text", "hello"))]
        self.run_cli.side_effect = [legacy.subprocess.CompletedProcess([], 0, json.dumps(p).encode()) for p in payloads]
        code, text = self.invoke("--read-cli")
        self.assertEqual(code, 2, text)
        self.assertEqual(json.loads(text)["at_history_limit"], 1)
        args = [call.args[0] for call in self.run_cli.call_args_list]
        self.assertEqual([cmd[1:3] for cmd in args], [["session", "list"]]*2 + [["session", "history"]]*2)
        self.assertIn("p2", args[1])
        self.assertTrue(all("--json" in cmd for cmd in args))
        self.assertTrue(all(call.kwargs["stderr"] == legacy.subprocess.DEVNULL for call in self.run_cli.call_args_list))

    def test_only_text_and_no_guessed_provider(self):
        sessions = page(("one", "claude"), ("other", "unknown"), ("shared", "codex"), ("missing", "codex"))
        sessions["data"]["sessions"][2]["share"] = {"accessLevel": "view"}
        self.store("list.json", sessions)
        self.store("history.json", history("one", ("agent", "text", "orphan"),
                                           ("user", "text", "question"), ("agent", "event", "internal"),
                                           ("agent", "acp", "public reply")))
        code, output = self.invoke("--offline", self.source)
        self.assertEqual(code, 2)
        self.assertNotIn("question", output)
        payload = json.loads((self.out / "history-0001.json").read_text())
        self.assertEqual(len(payload["chats"]), 1)
        self.assertEqual(payload["chats"][0]["messages"][0]["reply"], "public reply")
        self.assertNotIn("internal", str(payload))

    def test_mismatch_and_cli_error_never_print_private_content(self):
        self.run_cli.side_effect = [
            legacy.subprocess.CompletedProcess([], 0, json.dumps(page(("wanted", "codex"))).encode()),
            legacy.subprocess.CompletedProcess([], 0, json.dumps(history("different", ("user", "text", "private"))).encode())]
        code, result = self.invoke("--read-cli")
        self.assertNotEqual(code, 0)
        self.assertNotIn("private", result)
        self.assertFalse(list(self.out.glob("history-*.json")))

    def test_no_overwrites_or_implicit_live_calls(self):
        self.out.mkdir()
        original = self.out / "history-0001.json"
        original.write_text("unchanged")
        self.assertEqual(self.invoke("--read-cli")[0], 1)
        self.assertEqual(original.read_text(), "unchanged")
        self.run_cli.assert_not_called()

    def test_batch_boundary_and_archived_list(self):
        payloads = [page(("a", "codex")), page(("b", "claude")),
                    history("a", ("user", "text", "one")), history("b", ("user", "text", "two"))]
        self.run_cli.side_effect = [legacy.subprocess.CompletedProcess([], 0, json.dumps(p).encode()) for p in payloads]
        with patch.object(import_history, "MAX_MESSAGES", 1):
            code, result = self.invoke("--read-cli", "--include-archived")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(result)["files"], 2)
        self.assertEqual(len(list(self.out.glob("history-*.json"))), 2)
        self.assertNotIn("--archived", self.run_cli.call_args_list[0].args[0])
        self.assertIn("--archived", self.run_cli.call_args_list[1].args[0])

    def test_bad_response_is_sanitized_and_not_retried(self):
        self.run_cli.side_effect = [legacy.subprocess.CompletedProcess([], 1, b'{"error":"unprinted"}', b'unprinted')]
        code, result = self.invoke("--read-cli")
        self.assertEqual(code, 1)
        self.assertNotIn("unprinted", result)
        self.assertFalse(self.out.exists())
        self.run_cli.assert_called_once()

    def test_bad_time_and_duplicate_row_ids_are_not_invented(self):
        self.store("list.json", page(("one", "claude"), ("two", "codex")))
        first = history("one", ("user", "text", "one"))
        first["data"]["messages"][0]["createdAt"] = 0
        second = history("two", ("user", "text", "two"), ("agent", "text", "reply"))
        second["data"]["messages"][1]["id"] = "0"
        self.store("history1.json", first)
        self.store("history2.json", second)
        code, result = self.invoke("--offline", self.source)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(result)["unavailable_or_invalid"], 2)
        self.assertFalse(self.out.exists())

    def test_ui_batch_counts_real_utf8_bytes_and_json_escaping(self):
        self.store("list.json", page(("one", "claude"), ("two", "codex")))
        text = 'ř"\\' * 100
        for index, sid in enumerate(["one", "two"]):
            self.store(f"history{index}.json", history(sid, ("user", "text", text)))
        with patch.object(legacy, "UI_BATCH", 1000), patch.object(legacy, "UI_MAX", 1050):
            code, result = self.invoke("--offline", self.source)
        self.assertEqual(code, 0, result)
        self.assertEqual(json.loads(result)["files"], 2)
        for file in self.out.glob("history-*.json"):
            self.assertLessEqual(file.stat().st_size, 1000)
            self.assertEqual(json.loads(file.read_text())["chats"][0]["messages"][0]["text"], text)

    def test_one_large_chat_keeps_identity_and_is_marked_offline(self):
        self.store("list.json", page(("one", "claude"), ("two", "codex")))
        self.store("history1.json", history("one", ("user", "text", "large"), ("agent", "text", "á" * 1000)))
        self.store("history2.json", history("two", ("user", "text", "small")))
        with patch.object(legacy, "UI_BATCH", 950), patch.object(legacy, "UI_MAX", 1000):
            code, result = self.invoke("--offline", self.source)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(result)["offline_only_files"], 1)
        marked = self.out / "history-0001-offline-only.json"
        single = json.loads(marked.read_text())["chats"]
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0]["messages"][0]["reply"], "á" * 1000)
        self.assertLess((self.out / "history-0002.json").stat().st_size, 1000)

    def test_no_cursor_loop(self):
        self.run_cli.side_effect = [legacy.subprocess.CompletedProcess([], 0, json.dumps(page(cursor="again")).encode())]*2
        code, result = self.invoke("--read-cli")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.run_cli.call_args_list), 2)
        self.assertNotIn("again", result)


if __name__ == "__main__":
    unittest.main()
