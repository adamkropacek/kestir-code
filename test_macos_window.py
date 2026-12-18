"""Compile the native window tests without opening the desktop app."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin", "Needs AppKit")
class MacWindow(unittest.TestCase):
    def test_update_consent_and_retry(self):
        mac = Path(__file__).resolve().parent / "macos"
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / "check"
            subprocess.run(["/usr/bin/swiftc", "-parse-as-library", mac / "UpdateFlow.swift",
                            mac / "tests/UpdateFlowTests.swift", "-o", exe], check=True, timeout=100)
            subprocess.run([exe], check=True, timeout=20)

    def test_native_fullscreen(self):
        mac = Path(__file__).resolve().parent / "macos"
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work) / "check"
            env = os.environ.copy()
            if Path("/Library/Developer/CommandLineTools/usr/bin/swiftc").exists():
                env["DEVELOPER_DIR"] = "/Library/Developer/CommandLineTools"
            subprocess.run(["/usr/bin/swiftc", "-parse-as-library", mac / "FullScreen.swift",
                            mac / "tests/FullScreenTests.swift", "-o", exe], env=env, check=True, timeout=100)
            subprocess.run([exe], check=True, timeout=20)
