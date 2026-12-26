"""Offline checks for ordered PNG attachments from the API to each CLI."""
import base64
import hashlib
import http.client
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

import core
import mobile
import pc
import providers
from test_core import PNG
from test_server_host import invoke


def padded_png(size):
    # Insert an ancillary chunk ahead of IEND without changing the pixel data.
    raw = core.png(PNG)
    payload = b"paDd" + bytes(size - len(raw) - 12)
    chunk = struct.pack(">I", len(payload) - 4) + payload + struct.pack(">I", zlib.crc32(payload))
    return core.PNG_PREFIX + base64.b64encode(raw[:-12] + chunk + raw[-12:]).decode()


URIS = [PNG, padded_png(120)]
DATA = tuple(map(core.png, URIS))
MESSAGE = dict(request_id="pics", provider="codex", images=URIS)


class Attachments(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []
        self.enterContext(patch.object(providers, "WORKSPACE", self.home / "scratch"))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.chat = core.Chat(self.home / "data", self.fake)
        self.addCleanup(self.chat.close)

    def fake(self, name, text, history, image, cancel):
        self.calls.append(image)
        return "ok"

    def finish(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=3))

    def test_order_and_retries_history_branch_and_no_blob(self):
        ack = self.chat.submit(MESSAGE)
        cid = ack["chat_id"]
        self.finish()
        self.assertEqual(self.calls, [DATA])
        for item in (ack, self.chat.submit(MESSAGE), self.chat.receipt("pics")):
            self.assertEqual(item["image_count"], 2)
        for images in (URIS[::-1], URIS[:1], URIS * 2, URIS[1:] * 2):
            with self.assertRaises(core.Problem) as exc:
                self.chat.submit(dict(MESSAGE, images=images))
            self.assertEqual(exc.exception.status, 409)
        self.assertEqual(self.calls, [DATA])
        for detail in (self.chat.detail(cid), self.chat.detail(cid, 1),
                       self.chat.branch(dict(chat_id=cid), 1), mobile.mobile_chat(self.chat.detail(cid))):
            message, = detail["messages"]
            self.assertIs(message["has_image"], True)
            self.assertEqual(message["image_count"], 2)
            self.assertNotIn("base64", json.dumps(detail))
        database = (self.home / "data/chat.sqlite3").read_bytes()
        for raw in DATA:
            self.assertNotIn(raw, database)
            self.assertNotIn(base64.b64encode(raw), database)

    def test_single_digest_and_legacy_history(self):
        ack = self.chat.submit(dict(provider="codex", request_id="one", image=PNG))
        self.finish()
        self.assertEqual(self.calls, [DATA[0]])
        expected = hashlib.sha256(json.dumps([None, "codex", ""]).encode() + DATA[0]).digest()
        with self.chat.lock, self.chat.db:
            self.assertEqual(self.chat.db.execute("SELECT digest FROM turns").fetchone()[0], expected)
            self.chat.db.execute("UPDATE turns SET image_count=NULL")
        retry = self.chat.submit(dict(MESSAGE, request_id="one", images=[PNG]))
        self.assertEqual((retry["image_count"], retry["chat_id"]), (1, ack["chat_id"]))
        self.assertEqual(self.chat.branch(dict(chat_id=ack["chat_id"]))["messages"][0]["image_count"], 1)
        self.assertEqual(self.calls, [DATA[0]])

    def test_mobile_submission_and_duplicate(self):
        first = mobile.chat_route(self.chat, "/api/messages", MESSAGE)
        self.finish()
        again = mobile.chat_route(self.chat, "/api/messages", MESSAGE)
        self.assertEqual(first["chat_id"], again["chat_id"])
        self.assertEqual(mobile.chat_route(self.chat, "/api/receipt/pics", None)["image_count"], 2)
        self.assertEqual(self.calls, [DATA])

    def test_invalid_images_rejected_as_a_unit(self):
        for images in (None, {}, PNG, [], [None], [PNG, ""], [PNG, PNG[:-8]], [PNG] * (core.MAX_IMAGES + 1),
                       ["data:image/jpeg;base64,AAAA"], [padded_png(core.MAX_IMAGE + 1)]):
            with self.assertRaises(core.Problem) as exc:
                self.chat.submit(dict(MESSAGE, images=images))
            self.assertEqual(exc.exception.status, 400)
        with self.assertRaises(core.Problem):
            self.chat.submit(dict(MESSAGE, image=PNG))
        self.assertEqual(self.chat.list_chats()["chats"], [])
        self.assertGreaterEqual(core.MAX_IMAGES, 100)
        self.assertEqual(self.chat.submit(dict(MESSAGE, images=[PNG] * core.MAX_IMAGES))["image_count"],
                         core.MAX_IMAGES)
        self.finish()
        self.assertEqual(self.calls, [(DATA[0],) * core.MAX_IMAGES])

    def test_large_mobile_batch_keeps_order_and_is_idempotent(self):
        message = dict(MESSAGE, images=URIS * 12)
        first = mobile.chat_route(self.chat, "/api/messages", message)
        self.finish()
        self.assertEqual(first["image_count"], 24)
        again = mobile.chat_route(self.chat, "/api/messages", message)
        self.assertEqual(first["chat_id"], again["chat_id"])
        self.assertEqual(self.calls, [DATA * 12])

    def test_maximum_http_payload_and_aggregate_limit(self):
        image = padded_png(5 * 1024 * 1024)
        images = [image] * 4
        with self.assertRaisesRegex(core.Problem, "20 MB"):
            self.chat.submit(dict(MESSAGE, images=images + [PNG]))
        with core.make_server(state_dir=self.home / "http", provider=self.fake, port=0) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            host = f"127.0.0.1:{server.server_port}"
            conn = http.client.HTTPConnection(host, timeout=10)
            try:
                headers = {"Content-Type": "application/json", "X-Kestir": "1", "Origin": "http://" + host}
                body = json.dumps(dict(MESSAGE, images=images, text="😀" * 32000))
                conn.request("POST", "/api/messages", body, headers)
                result = conn.getresponse()
                self.assertEqual(result.status, 200)
                self.assertEqual(json.loads(result.read())["image_count"], 4)
            finally:
                conn.close()
                server.shutdown()
                thread.join(2)


