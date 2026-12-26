"""Stateless chat through the desktop queue, with temporary data and no model calls."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import core
import model_api
import ollama_local
import providers
from test_core import PNG
from test_multi_images import URIS


class StatelessChat(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.dict(os.environ, PAMET_VKLADANI="1"))
        self.enterContext(patch.object(providers, "WORKSPACE", home / "workspace"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.chat = core.Chat(home / "state", core.native_provider)
        self.addCleanup(self.chat.close)
        self.manager = self.chat.accounts
        self.post = self.enterContext(patch.object(model_api, "_post", return_value=(
            200, {}, b'{"choices":[{"message":{"content":"Answer"}}]}')))
        self.api = self.add("First", "first")
        self.cid = None

    def add(self, name, model):
        self.manager.change(dict(action="add", provider="custom", protocol="chat", name=name,
                                 model=model, key="", url="http://127.0.0.1:8080"))
        return next(r for r in self.manager.rows() if r["name"] == name)

    def send(self, rid, text, *, model=None, status="done", **fields):
        ack = self.chat.submit(dict(chat_id=self.cid, request_id=rid, provider="custom",
                                    model=model or self.api["model_id"], machine="mac", permission="read-only",
                                    speed="standard", effort="auto", text=text, **fields))
        self.cid = ack["chat_id"]
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=3))
        turn = self.chat.detail(self.cid)["messages"][-1]
        self.assertEqual(turn["status"], status, turn)

    def messages(self):
        return json.loads(self.post.call_args.args[3])["messages"]

    def test_sent_image_replayed_only_in_its_chat_account_and_model(self):
        self.send("picture", "", image=PNG, save_previews=True)
        picture = dict(role="user", content=[dict(type="image_url", image_url=dict(url=PNG))])
        self.assertEqual(self.messages(), [picture])
        self.send("describe", "  Describe the picture.\n")
        self.assertEqual(self.messages(), [picture, dict(role="assistant", content="Answer"),
                                           dict(role="user", content="  Describe the picture.\n")])
        first = self.cid
        self.cid = None
        self.send("new", "New chat")
        self.assertEqual(self.messages(), [dict(role="user", content="New chat")])
        self.cid = first
        other = self.add("Second account", "first")
        self.manager.change(dict(action="select", id=other["id"]))
        self.send("second", "Other account", image=PNG, save_previews=True)
        self.assertEqual(len(self.messages()), 1)
        self.manager.change(dict(action="select", id=self.api["id"]))
        self.send("back", "Back to first")
        self.assertEqual(self.messages(), [dict(role="user", content="Back to first")])
        other_model = self.add("Other model", "second")
        self.send("model", "Other model", model=other_model["model_id"])
        self.assertEqual(self.messages(), [dict(role="user", content="Other model")])

    def test_bad_image_order_stops_dispatch_until_the_saved_turn_is_intact(self):
        self.send("pair", "Both", images=URIS, save_previews=True)
        pair, = self.messages()

        def reindex(old, new):
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("UPDATE prompt_images SET ordinal=? WHERE request_id='pair' AND ordinal=?",
                                     (new, old))

        reindex(1, 2)
        self.send("bad", "Read both", status="error")
        self.send("still_bad", "Read both again", status="error")
        self.assertEqual(self.post.call_count, 1)
        reindex(2, 1)
        self.send("fixed", "Again")
        self.assertEqual(self.messages(), [pair, dict(role="assistant", content="Answer"),
                                           dict(role="user", content="Again")])
        self.assertEqual([part["image_url"]["url"] for part in pair["content"][1:]], URIS)

    def test_unretained_image_is_never_reconstructed_from_another_turn(self):
        self.send("kept", "Same text", image=URIS[0], save_previews=True)
        self.send("absent", "Same text", image=URIS[1], save_previews=False)
        self.send("later", "Next")
        transcript = json.dumps(self.messages())
        self.assertEqual(transcript.count(URIS[0]), 1)
        self.assertNotIn(URIS[1], transcript)

    def test_interrupted_upload_is_not_resent_on_next_turn(self):
        self.post.side_effect = InterruptedError()
        self.send("cancelled", "Unsent", image=PNG, save_previews=True, status="interrupted")
        self.post.side_effect = None
        self.send("next", "Next")
        self.assertEqual(self.messages(), [dict(role="user", content="Next")])

    def test_ollama_rechecks_local_model_and_never_relays_images_to_a_replacement(self):
        item = dict(name="fixture", digest="a" * 64, size=1)

        def request(target, path, body=None, cancel=None):
            self.assertEqual(target, "mac")
            return {"/api/tags": dict(models=[item]), "/api/show": dict(details=dict(format="gguf")),
                    "/api/chat": dict(done=True, message=dict(role="assistant", content="Answer"))}[path]

        with patch.object(ollama_local, "_request", side_effect=request) as transport:
            model = self.manager.ollama.scan("mac", "list")[1][0]["id"]
            self.send("local", "First", model=model, image=PNG, save_previews=True)
            self.send("more", "More", model=model)
            self.assertEqual(transport.call_args.args[2]["messages"], [
                dict(role="user", content="First", images=[PNG.split(",")[1]]),
                dict(role="assistant", content="Answer"), dict(role="user", content="More")])
            transport.reset_mock()
            item["digest"] = "b" * 64
            self.send("changed", "Changed", model=model, status="error")
            self.assertEqual([c.args[1] for c in transport.call_args_list], ["/api/tags"])
            replacement = self.manager.ollama.scan("mac", "list")[1][0]["id"]
            self.assertNotEqual(replacement, model)
            self.send("fresh", "Fresh", model=replacement)
            self.assertEqual(transport.call_args.args[2]["messages"], [dict(role="user", content="Fresh")])
        self.post.assert_not_called()
