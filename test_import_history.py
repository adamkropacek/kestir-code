"""History import tests. Synthetic conversations only, in memory or in a temporary folder."""

import contextlib
import copy
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import core
import import_history as history
from import_history import HistoryConflict, HistoryError, import_history as run

T = 1_750_000_000_000
# The core tables plus columns that a later core version may add.
SCHEMA = """
    PRAGMA foreign_keys=ON;
    CREATE TABLE chats (id TEXT PRIMARY KEY, archived INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL,
        provider TEXT NOT NULL, updated_at INTEGER NOT NULL, note TEXT NOT NULL DEFAULT 'x');
    CREATE TABLE turns (seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
        chat_id TEXT NOT NULL REFERENCES chats(id), digest BLOB NOT NULL, text TEXT NOT NULL,
        has_image INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL, reply TEXT, error TEXT,
        effort TEXT NOT NULL DEFAULT 'auto');
    INSERT INTO chats(id,title,provider,updated_at) VALUES ('native','Native','codex',5);
    INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
        VALUES ('r1','native',x'00','native text',0,5,'done','native reply');
"""


def message(text, reply="ok", at=T):
    return {"text": text, "reply": reply, "created_at": at}


def chat(source="a", provider="codex", title="Žluťoučký kůň", messages=None):
    return {"id": source, "title": title, "provider": provider,
            "messages": messages or [message("first", "one", T + 9), message("second", "two", T), message("third", "three", T + 5)]}


