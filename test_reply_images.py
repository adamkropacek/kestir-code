"""Completed desktop replies can preview a single local image. No real chat or provider."""
import base64
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import extensions
import mobile
import providers
import workspace


ENDPOINT = "/api/reply-image"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(24)
JPEG = b"\xff\xd8\xff\xe0" + bytes(10)
WEBP = b"RIFF\0\0\0\0WEBPVP8 "


class ReplyImages(unittest.TestCase):
    def setUp(self):
        base = "/private/tmp" if Path("/private/tmp").is_dir() else None
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=base))).resolve() / "home"
        self.root = self.home / ("AppData/Local" if os.name == "nt" else "Library/Application Support") / "KESTIR Core/Workspace"
        self.root.mkdir(parents=True)
        if hasattr(os, "chflags"):
            os.chflags(self.home / "Library", stat.UF_HIDDEN)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)))
        self.enterContext(patch.object(providers, "WORKSPACE", self.root))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.server = self.enterContext(core.make_server(
            state_dir=self.home / "state", provider=lambda *a, **k: self.reply, capability="synthetic", port=0))
        self.chat = self.server.chat
        self.count = 0
        self.write(self.root / "a.png")

    @staticmethod
    def write(path, data=PNG):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def complete(self, reply, **options):
        self.reply = reply
        self.count += 1
        rid = "turn_" + str(self.count)
        self.cid = self.chat.submit(dict(request_id=rid, provider="codex", text="![input](a.png)", **options))["chat_id"]
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: self.chat.receipt(rid)["status"] == "done", 3))
        return rid

    def preview(self, rid, source):
        return extensions.route(self.server, "POST", ENDPOINT, {"request_id": rid, "source": source})

    def unavailable(self, rid, source):
        with self.assertRaises(core.Problem) as failure:
            self.preview(rid, source)
        self.assertEqual((failure.exception.status, str(failure.exception)), (404, workspace.UNAVAILABLE))

    def test_desktop_auth_http_method_schema_and_phone(self):
        source = "![](a.png)"
        body = {"request_id": self.complete(source), "source": source}
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

        def request(data, status, **headers):
            fields = {"Cookie": "kestir=synthetic", "X-Kestir": "1", "Content-Type": "application/json",
                      "Origin": f"http://127.0.0.1:{self.server.server_port}"}
            with closing(http.client.HTTPConnection(*self.server.server_address, timeout=3)) as client:
                client.request("GET" if data is None else "POST", ENDPOINT,
                               None if data is None else json.dumps(data), fields | headers)
                response = client.getresponse()
                self.assertEqual(response.status, status)
                self.assertIn("no-store", response.headers["Cache-Control"])
                return json.loads(response.read())

        self.assertEqual(request(body, 200)["kind"], "image")
        for headers in ({"Cookie": ""}, {"Cookie": "kestir=wrong"}, {"X-Kestir": "0"}, {"Origin": "https://example.invalid"}):
            request(body, 403, **headers)
        request(None, 404)
        request(body, 415, **{"Content-Type": "text/plain"})
        for invalid in ({}, [], {"source": source}, dict(body, path="a.png"), dict(body, workspace_id="default"),
                        dict(body, request_id=[]), dict(body, request_id="../bad"), dict(body, source=[source])):
            request(invalid, 400)
        with patch.object(self.server, "capability", None):
            request(body, 403)
        with self.assertRaises(core.Problem) as failure:
            mobile.chat_route(self.chat, ENDPOINT, body)
        self.assertEqual(failure.exception.status, 404)

    def test_original_markdown_files_and_no_new_folder_authority(self):
        shot = self.write(self.home / "projects/sample-app/tests/fixtures/screenshots/files.png")
        image = self.write(self.home / "Project/číslo (2) a b.JPEG", JPEG)
        webp = self.write(self.root / "images/a (b (c)).webp", WEBP)
        examples = [
            ("![](a.png)", self.root / "a.png", PNG, "image/png"),
            ('![`file`](a.png "Preview")', self.root / "a.png", PNG, "image/png"),
            ('![caption](<~/Project/číslo (2) a b.JPEG> "Preview")', image, JPEG, "image/jpeg"),
            ("![Web](./images/a (b (c)).webp)", webp, WEBP, "image/webp"),
            ("![Photo](<~/Project/číslo (2) a b.JPEG>)", image, JPEG, "image/jpeg"),
            ("![](~/Project/%C4%8D%C3%ADslo%20%282%29%20a%20b.JPEG)", image, JPEG, "image/jpeg")]
        if os.name != "nt":
            examples.extend([(f"![Updated interface]({shot})", shot, PNG, "image/png"),
                             (f"![]({image.as_uri()})", image, JPEG, "image/jpeg"),
                             (f"![](<{self.root}/a.png>)", self.root / "a.png", PNG, "image/png")])
        rid = self.complete("Screenshots\n" + "\n\n".join(x[0] for x in examples) + "\nEnd.")
        initial = self.chat.workspaces()
        for source, path, data, mime in examples:
            with self.subTest(source=source):
                self.assertEqual(self.preview(rid, source), dict(
                    kind="image", path=str(path), content=base64.b64encode(data).decode(), mime=mime))
        self.assertEqual(self.chat.workspaces(), initial)
        self.assertFalse(self.chat.views)

    def test_turn_workspace_and_branch_survive_chat_settings_changes(self):
        source = "![](a.png)"
        other = self.write(self.home / "different/a.png", PNG + b"other")
        wid = self.chat.register_workspace(other.parent)["id"]
        original = self.complete(source, workspace_id=wid)
        self.chat.edit(self.cid, {"workspace_id": "default"})
        child = self.chat.branch({"chat_id": self.cid})["messages"][0]["request_id"]
        self.assertNotEqual(child, original)
        for rid in (original, child):
            self.assertEqual(self.preview(rid, source)["path"], str(other))
        self.assertEqual(self.preview(self.complete(source), source)["path"], str(self.root / "a.png"))

    def test_historical_replies_still_use_the_original_image_scope(self):
        source = "![output](a.png)"
        rid = self.complete(source)
        for status in ("waiting", "incomplete"):
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("UPDATE turns SET status=?,error=NULL WHERE request_id=?", (status, rid))
            self.assertEqual(self.preview(rid, source)["path"], str(self.root / "a.png"))
            self.unavailable(rid, "![](b.png)")
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("UPDATE turns SET error='Failed' WHERE request_id=?", (rid,))
            self.unavailable(rid, source)

    def test_no_other_turn_prompt_progress_import_or_remote(self):
        source = "![output](a.png)"
        rid = self.complete(source)
        other = self.complete("some other text")
        with patch.object(workspace, "_walk", side_effect=AssertionError("unauthorized file access")):
            for wrong in ("![input](a.png)", "![](a.png)", source[1:], "![output](./a.png)"):
                self.unavailable(rid, wrong)
            self.unavailable("missing", source)
            self.unavailable(other, source)
            for status in ("running", "error", "interrupted", "stopped", "imported"):
                with self.chat.lock, self.chat.db:
                    self.chat.db.execute("UPDATE turns SET status=? WHERE request_id=?", (status, rid))
                self.unavailable(rid, source)
            for target in ("pc", "server", None):
                with self.chat.lock, self.chat.db:
                    self.chat.db.execute("UPDATE turns SET status='done',options=? WHERE request_id=?",
                                         (json.dumps(dict(machine=target, workspace_id="default")), rid))
                self.unavailable(rid, source)
            extensions.route(self.server, "POST", "/api/import", {"version": 1, "chats": [
                dict(id="old", title="History", provider="codex",
                     messages=[dict(text="question", reply=source, created_at=1700000000000)])]})
            with self.chat.lock:
                imported, cid = self.chat.db.execute("SELECT request_id,chat_id FROM turns WHERE chat_id LIKE 'import-%'").fetchone()
            self.unavailable(imported, source)
            self.unavailable(self.chat.branch({"chat_id": cid})["messages"][0]["request_id"], source)

    def test_invalid_markup_schemes_traversal_and_names_never_opened(self):
        outside = self.write(self.home.parent / "outside.png")
        targets = [str(outside), "../a.png", "new/../a.png", "%2e%2e/a.png", ".env.png", ".hidden/a.png",
                   "secret.png", "api-key.png", "password/a.png", "keys/a.png", "a%00.png", "a%0A.png",
                   "https://example.invalid/a.png", "file://example.invalid/a.png", "//host/a.png",
                   "file:////host/a.png", r"\\host\a.png", "data:image/png;base64,abc.png", "~user/a.png",
                   "a.png?download", "a.png#page", "a.svg", "a.pdf", "a.html", "a.txt", "a.docx"]
        invalid = [f"![]({t})" for t in targets] + ["[ordinary](a.png)", "a.png", "![](a.png) ![](a.png)",
                                                    "![](x(a.png)", "![](x)a.png)", "![](<a.png)", "![a\nb](a.png)"]
        rid = self.complete("\n".join(invalid))
        with patch.object(workspace, "_walk", side_effect=AssertionError("unexpected file access")):
            for source in invalid:
                with self.subTest(source=source):
                    self.unavailable(rid, source)

    def test_signature_extension_size_and_missing_share_one_error(self):
        files = {"text.png": b"<html>not an image", "pdf.png": b"%PDF-1.7", "jpeg.png": JPEG,
                 "png.jpg": PNG, "oversize.png": PNG + b"x", "bad.webp": b"RIFF"}
        for name, data in files.items():
            self.write(self.root / name, data)
        denied = [f"![]({name})" for name in (*files, "missing.png")]
        rid = self.complete("![](a.png)\n" + "\n".join(denied))
        self.assertEqual(workspace.MAX_BINARY, 10 * 1024 * 1024)
        with patch.object(workspace, "MAX_BINARY", len(PNG)):
            self.assertEqual(self.preview(rid, "![](a.png)")["mime"], "image/png")
            for source in denied:
                self.unavailable(rid, source)

    @unittest.skipIf(os.name == "nt", "POSIX links and FIFO")
    def test_links_special_files_and_replaced_workspace_are_refused(self):
        target = self.write(self.home / "project/image.png")
        (self.root / "link.png").symlink_to(target)
        (self.root / "linked").symlink_to(target.parent)
        os.link(target, self.root / "hardlink.png")
        os.mkfifo(self.root / "pipe.png")
        denied = [f"![]({name})" for name in ("link.png", "linked/image.png", "hardlink.png", "pipe.png")]
        rid = self.complete("\n".join(denied))
        for source in denied:
            self.unavailable(rid, source)
        other = self.write(self.home / "selected/a.png")
        wid = self.chat.register_workspace(other.parent)["id"]
        rid = self.complete("![](a.png)", workspace_id=wid)
        other.parent.rename(self.home / "moved")
        other.parent.symlink_to(self.home / "moved")
        self.unavailable(rid, "![](a.png)")

    @unittest.skipUnless(hasattr(os, "chflags"), "macOS hidden and cloud flags")
    def test_hidden_and_cloud_files_and_folders(self):
        for name, flag in (("hidden", stat.UF_HIDDEN), ("cloud", stat.UF_NODUMP)):
            file = self.write(self.root / (name + ".png"))
            folder = self.write(self.root / name / "a.png").parent
            os.chflags(file, flag)
            os.chflags(folder, flag)
        self.write(self.home / "Library/elsewhere.png")
        denied = [f"![]({name})" for name in ("hidden.png", "hidden/a.png", "cloud.png", "cloud/a.png", "~/Library/elsewhere.png")]
        rid = self.complete("\n".join(denied))
        with patch.object(workspace, "DATALESS", stat.UF_NODUMP):
            for source in denied:
                self.unavailable(rid, source)


if __name__ == "__main__":
    unittest.main()
