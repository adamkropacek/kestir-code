"""Loopback HTTP tests with synthetic video headers and temporary workspaces."""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import core
import extensions
import mobile
import providers
import workspace


MOVIE = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x01isommp42" + bytes(range(256))


@unittest.skipIf(os.name == "nt", "The Windows desktop retains its existing file previews.")
class Media(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "Project"
        self.root.mkdir()
        self.enterContext(patch.object(providers, "WORKSPACE", self.root))
        self.enterContext(patch.object(providers, "codex_models", return_value=[]))
        self.enterContext(patch.object(providers, "claude_models", return_value=[]))
        self.server = self.start("state")
        self.movie = self.root / "Café video.mp4"
        self.movie.write_bytes(MOVIE)

    def start(self, name, capability="synthetic"):
        server = self.enterContext(core.make_server(state_dir=self.home / name, provider=lambda *a: "ok",
                                                    capability=capability, port=0))
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def request(self, path, status=200, *, data=None, method=None, server=None, headers=None):
        server = server or self.server
        fields = {"Cookie": "kestir=synthetic"}
        if data is not None:
            fields.update({"Origin": f"http://127.0.0.1:{server.server_port}", "Content-Type": "application/json",
                           "X-Kestir": "1"})
        with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as client:
            client.request(method or ("POST" if data is not None else "GET"), path,
                           json.dumps(data) if data is not None else None, fields | (headers or {}))
            response = client.getresponse()
            body = response.read()
            self.assertEqual(response.status, status, body[:100])
            return response.headers, body

    def preview(self, path=None, wid="default", status=200, **kw):
        _, data = self.request("/api/workspace", status, data=dict(action="preview", workspace_id=wid,
                                                                 path=self.movie.name if path is None else path), **kw)
        return json.loads(data)

    def test_video_types_get_head_and_csp(self):
        self.assertIn("media-src 'self'", self.request("/")[0]["Content-Security-Policy"])
        for ext, brand, mime in ((".MP4", b"isom", "video/mp4"), (".m4v", b"M4V ", "video/mp4"),
                                 (".mov", b"qt  ", "video/quicktime")):
            source = self.movie.with_suffix(ext)
            raw = MOVIE.replace(b"isom", brand)
            source.write_bytes(raw)
            item = self.preview(source.name)
            url = item.pop("url")
            self.assertRegex(url, r"^/api/media/[0-9a-f]{48}$")
            self.assertEqual(item, dict(kind="video", path=source.name, size=len(raw), mime=mime))
            for method in ("HEAD", "GET"):
                headers, body = self.request(url, method=method)
                self.assertEqual(headers["Content-Type"], mime)
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(int(headers["Content-Length"]), len(raw))
                self.assertIn("no-store", headers["Cache-Control"])
                self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
                self.assertEqual(body, raw if method == "GET" else b"")

    def test_explicit_open_suffix_clamped_and_invalid_ranges(self):
        url = self.preview()["url"]
        n = len(MOVIE)
        for text, first, last in (("0-1", 0, 1), ("30-31", 30, 31), ("250-", 250, n-1),
                                  ("-9", n-9, n-1), ("-999", 0, n-1), ("1-999", 1, n-1)):
            headers, data = self.request(url, 206, headers={"Range": "bytes="+text})
            self.assertEqual(headers["Content-Range"], f"bytes {first}-{last}/{n}")
            self.assertEqual(data, MOVIE[first:last+1])
        for value in ("bytes=4-1", "bytes=-0", "bytes=-", "bytes=0-1,4-5", "bytes=280-", "items=0-2",
                      "bytes=" + "8"*500 + "-"):
            headers, data = self.request(url, 416, headers={"Range": value})
            self.assertEqual(headers["Content-Range"], f"bytes */{n}")
            self.assertEqual(data, b"")
        self.assertIsNone(core._media_range(["bytes=0-1", "bytes=3-5"], n))

    def test_sparse_file_reads_only_the_requested_bytes_in_bounded_chunks(self):
        size = (1 << 32) + 71
        with self.movie.open("r+b") as output:
            output.seek(size-4)
            output.write(b"tail")
        original = os.pread
        with patch.object(os, "pread", wraps=original) as reads:
            info = self.preview()
            self.assertEqual(info["size"], size)
            h, data = self.request(info["url"], 206, headers={"Range": "bytes=-600000"})
            self.assertEqual(h["Content-Range"], f"bytes {size-600000}-{size-1}/{size}")
            self.assertEqual(data[-4:], b"tail")
            self.assertEqual(len(data), 600000)
            self.assertLessEqual(max(call.args[1] for call in reads.call_args_list), 256*1024)
            self.assertLess(sum(call.args[1] for call in reads.call_args_list), 601000)

    def test_authentication_scope_and_phone(self):
        url = self.preview()["url"]
        for headers in ({"Cookie": ""}, {"Cookie": "kestir=other"}, {"Origin": "https://example.invalid"},
                        {"Host": "localhost"}, {"Sec-Fetch-Dest": "iframe"}):
            self.request(url, 403, headers=headers)
        self.preview(status=403, headers={"X-Kestir": "0"})
        self.request(url+"?path=x", 404)
        self.request(url, 404, server=self.start("other"))
        plain = self.start("no-capability", None)
        self.request(url, 403, server=plain)
        self.assertNotIn("url", self.preview(status=400, server=plain))
        for path, body in ((url, None), ("/api/workspace", dict(action="preview", path=self.movie.name))):
            with self.assertRaises(core.Problem):
                mobile.chat_route(self.server.chat, path, body)

    def test_slow_stream_never_blocks_chat_or_switches_to_a_replacement(self):
        from concurrent.futures import ThreadPoolExecutor
        url = self.preview()["url"]
        reading, resume = threading.Event(), threading.Event()
        original = os.pread

        def delayed(fd, count, offset):
            if count > 16:
                reading.set()
                if not resume.wait(3):
                    raise TimeoutError
            return original(fd, count, offset)

        with patch.object(os, "pread", side_effect=delayed), ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.request, url)
            try:
                self.assertTrue(reading.wait(2))
                self.assertEqual(json.loads(self.request("/api/chats")[1])["chats"], [])
                self.movie.rename(self.root/"original.mp4")
                self.movie.write_bytes(MOVIE[:24]+b"replacement")
            finally:
                resume.set()
            self.assertEqual(response.result(timeout=3)[1], MOVIE)
        self.request(url, 404)

    def test_picker_and_ephemeral_reply_view_revalidate_their_authority(self):
        wid = self.server.chat.register_workspace(self.root)["id"]
        self.request(self.preview(wid=wid)["url"])
        with patch.object(Path, "home", return_value=self.home):
            view = self.server.chat.view(self.movie)
        key = view["workspace_id"]
        url = self.preview(wid=key)["url"]
        self.request(url, 206, headers={"Range": "bytes=0-1", "Sec-Fetch-Dest": "video"})
        with self.server.chat.lock:
            self.server.chat.views.pop(key)
        self.request(url, 404)
        self.preview(wid=key, status=404)

    def test_reject_invalid_names_signatures_and_links(self):
        for name in ("../outside.mp4", "/absolute.mp4", "a//b.mp4", ".hidden.mp4", "secret.mp4",
                     "a\\b.mp4", "a:b.mp4", "bad\0.mp4", "x"*1024+".mp4"):
            self.assertNotIn("url", self.preview(name, status=400))
        for raw in (b"", b"not a video", b"\0\0\0\x18ftypisom", MOVIE.replace(b"isom", b"heic"),
                    MOVIE.replace(b"ftyp", b"junk"), b"\xff"*4+MOVIE[4:]):
            self.movie.write_bytes(raw)
            self.preview(status=400)
        self.movie.write_bytes(MOVIE)
        (self.root/"link.mp4").symlink_to(self.movie)
        self.preview("link.mp4", status=400)
        os.link(self.movie, self.root/"alias.mp4")
        self.preview("alias.mp4", status=400)
        (self.root/"big.txt").write_bytes(b"x" * (workspace.MAX_TEXT+1))
        self.preview("big.txt", status=400)

    def test_move_replacement_mutation_and_root_swap_invalidate_urls(self):
        old = self.preview()["url"]
        self.movie.rename(self.root/"saved.mp4")
        self.request(old, 404)
        self.movie.write_bytes(MOVIE)
        self.request(old, 404)
        second = self.preview()["url"]
        self.movie.write_bytes(MOVIE+b"x")
        self.request(second, 404)
        third = self.preview()["url"]
        self.root.rename(self.home/"old-project")
        self.root.symlink_to(self.home/"old-project", target_is_directory=True)
        self.request(third, 404)
        self.preview(status=404)

    def test_reference_limit(self):
        with patch.object(extensions, "MAX_MEDIA", 2):
            first, second, third = [self.preview()["url"] for _ in range(3)]
        self.assertEqual(len(self.server.media_refs), 2)
        self.request(first, 404)
        self.request(second)
        self.request(third)
