"""Offline release checks. No GitHub writes and no real downloads."""
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import release


class Release(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.version = "1.2.10"
        self.mac = self.root / f"KESTIR-CODE-mac-arm64-{self.version}.zip"
        self.win = self.root / f"KESTIR-CODE-windows-x64-{self.version}.zip"

    def archives(self, linked=False):
        with zipfile.ZipFile(self.mac, "w") as z:
            prefix = "KESTIR CODE.app/Contents/"
            z.writestr(prefix+"Info.plist", plistlib.dumps(dict(CFBundleShortVersionString=self.version)))
            z.writestr(prefix+"Resources/source.json", json.dumps(dict(root="local" if linked else None)))
            z.writestr(prefix+"Resources/python-runtime/bin/python3.13", "test")
        with zipfile.ZipFile(self.win, "w") as z:
            z.writestr("KESTIR CODE/KESTIR CODE.exe", "test")
            z.writestr("KESTIR CODE/python/python.exe", "test")

    def test_numeric_version_and_forgotten_bump(self):
        self.assertEqual(release.next_version("1.2.9", "1.2.9"), self.version)
        self.assertEqual(release.next_version("1.2.8", "1.2.9"), self.version)
        self.assertEqual(release.next_version("1.3.0", "1.2.9"), "1.3.0")
        with self.assertRaises(ValueError):
            release.next_version("1.2.10\nother=bad", "1.2.9")
        with patch.object(release, "PLIST", self.root / "Info.plist"):
            release.PLIST.write_bytes(plistlib.dumps(dict(CFBundleShortVersionString="1.2.9", CFBundleVersion="19")))
            release.stamp(self.version)
            self.assertEqual(plistlib.loads(release.PLIST.read_bytes())["CFBundleVersion"], "20")
            with self.assertRaises(ValueError):
                release.stamp("1.2.9")

    def test_both_required_and_no_local_link(self):
        self.archives(linked=True)
        with self.assertRaises(ValueError):
            release.prepare(self.root, self.version)
        self.archives()
        self.win.rename(self.win.with_suffix(".missing"))
        with self.assertRaises(ValueError):
            release.prepare(self.root, self.version)
        self.assertTrue(self.mac.exists())
        self.assertFalse((self.root / "SHA256SUMS.txt").exists())

    def test_checksum_gate_and_recovery(self):
        self.archives()
        paths = release.prepare(self.root, self.version)
        self.assertEqual([p.name for p in paths], ["KESTIR-CODE-mac-arm64.zip",
                         "KESTIR-CODE-windows-x64.zip", "SHA256SUMS.txt"])
        self.assertEqual(len(paths[2].read_text().splitlines()), 2)
        assets = [dict(name=p.name, digest="sha256:"+release.checksum(p), state="uploaded") for p in paths]
        for bad in (assets[:-1], assets+[assets[0]], [dict(a, digest="wrong") for a in assets]):
            with self.assertRaises(ValueError):
                release.verify_assets(dict(assets=bad), paths)
        release.verify_assets(dict(assets=assets), paths)

    def test_unrelated_tag_or_outdated_build_cannot_publish(self):
        self.archives()
        with patch.object(release, "head", return_value="a"*40), \
             patch.object(release, "prepare", return_value=[self.mac, self.win]), \
             patch.object(release, "run", return_value="") as run, \
             patch.object(release, "latest", return_value="v1.2.10"), \
             self.assertRaises(ValueError):
            release.publish(self.version, "v1.2.9")
        run.assert_not_called()