class Providers(unittest.TestCase):
    def check_claude(self, payload):
        content = json.loads(payload)["message"]["content"]
        self.assertEqual(content[0]["text"], "compare")
        self.assertEqual(tuple(base64.b64decode(c["source"]["data"]) for c in content[1:]), DATA)

    def test_mac_both_providers_and_cleanup(self):
        with tempfile.TemporaryDirectory() as root, patch.object(providers, "WORKSPACE", Path(root)), \
                patch.object(providers, "_invoke") as run:
            def inspect(args, payload, *_, **kwargs):
                self.assertEqual(args[-2:], ["--", "-"])
                self.assertEqual(payload, b"compare")
                files = [Path(args[i+1]) for i, key in enumerate(args) if key == "--image"]
                self.assertEqual(tuple(f.read_bytes() for f in files), DATA)
                raise InterruptedError()
            run.side_effect = inspect
            with self.assertRaises(InterruptedError):
                providers.native_provider("codex", "compare", [], DATA, threading.Event())
            self.assertEqual(list(Path(root).iterdir()), [])
            run.side_effect = None
            run.return_value = '{"type":"result","subtype":"success","result":"ok"}'
            providers.native_provider("claude", "compare", [], DATA, threading.Event())
            self.check_claude(run.call_args.args[1])

    def test_windows_both_providers(self):
        with patch.object(pc, "_invoke", return_value="ok") as run:
            pc.run("codex", "compare", [], DATA, threading.Event())
            _, body, images, end = run.call_args.args[0].splitlines()
            self.assertEqual((base64.b64decode(body), end), (b"compare", b"END"))
            self.assertEqual(tuple(map(base64.b64decode, images.split(b","))), DATA)
            self.assertIn("foreach ($part in $png.Split(','))", pc._RUN)
            self.assertLess(pc._RUN.index(" --image "), pc._RUN.index("$si.Arguments+=' --'"))
            self.assertLess(pc._RUN.index("$si.Arguments+=' --'"), pc._RUN.index("$si.Arguments+=' -'"))
            with patch.dict(pc.server_host.REMOTES, pc={"host":"pc.example.invalid","user":"demo"}):
                self.assertLess(len(pc._command(pc._RUN)[-1]), 8191)
            run.return_value = '{"type":"result","subtype":"success","result":"ok"}'
            pc.run("claude", "compare", [], DATA, threading.Event())
            _, body, images, _ = run.call_args.args[0].splitlines()
            self.assertEqual(images, b"")
            self.check_claude(base64.b64decode(body))

    def test_linux_worker_both_providers(self):
        with tempfile.TemporaryDirectory() as root:
            path = str(Path(root).resolve())
            codex = """
import json, sys
from pathlib import Path
assert sys.argv[-2:] == ['--','-']
files = [Path(sys.argv[i+1]) for i, key in enumerate(sys.argv) if key == '--image']
assert tuple(f.read_bytes() for f in files) == %r
assert sys.stdin.read()
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message',text='ok'))))
""" % (DATA,)
            self.assertEqual(invoke(path, codex, image=DATA), "ok")
            claude = """
import base64, json, sys
parts = json.load(sys.stdin)['message']['content'][1:]
assert tuple(base64.b64decode(c['source']['data']) for c in parts) == %r
print(json.dumps(dict(type='result',subtype='success',result='ok')))
""" % (DATA,)
            self.assertEqual(invoke(path, claude, name="claude", image=DATA), "ok")
