import os
import socket
import stat
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import result_checks as checks


class LocalChecks(unittest.TestCase):
    def test_listener_after_exit(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            port = sock.getsockname()[1]
            link = f"[Demo](http://127.0.0.1:{port}/page)"
            with patch("socket.getaddrinfo", side_effect=AssertionError):
                self.assertEqual(checks.check(link + "\n" + link, roots=[]),
                                 dict(checked_files=0, checked_servers=1, server_unavailable=False, check_errors=0))
            with sock.accept()[0] as peer:
                peer.settimeout(.2)
                self.assertEqual(peer.recv(4), b"")
        self.assertTrue(checks.check(link, roots=[])["server_unavailable"])

    def test_listener_exits_between_checks(self):
        class ClosingEvent(threading.Event):
            def wait(self, timeout=None):
                sock.close()
                return super().wait(timeout)

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            link = f"[Demo](http://127.0.0.1:{sock.getsockname()[1]}/)"
            result = checks.check(link, roots=[], cancel=ClosingEvent())
            self.assertTrue(result["server_unavailable"])

    def test_only_literal_local_endpoints(self):
        with patch("socket.socket") as new:
            for host in ("127.0.0.2", "localhost.", "127.1", "localhost@elsewhere", "elsewhere@localhost",
                         "LOCALHOST", "localhost.evil", "[::ffff:127.0.0.1]", "[::1%25lo0]", "localhost\\"):
                result = checks.check(f"[Demo](http://{host}:8080/)", roots=[])
                self.assertNotIn("server_unavailable", result)
            new.assert_not_called()
            for host, ip in (("localhost", "127.0.0.1"), ("[::1]", "::1")):
                checks.check(f"https://{host}:8443", roots=[])
                new.return_value.__enter__.return_value.connect.assert_called_with((ip, 8443))

    def test_indeterminate_is_not_a_refusal(self):
        with patch("socket.socket", side_effect=PermissionError):
            result = checks.check("[Demo](http://localhost:9000/)", roots=[])
        self.assertNotIn("server_unavailable", result)
        self.assertEqual(result["check_errors"], 1)

    def test_examples_are_not_targets(self):
        link = "[Demo](http://localhost:PORT/)"
        with patch("socket.socket") as new:
            for text in (f"`{link}`", f"    {link}", f"```md\n{link}\n```", f"> {link}", f"Example: {link}",
                         f"See „{link}“.", f"For instance {link}", f"!{link}"):
                checks.check(text.replace("PORT", "8080"), roots=[])
            new.assert_not_called()

    def test_domain_cannot_hide_a_local_result(self):
        local = "[PDF](</project/report.pdf>)"
        remote = "[Source](https://example.invalid/report.pdf)"
        with patch("socket.socket") as network:
            for line in (local+" "+remote, remote+" "+local):
                self.assertEqual(list(checks._links(line)), ["/project/report.pdf"])
                self.assertFalse(list(checks._links("Example: "+line)))
                self.assertFalse(list(checks._links("> "+line)))
                self.assertFalse(list(checks._links("[Example](</project/report.pdf>)")))
                self.assertFalse(list(checks._links("~~~/text\n"+line+"\n~~~")))
                self.assertFalse(list(checks._links("[Demo](http://localhost:9000/example)")))
            network.assert_not_called()

    def test_cancellation_and_caps(self):
        reply = "\n".join(f"[Demo](http://localhost:{i}/)" for i in range(9000, 9020))
        cancel = threading.Event()
        cancel.set()
        with patch("socket.socket") as new:
            self.assertEqual(checks.check(reply, roots=[], cancel=cancel)["checked_servers"], 0)
            new.assert_not_called()
            self.assertEqual(checks.check(reply, roots=[])["checked_servers"], 3)

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_actual_file_and_missing_file(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "sample.txt"
        path.write_text("test")
        result = checks.check(f"[Test](<{path}>) [Folder](<{path.parent}>)", roots=[path.parent])
        self.assertEqual(result, dict(checked_files=1, missing_file=False, checked_servers=0, check_errors=0))
        result = checks.check(f"[Test](<{path}>) [Report](<{path.parent}/missing report.pdf>)", roots=[path.parent])
        self.assertTrue(result["missing_file"])
        self.assertEqual(result["checked_files"], 2)

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_spaces_and_rejected_paths(self):
        with patch.object(checks, "_exists", return_value=True) as inspect:
            for path in ("/outside/report", "/work2/data", "/work/../data", "/work/%2E%2e/data",
                         "/work/.env", "/work/a%00b", "//work/data", "file:///work/test"):
                checks.check(f"[Report](<{path}>)", roots=["/work"])
            inspect.assert_not_called()
            checks.check("[Report](</work/report 1.pdf>) [Report](/work/report%201.pdf)", roots=["/work"])
            inspect.assert_called_once_with(["work", "report 1.pdf"])

    @unittest.skipUnless(os.name == "posix", "POSIX directory descriptors")
    def test_never_follow_links(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "sample.txt"
        path.write_text("test")
        with patch.object(os, "stat") as metadata:
            metadata.return_value.st_mode = stat.S_IFLNK
            result = checks.check(f"[Test](<{path}>)", roots=[path.parent])
            self.assertFalse(metadata.call_args.kwargs["follow_symlinks"])
            self.assertNotIn("missing_file", result)
            self.assertEqual(result["check_errors"], 1)
        if os.path.islink("/tmp"):
            with patch.object(os, "stat", side_effect=AssertionError):
                self.assertEqual(checks.check("[Test](/tmp/test)", roots=["/tmp"])["check_errors"], 1)
