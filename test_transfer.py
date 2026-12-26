"""Synthetic migration and continuation. No external CLI, credentials, or personal state."""
import tempfile
import time
import unittest
from pathlib import Path
import core
import mobile
import migrate_sessions as migrate


def item(n, role=None):
    return dict(id=str(n), role=role or ("user" if n % 2 else "assistant"),
                seq=n, text=f"number {n}", createdAt=1000000000000 + n)


def meta():
    return dict(id="old", title="Example", updatedAt=1500000000000, archivedAt=1234, agentId="codex")


class Transfer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "state"
        self.db = migrate.database(self.root)
        self.addCleanup(self.db.close)
        self.row = meta()
        self.cid = migrate.key(self.row)
        self.calls = []

    def app(self):
        def fake(name, prompt, history, image, cancel):
            self.calls.append(history)
            return "OK"
        app = core.Chat(self.root, fake)
        self.addCleanup(app.close)
        return app

    def test_paged_import_with_empty_middle_page(self):
        source = [item(n) for n in range(1, 299)]
        calls = []
        def page(sid, cursor):
            calls.append(cursor)
            items, after = {None: (source[200:], "b"), "b": ([], "c"),
                            "c": (source[100:200], "d"), "d": (source[:100], None)}[cursor]
            return dict(hasMore=bool(after), nextCursor=after, items=items)
        messages, pages = migrate.read(self.row, page)
        self.assertEqual((messages, pages, len(calls)), (source, 4, 4))
        migrate.save(self.db, self.row, messages, pages)
        migrate.save(self.db, self.row, messages, pages)
        self.assertEqual(migrate.audit(self.db, [self.row])["messages"], 298)
        app = self.app()
        self.assertIs(app.list_chats()["chats"][0]["archived"], True)
        path = "/api/chats/" + self.cid + "/page/40"
        last = mobile.chat_route(app, path, None)
        self.assertEqual(last["earlier_count"], 109)
        self.assertTrue(last["archived"])
        earlier = mobile.chat_route(app, path + "/" + last["messages"][0]["request_id"], None)
        self.assertEqual(earlier["messages"][-1]["reply"], "number 218")
        self.assertEqual(last["messages"][0]["text"], "number 219")
        self.assertFalse(app.busy())
        self.assertFalse(self.calls)

    def test_invalid_page_never_commits(self):
        for page in [dict(items=[], hasMore=True, nextCursor="again"),
                     dict(items=[item(1), item(1)], hasMore=False),
                     dict(items=[dict(item(1), truncated=True)], hasMore=False)]:
            with self.assertRaises(migrate.Incomplete):
                migrate.read(self.row, lambda *args: page)
        self.assertEqual(self.db.execute("SELECT count(*) FROM chats").fetchone()[0], 0)

    def test_unmatched_and_empty_are_inert_and_branchable(self):
        source = [item(1, "assistant"), item(2, "user"), item(3), item(4)]
        migrate.save(self.db, self.row, source, 1)
        empty = dict(self.row, id="empty")
        migrate.save(self.db, empty, [], 1)
        app = self.app()
        self.assertEqual(app.detail(migrate.key(empty))["messages"], [])
        branch = app.branch({"chat_id": self.cid}, 40)
        self.assertEqual([m["status"] for m in branch["messages"]], ["done","imported","done"])
        self.assertFalse(self.calls)
        app.submit(dict(chat_id=self.cid, provider="codex", text="Continue", request_id="continue"))
        self.wait(app)
        self.assertEqual(self.calls, [[("", "number 1"), ("number 2", ""), ("number 3", "number 4")]])
        with self.assertRaisesRegex(migrate.Incomplete, "local_continuation"):
            migrate.save(self.db, self.row, source + [item(5)], 1)
        self.assertEqual(len(app.detail(self.cid)["messages"]), 4)

    def wait(self, app):
        end = time.monotonic() + 2
        while app.busy() and time.monotonic() < end:
            time.sleep(.005)
        self.assertFalse(app.busy())

    def test_oversized_context_and_incremental_refresh(self):
        source = [item(1), dict(item(2), text="x"*80000 + "end")]
        migrate.save(self.db, self.row, [], 1)
        migrate.save(self.db, self.row, source, 1)
        with self.assertRaisesRegex(migrate.Incomplete, "source_changed"):
            migrate.save(self.db, self.row, [item(1), item(2)], 1)
        app = self.app()
        app.submit(dict(chat_id=self.cid, provider="codex", text="Continue", request_id="continue"))
        self.wait(app)
        self.assertEqual(self.calls, [])
        before, blocked = app.detail(self.cid)["messages"]
        self.assertEqual(before["text"], "number 1")
        self.assertEqual(before["reply"], source[1]["text"])
        self.assertEqual(blocked["status"], "error")
        self.assertIn("64,000", blocked["error"])
        app.submit(dict(chat_id=self.cid, provider="codex", text="Continue without memory", request_id="retry"))
        self.wait(app)
        self.assertEqual(self.calls, [[]])

    def test_invalid_cursor_and_page_roll_back_edit(self):
        migrate.save(self.db, self.row, [item(1), item(2)], 1)
        app = self.app()
        with self.assertRaises(core.Problem):
            app.detail(self.cid, 40, "unknown")
        with self.assertRaises(core.Problem):
            app.edit(self.cid, {"title": "Bad"}, 201)
        with self.assertRaises(core.Problem):
            app.branch({"chat_id": self.cid}, 0)
        self.assertEqual([c["title"] for c in app.list_chats()["chats"]], ["Example"])
