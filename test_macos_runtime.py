"""Offline checks for the optional Apple silicon ZIP. No external downloads or installs."""
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from macos import standalone


class MacRuntime(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runtime = self.home / "Moved App" / "python-runtime"
        self.runtime.parent.mkdir()

    def test_digest_failure_precedes_extraction(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            standalone.unpack(b"not the release", self.runtime)
        self.assertFalse(self.runtime.exists())

    def test_only_selected_regular_files_are_copied(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            for name in ("sqlite3/__init__.py", "../../escape.py", "site-packages/local.py",
                         "ensurepip/__init__.py", "lib-dynload/_tkinter.so", "a.pyc",
                         "site-packages/pip/_vendor/certifi/cacert.pem"):
                item = tarfile.TarInfo("python/" + standalone.LIB + name)
                item.size = 4
                archive.addfile(item, io.BytesIO(b"data"))
            for link in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                item = tarfile.TarInfo("python/" + standalone.LIB + "link.py")
                item.type, item.linkname = link, "../other"
                archive.addfile(item)
        payload = data.getvalue()
        with patch.object(standalone, "SHA256", standalone.hashlib.sha256(payload).hexdigest()):
            standalone.unpack(payload, self.runtime)
        self.assertEqual({str(p.relative_to(self.runtime)) for p in self.runtime.rglob("*")
                          if not p.is_dir()}, {"cacert.pem", standalone.LIB + "sqlite3/__init__.py"})
        self.assertEqual((self.runtime / "cacert.pem").read_bytes(), b"data")

    @unittest.skipUnless(sys.platform == "darwin", "uses the macOS launcher")
    def test_launcher_prefers_relocated_bundle_without_path(self):
        launcher = self.runtime.parent / "python.sh"
        launcher.write_bytes(Path(__file__).with_name("macos").joinpath("python.sh").read_bytes())
        python = self.runtime / standalone.EXECUTABLE
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/bash\nprintf "%s\\n" "$SSL_CERT_FILE" "$@"\n')
        python.chmod(0o700)
        proc = subprocess.run(["/bin/bash", launcher, "service path"], cwd=self.home,
                              env={"HOME": str(self.home), "PATH": "/nonexistent"},
                              capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.splitlines(),
                         [str(self.runtime / "cacert.pem"), "-I", "-B", "-u", "service path"])
