import copy
import tempfile
import threading
import unittest
from pathlib import Path

import core

GPT = dict(id="gpt-example", name="GPT Test", efforts=["low", "medium", "ultra"], speeds=["standard", "fast", "ultrafast"])
GPT_BASIC = dict(id="gpt-basic", name="GPT Basic", efforts=["low"], speeds=["standard", "fast"])
CLAUDE = dict(id="claude-example", name="Claude Test", efforts=["medium", "high"])
KEYS = ("provider", "model", "speed", "effort")


def make_fake(calls, started=None, release=None):
    def fake(name, text, history, image, cancel, *, options):
        calls.append(dict(name=name, text=text, history=[tuple(h) for h in history], options=copy.deepcopy(options)))
        if started is not None and len(calls) == 1:
            started.set()
            if not release.wait(5):
                raise RuntimeError("release timeout")
        return "reply-" + text
    return fake


def open_chat(tmp, fake):
    chat = core.Chat(Path(tmp), fake)
    chat.models = [dict(GPT), dict(GPT_BASIC)]
    chat.claude_models = [dict(CLAUDE)]
    return chat


class SwitchQueueTest(unittest.TestCase):
    def wait_idle(self, chat):
        with chat.lock:
            self.assertTrue(chat.lock.wait_for(lambda: not chat.busy(), timeout=5))

    def opts(self, options):
        return {k: options.get(k) for k in ("model", "effort", "speed")}

    def test_queue_switches_provider_and_persists(self):
        calls, started, release = [], threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            chat = open_chat(tmp, make_fake(calls, started, release))
            try:
                cid = chat.submit(dict(request_id="r1", provider="codex", text="first", model="gpt-example", speed="fast", effort="ultra"))["chat_id"]
                self.assertTrue(started.wait(5))
                chat.submit(dict(request_id="r2", chat_id=cid, provider="claude", text="second", model="claude-example", effort="high", speed="standard"))
                chat.submit(dict(request_id="r3", chat_id=cid, provider="codex", text="third", model="gpt-example", speed="standard", effort="low"))
                self.assertEqual(len(calls), 1)
                running = chat.detail(cid)
                self.assertEqual((running["active_provider"], running["active_model"], running["active_speed"]),
                                 ("codex", "gpt-example", "fast"))
                self.assertEqual(running["queued_count"], 2)
                release.set()
                self.wait_idle(chat)
                self.assertEqual([(c["name"], c["text"]) for c in calls], [("codex", "first"), ("claude", "second"), ("codex", "third")])
                self.assertEqual(calls[0]["history"], [])
                self.assertEqual(calls[1]["history"], [("first", "reply-first")])
                self.assertEqual(calls[2]["history"], [("first", "reply-first"), ("second", "reply-second")])
                self.assertEqual(self.opts(calls[0]["options"]), dict(model="gpt-example", effort="ultra", speed="fast"))
                self.assertEqual(self.opts(calls[1]["options"])["model"], "claude-example")
                self.assertEqual(self.opts(calls[1]["options"])["effort"], "high")
                self.assertEqual(self.opts(calls[2]["options"]), dict(model="gpt-example", effort="low", speed="standard"))
                expected = [
                    dict(provider="codex", model="gpt-example", speed="fast", effort="ultra", request_id="r1", text="first", reply="reply-first"),
                    dict(provider="claude", model="claude-example", speed="standard", effort="high", request_id="r2", text="second", reply="reply-second"),
                    dict(provider="codex", model="gpt-example", speed="standard", effort="low", request_id="r3", text="third", reply="reply-third"),
                ]
                detail = chat.detail(cid)
                msgs = detail["messages"]
                self.assertEqual([{k: m[k] for k in expected[0]} for m in msgs], expected)
                for m in msgs:
                    self.assertEqual(m["status"], "done")
                self.assertEqual({k: detail[k] for k in KEYS}, dict(provider="codex", model="gpt-example", speed="standard", effort="low"))
                branch = chat.branch(dict(chat_id=cid))
                self.assertNotEqual(branch["id"], cid)
                self.assertEqual(len(branch["messages"]), 3)
                for orig, copied in zip(msgs, branch["messages"]):
                    self.assertNotEqual(copied["request_id"], orig["request_id"])
                    for k in KEYS + ("text", "reply", "status"):
                        self.assertEqual(copied[k], orig[k])
                self.assertEqual(len(calls), 3)
            finally:
                release.set()
                chat.close()
            reopened_calls = []
            chat = open_chat(tmp, make_fake(reopened_calls))
            try:
                again = chat.detail(cid)
                self.assertEqual([{k: m[k] for k in expected[0]} for m in again["messages"]], expected)
                self.assertEqual({k: again[k] for k in KEYS}, dict(provider="codex", model="gpt-example", speed="standard", effort="low"))
                self.assertEqual(reopened_calls, [])
            finally:
                chat.close()

    def test_invalid_models_and_speeds_leave_state_untouched(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            chat = open_chat(tmp, make_fake(calls))
            try:
                cid = chat.submit(dict(request_id="r1", provider="codex", text="first", model="gpt-example", speed="fast", effort="ultra"))["chat_id"]
                self.wait_idle(chat)
                chat.edit(cid, dict(provider="claude", model="claude-example", effort="high", speed="standard"))
                before = copy.deepcopy(chat.detail(cid))
                self.assertEqual({k: before[k] for k in KEYS}, dict(provider="claude", model="claude-example", speed="standard", effort="high"))
                bad = [
                    dict(provider="codex", model="unknown", speed="standard", effort="low"),
                    dict(provider="claude", model="unknown", speed="standard", effort="high"),
                    dict(provider="claude", model="claude-example", speed="fast", effort="high"),
                    dict(provider="codex", model="gpt-basic", speed="ultrafast", effort="low"),
                ]
                for i, settings in enumerate(bad):
                    with self.subTest(kind="submit", settings=settings):
                        with self.assertRaises(core.Problem):
                            chat.submit(dict(settings, request_id="bad%d" % i, chat_id=cid, text="nope"))
                        self.wait_idle(chat)
                    with self.subTest(kind="edit", settings=settings):
                        with self.assertRaises(core.Problem):
                            chat.edit(cid, dict(settings))
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(chat.detail(cid), before)
            finally:
                chat.close()


if __name__ == "__main__":
    unittest.main()