def payload(*chats):
    return {"version": 1, "chats": list(chats) or [chat()]}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def dump(self):
        return list(self.db.iterdump())

    def refused(self, data, kind=HistoryError):
        before = self.dump()
        with self.assertRaises(kind) as caught:
            run(self.db, data)
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.dump(), before)
        return str(caught.exception)

    def test_adds_rows_in_order_and_keeps_existing(self):
        native = [tuple(r) for r in self.db.execute("SELECT * FROM turns")]
        self.assertEqual(run(self.db, payload(chat(), chat(provider="claude"))), {"imported": 2, "skipped": 0})
        self.assertFalse(self.db.in_transaction)
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT * FROM turns WHERE chat_id='native'")], native)
        codex, claude = self.db.execute("SELECT * FROM chats WHERE id<>'native' ORDER BY rowid")
        self.assertNotEqual(codex["id"], claude["id"])
        self.assertEqual((codex["title"], codex["provider"], codex["updated_at"], codex["archived"], codex["note"]),
                         ("Žluťoučký kůň", "codex", T + 9, 0, "x"))
        rows = self.db.execute("SELECT * FROM turns WHERE chat_id=? ORDER BY seq", (codex["id"],)).fetchall()
        self.assertEqual([(r["text"], r["reply"], r["created_at"]) for r in rows],
                         [("first", "one", T + 9), ("second", "two", T), ("third", "three", T + 5)])
        self.assertEqual({(r["status"], r["error"], r["has_image"], r["effort"]) for r in rows}, {("done", None, 0, "auto")})
        for value in [codex["id"], *(r["request_id"] for r in rows)]:
            self.assertEqual(core.identifier(value), value)

    def test_repeat_is_skipped_even_after_local_changes(self):
        run(self.db, payload())
        cid = self.db.execute("SELECT id FROM chats WHERE id<>'native'").fetchone()[0]
        with self.db:
            self.db.execute("UPDATE chats SET title='Local name', updated_at=? WHERE id=?", (T + 99, cid))
            self.db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status)
                               VALUES ('local',?,x'01','more',0,1,'stopped')""", (cid,))
        before = self.dump()
        self.assertEqual(run(self.db, payload()), {"imported": 0, "skipped": 1})
        self.assertEqual(self.dump(), before)
        self.assertEqual(run(self.db, payload(chat(), chat("b"))), {"imported": 1, "skipped": 1})

    def test_changed_source_is_a_conflict_and_writes_nothing(self):
        run(self.db, payload())
        changes = {
            "title": lambda c: c.update(title="Other"),
            "text": lambda c: c["messages"][1].update(text="changed"),
            "reply": lambda c: c["messages"][1].update(reply="changed"),
            "time": lambda c: c["messages"][1].update(created_at=T + 1),
            "order": lambda c: c["messages"].reverse(),
            "longer": lambda c: c["messages"].append(message("new")),
            "shorter": lambda c: c["messages"].pop(),
        }
        for name, change in changes.items():
            with self.subTest(name):
                changed = chat()
                change(changed)
                self.refused(payload(chat("fresh"), changed), HistoryConflict)

    def test_foreign_message_id_is_a_conflict(self):
        _, turns = history._prepare(payload())[0]
        with self.db:
            self.db.execute("UPDATE turns SET request_id=?", (turns[2][0],))
        self.refused(payload(chat("fresh"), chat()), HistoryConflict)

    def test_database_failure_rolls_back(self):
        self.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON turns WHEN NEW.text='boom'
                           BEGIN SELECT RAISE(ABORT,'synthetic'); END""")
        self.refused(payload(chat("fresh"), chat(messages=[message("boom")])), sqlite3.IntegrityError)

    def test_open_transaction_is_left_alone(self):
        self.db.execute("UPDATE chats SET title='pending'")
        with self.assertRaises(HistoryError):
            run(self.db, payload())
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT title FROM chats").fetchone()[0], "pending")

    def test_invalid_payloads_are_refused_before_writing(self):
        secret = "SYNTHETIC-PRIVATE"

        def at(path, value):
            data = payload(chat("fresh"), chat())
            target = data
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return data

        first = ("chats", 1, "messages", 0)
        bad = [None, [], {}, {"version": 1}, at(("extra",), 1), at(("chats",), []), at(("chats",), {})]
        bad += [at(("version",), v) for v in (True, 1.0, "1", 2, None)]
        bad += [at(("chats", 1), v) for v in (None, [], chat("fresh"), dict(chat(), image="x"))]
        bad += [at(("chats", 1, "id"), v) for v in (None, 1, "", "a b", "a\n", "č", "a" * 201)]
        bad += [at(("chats", 1, "provider"), v) for v in (None, [], "Codex", "other")]
        bad += [at(("chats", 1, "title"), v) for v in (None, " ", "a\nb", "a\0b", "\ud800", secret * 20)]
        bad += [at(("chats", 1, "messages"), v) for v in (None, [], {}, [None])]
        bad += [at(first, v) for v in ({"text": secret}, dict(message(secret), role="user"))]
        bad += [at(first + ("text",), v) for v in (None, 1, "", " \n", secret + "\0", secret + "\ud800", secret * 2000)]
        bad += [at(first + ("reply",), v) for v in (1, "", " ", secret + "\0", "č" * 500_001)]
        bad += [at(first + ("created_at",), v) for v in (None, True, "1", float(T), -1, T // 1000, T * 1000)]
        for index, data in enumerate(bad):
            with self.subTest(index):
                self.assertNotIn(secret, self.refused(data))

    def test_payload_limits(self):
        for name, value in (("MAX_CHATS", 1), ("MAX_MESSAGES", 5), ("MAX_BYTES", 40)):
            with self.subTest(name), patch.object(history, name, value):
                self.refused(payload(chat(), chat("b")))

    def test_input_is_not_modified(self):
        data = payload()
        before = copy.deepcopy(data)
        run(self.db, data)
        self.assertEqual(data, before)


class CoreTest(unittest.TestCase):
    """Against the real core.py schema, with a fake provider."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "state"
        self.file = Path(temporary.name) / "export.json"
        self.file.write_text(json.dumps(payload(chat(messages=[
            message("first", "one"), message("unanswered", None), message("second", "two")]))), encoding="utf-8")
        self.calls, self.called = [], threading.Event()

    def provider(self, name, text, past, image, cancel):
        self.calls.append((name, text, past))
        self.called.set()
        return "fake"

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = history.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_command_and_continued_chat(self):
        self.assertEqual(self.cli(self.file, self.root)[0], 1)
        self.assertFalse(self.root.exists())
        app = core.Chat(self.root, self.provider)
        try:
            code, _, error = self.cli(self.file, self.root)
            self.assertEqual((code, "The app is running" in error), (1, True))
            self.assertEqual(app.list_chats()["chats"], [])
        finally:
            app.close()
        self.assertEqual(json.loads(self.cli(self.file, self.root)[1]), {"imported": 1, "skipped": 0})
        self.assertEqual(json.loads(self.cli(self.file, self.root)[1]), {"imported": 0, "skipped": 1})

        app = core.Chat(self.root, self.provider)
        try:
            summary = app.list_chats()["chats"][0]
            detail = app.detail(summary["id"])
            self.assertEqual([(m["text"], m["reply"], m["status"]) for m in detail["messages"]],
                             [("first", "one", "done"), ("unanswered", None, "interrupted"), ("second", "two", "done")])
            self.assertEqual(self.calls, [])
            app.submit({"request_id": "next", "chat_id": summary["id"], "provider": "codex", "text": "continue"})
            self.assertTrue(self.called.wait(4))
            # Imported requests without a reply have no start time and stay in the UI only.
            self.assertEqual(self.calls, [("codex", "continue", [("first", "one"), ("second", "two")])])
        finally:
            app.close()

    def test_broken_files_are_refused(self):
        core.Chat(self.root, self.provider).close()
        for raw in (b"", b"{", b"\xff", b"[" * 200_000, b'{"version":1,"version":1,"chats":[]}', b'{"version":NaN,"chats":[]}'):
            with self.subTest(raw[:40]):
                self.file.write_bytes(raw)
                code, out, error = self.cli(self.file, self.root)
                self.assertEqual((code, out, "Import failed" in error), (1, "", True))
        with patch.object(history, "MAX_FILE", 3):
            self.assertEqual(self.cli(self.file, self.root)[0], 1)


if __name__ == "__main__":
    unittest.main()
