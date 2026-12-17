"""Maintenance loop tests on synthetic temporary databases. No provider or account is used."""

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import core
import loops


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("Timed out")
        time.sleep(.005)


def every(seconds):
    return patch.object(loops, "CHECKS", {k: (name, seconds, check) for k, (name, _, check) in loops.CHECKS.items()})


class LoopsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "data"
        self.calls = []
        self.release = threading.Event()
        self.chat = core.Chat(self.root, self.fake)
        self.addCleanup(self.chat.close)
        self.addCleanup(self.release.set)

    def fake(self, name, text, history, image, cancel):
        self.calls.append(text)
        if text.startswith("wait"):
            self.release.wait(5)
        return "reply " + text

    def install(self, chat=None):
        controller = loops.install(SimpleNamespace(chat=chat or self.chat))
        self.addCleanup(controller.close)
        wait_for(lambda: all(loop["last_run"] for loop in controller.status()["loops"]))
        return controller

    def run_loop(self, controller, key):
        loop = next(loop for loop in controller.run(key)["loops"] if loop["id"] == key)
        return loop["result"], loop["repairs"]

    def sql(self, query, args=()):
        with self.chat.lock, self.chat.db:
            return [tuple(row) for row in self.chat.db.execute(query, args)]

    def send(self, rid, text, cid=None, provider="codex"):
        return self.chat.submit({"request_id": rid, "chat_id": cid, "provider": provider, "text": text})["chat_id"]

    def status_of(self, rid):
        return self.sql("SELECT status FROM turns WHERE request_id=?", (rid,))[0][0]

    def finish(self, rid):
        wait_for(lambda: self.status_of(rid) == "done")

    def test_interface(self):
        before = time.time_ns() // 1_000_000
        controller = self.install()
        status = controller.status()
        json.dumps(status)
        self.assertEqual(["database", "drafts", "turns", "access"], [loop["id"] for loop in status["loops"]])
        for loop in status["loops"]:
            self.assertEqual({"id", "name", "enabled", "interval", "last_run", "result", "repairs"}, set(loop))
            self.assertGreaterEqual(loop["last_run"], before)
            self.assertEqual((True, 0), (loop["enabled"], loop["repairs"]))
        self.assertEqual(["Healthy", "No stale drafts", "No stuck messages", "Private"],
                         [loop["result"] for loop in status["loops"]])
        status["loops"][0]["enabled"] = "changed"
        self.assertIs(True, controller.status()["loops"][0]["enabled"])
        for call in (lambda: controller.run("nope"), lambda: controller.configure("nope", True),
                     lambda: controller.configure("drafts", "yes")):
            self.assertRaises(ValueError, call)

    def test_restores_missing_indexes_exactly(self):
        query = "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL ORDER BY name"
        original = self.sql(query)
        self.assertIn("by_chat", dict(original))
        controller = self.install()
        self.sql("DROP INDEX by_chat")
        self.assertEqual(("Restored 1 index", 1), self.run_loop(controller, "database"))
        self.assertEqual(original, self.sql(query))
        for name, _ in original:
            self.sql(f"DROP INDEX {name}")
        self.assertEqual(1 + len(original), self.run_loop(controller, "database")[1])
        self.assertEqual(original, self.sql(query))
        self.assertEqual(("Healthy", 1 + len(original)), self.run_loop(controller, "database"))

    def test_damaged_database_is_reported_and_left_alone(self):
        path = self.root.parent / "damaged.sqlite3"
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE chats(id); CREATE TABLE turns(seq INTEGER PRIMARY KEY, chat_id TEXT, text TEXT);")
        with db:
            db.executemany("INSERT INTO turns(chat_id,text) VALUES ('c',?)", [("synthetic " * 50,)] * 500)
        page = db.execute("PRAGMA page_size").fetchone()[0]
        db.close()
        with path.open("r+b") as file:
            file.seek(page * 20)
            file.write(b"\xff" * page)
        damaged = path.read_bytes()
        db = sqlite3.connect(path, check_same_thread=False)
        self.addCleanup(db.close)
        chat = SimpleNamespace(lock=threading.Condition(), db=db, closed=False, pending={}, executing={}, threads=[])
        # by_chat is missing here, and must stay missing while the file is damaged.
        result, repairs = self.run_loop(self.install(chat), "database")
        self.assertEqual("Problem: database is damaged, nothing was changed", result)
        self.assertEqual((0, damaged), (repairs, path.read_bytes()))

    def test_missing_database_file_is_reported(self):
        controller = self.install()
        (self.root / "chat.sqlite3").rename(self.root / "moved")
        try:
            self.assertEqual(("Problem: database file is missing from disk", 0), self.run_loop(controller, "database"))
        finally:
            (self.root / "moved").rename(self.root / "chat.sqlite3")

    def test_removes_only_proven_stale_drafts(self):
        controller = self.install()
        one = self.send("r1", "First")
        self.finish("r1")
        self.send("r2", "Second", one)
        self.finish("r2")
        two = self.send("r3", "Third")
        self.finish("r3")
        turns = self.sql("SELECT * FROM turns ORDER BY seq")

        def check(cid, text, rid, provider="codex", stale=False):
            self.sql("INSERT OR REPLACE INTO drafts VALUES (?,?,?,?,1)", (cid, text, provider, rid))
            self.run_loop(controller, "drafts")
            kept = self.sql("SELECT * FROM drafts WHERE chat_id=?", (cid,))
            self.assertEqual([] if stale else [(cid, text, provider, rid, 1)], kept)

        check(one, "Second", "r2", stale=True)
        check("", "First", "r1", stale=True)   # Draft of a new chat, opened by this very request.
        check(one, "Second, edited", "r2")
        check(one, "second", "r2")
        check(one, "Second ", "r2")
        check(one, "Second", None)             # Same words typed again, not yet sent.
        check(one, "Second", "never-sent")
        check(one, "Second", "R2")
        check(two, "Second", "r2")             # The request belongs to another chat.
        check("", "Second", "r2")              # r2 did not open a chat.
        check(one, "Second", "r2", "claude")
        self.assertEqual(2, next(l for l in controller.status()["loops"] if l["id"] == "drafts")["repairs"])
        self.assertEqual(turns, self.sql("SELECT * FROM turns ORDER BY seq"))
        self.assertEqual(["First", "Second", "Third"], self.calls)

    def test_drafts_table_is_optional(self):
        controller = self.install()
        self.sql("ALTER TABLE drafts RENAME TO elsewhere")
        self.assertEqual(("Skipped: no compatible drafts table", 0), self.run_loop(controller, "drafts"))
        self.sql("CREATE TABLE drafts (id TEXT, body TEXT)")
        self.assertEqual(("Skipped: no compatible drafts table", 0), self.run_loop(controller, "drafts"))

    def test_releases_stuck_turn_without_touching_live_ones(self):
        controller = self.install()
        stuck = self.send("old", "hello")
        self.finish("old")
        live = self.send("live", "wait live")
        wait_for(lambda: self.status_of("live") == "running")
        self.sql("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status)
                    VALUES ('lost',?,x'00','lost text',0,1,'running')""", (stuck,))
        with self.chat.lock:  # The lock keeps workers from picking up the queued job yet.
            self.send("queued", "queued text")
            self.assertEqual(("Released 1 stuck message", 1), self.run_loop(controller, "turns"))
            self.assertEqual(("queued", "running"), (self.status_of("queued"), self.status_of("live")))
        self.assertEqual([("interrupted", core.INTERRUPTED, "lost text")],
                         self.sql("SELECT status,error,text FROM turns WHERE request_id='lost'"))
        self.release.set()
        for rid in ("live", "queued"):
            self.finish(rid)
        self.send("next", "unblocked", stuck)
        self.finish("next")
        self.assertEqual([("reply wait live",)], self.sql("SELECT reply FROM turns WHERE chat_id=?", (live,)))
        self.assertNotIn("lost text", self.calls)
        self.assertEqual(("No stuck messages", 1), self.run_loop(controller, "turns"))

    def test_reports_dead_worker(self):
        controller = self.install()
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        with patch.object(self.chat, "threads", [*self.chat.threads, dead]):
            self.assertEqual(("Problem: a reply worker stopped, restart the app", 0), self.run_loop(controller, "turns"))

    def test_restores_private_permissions(self):
        controller = self.install()
        self.root.chmod(0o755)
        (self.root / "chat.sqlite3").chmod(0o644)
        self.assertEqual(("Restricted 2 items to your account", 2), self.run_loop(controller, "access"))
        self.assertEqual([0o700, 0o600], [p.stat().st_mode & 0o777 for p in (self.root, self.root / "chat.sqlite3")])
        self.assertEqual(("Private", 2), self.run_loop(controller, "access"))

    def test_repairs_automatically_and_respects_disable(self):
        def has_index():
            return bool(self.sql("SELECT 1 FROM sqlite_master WHERE name='by_chat'"))
        with every(.02):
            controller = self.install()
        self.sql("DROP INDEX by_chat")
        wait_for(has_index)
        controller.configure("database", False)
        time.sleep(.1)  # Let a pass that was already under way finish.
        self.sql("DROP INDEX by_chat")
        time.sleep(.15)
        self.assertFalse(has_index())
        self.assertIs(False, controller.status()["loops"][0]["enabled"])
        self.assertEqual("Restored 1 index", self.run_loop(controller, "database")[0])  # Manual run still works.
        self.sql("DROP INDEX by_chat")
        controller.configure("database", True)
        wait_for(has_index)

    def test_guards(self):
        controller = self.install()
        self.sql("DROP INDEX by_chat")
        held, done = threading.Event(), threading.Event()

        def hold():
            with self.chat.lock:
                held.set()
                done.wait(5)
        holder = threading.Thread(target=hold)
        holder.start()
        held.wait(5)
        with patch.object(loops, "LOCK_WAIT", .02):
            self.assertEqual(("Skipped: app is busy", 0), self.run_loop(controller, "database"))
        done.set()
        holder.join()

        with self.chat.lock:
            self.chat.db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES ('x','x','codex',1)")
            self.assertEqual("Skipped: another write is open", self.run_loop(controller, "drafts")[0])
            self.chat.db.rollback()
        self.assertEqual([], self.sql("SELECT id FROM chats"))

        self.sql("""WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<20000)
                    INSERT INTO workspaces SELECT 'w'||i, '/synthetic/'||i FROM n""")
        with patch.object(loops, "BUDGET", -1):
            self.assertEqual(("Incomplete: stopped to keep the app responsive", 0), self.run_loop(controller, "database"))
        # The time limit must not leak into the app's own queries.
        self.assertEqual([(20000,)], self.sql("SELECT count(*) FROM workspaces WHERE path LIKE '%synthetic%'"))
        self.assertEqual("Restored 1 index", self.run_loop(controller, "database")[0])

        with patch.dict(controller.checks, drafts=("", 60, lambda *args: 1 / 0)):
            self.assertEqual("Failed: ZeroDivisionError", self.run_loop(controller, "drafts")[0])
        self.chat.interrupt()
        self.assertTrue(self.run_loop(controller, "database")[0].startswith("Skipped: chat is closed"))

    def test_server_traffic_and_shutdown(self):
        server = core.make_server(state_dir=self.root.parent / "server", provider=self.fake, port=0)
        with every(.001):
            controller = loops.install(server)
        chat, errors = server.chat, []

        def talk(number):
            try:
                cid = None
                for step in range(5):
                    rid = f"m{number}-{step}"
                    cid = chat.submit({"request_id": rid, "chat_id": cid, "provider": "codex", "text": rid})["chat_id"]
                    chat.save_draft({"chat_id": cid, "text": "next", "provider": "codex", "request_id": None})
                    wait_for(lambda: all(m["status"] == "done" for m in chat.detail(cid)["messages"]))
            except BaseException as exc:
                errors.append(exc)
        people = [threading.Thread(target=talk, args=(n,)) for n in range(4)]
        for person in people:
            person.start()
        for person in people:
            person.join()
        status = controller.status()["loops"]
        server.server_close()  # Safe even when the loops are closed late.
        late = controller.run("database")["loops"][0]["result"]
        controller.close()
        controller.close()
        self.assertEqual([], errors)
        self.assertEqual(sorted(f"m{n}-{s}" for n in range(4) for s in range(5)), sorted(self.calls))
        self.assertEqual(0, sum(loop["repairs"] for loop in status), status)
        self.assertTrue(late.startswith("Skipped"), late)
        self.assertFalse(controller.thread.is_alive())
        db = sqlite3.connect(self.root.parent / "server" / "chat.sqlite3")
        self.addCleanup(db.close)
        self.assertEqual([("next", 4)], db.execute("SELECT text,count(*) FROM drafts GROUP BY text").fetchall())


if __name__ == "__main__":
    unittest.main()
