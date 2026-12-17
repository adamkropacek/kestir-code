import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import expect
import connections
import server_host
import test_browser


class Store(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "settings/remotes.json"
        self.enterContext(patch.object(connections, "CONFIG", self.path))
        self.enterContext(patch.object(server_host, "REMOTES", {}))
        self.run_ssh = self.enterContext(patch("connections.subprocess.run"))
        self.run_ssh.return_value.returncode = 0
        self.entry = dict(host="linux.example.invalid", user="dev", port=22, target="server")

    def test_verified_add_retains_other_entries_and_runtime_snapshot(self):
        self.assertTrue(connections.add(self.entry)["restart"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        args = self.run_ssh.call_args.args[0]
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertIn("BatchMode=yes", args)
        self.assertEqual(args[-2:], [self.entry["host"], "exit 0"])
        connections.add(dict(self.entry, target="pc", host="pc.example.invalid"))
        self.assertEqual(set(server_host._load_remotes(self.path)), {"server", "pc"})
        self.assertEqual(server_host.REMOTES, {})
        with self.assertRaises(connections.SetupError):
            connections.add(dict(self.entry, host="new.example.invalid"))
        self.assertEqual(self.run_ssh.call_count, 2)

    def test_invalid_inputs_never_connect(self):
        for patch_ in (dict(host="wrong host"), dict(user="root"), dict(user="Administrator"),
                       dict(target="loops_host"), dict(port=True), dict(port=65536), dict(password="")):
            with self.assertRaises(connections.SetupError):
                connections.add(self.entry | patch_)
        self.run_ssh.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_refused_or_concurrent_changes(self):
        self.run_ssh.return_value.returncode = 255
        with self.assertRaises(connections.SetupError):
            connections.add(self.entry)
        self.assertFalse(self.path.exists())
        self.path.parent.mkdir()
        def changed(*args, **kwargs):
            self.path.write_text("changed")
            self.path.chmod(0o600)
            return type("Response", (), {"returncode": 0})
        self.run_ssh.side_effect = changed
        with self.assertRaises(connections.SetupError):
            connections.add(self.entry)
        self.assertEqual(self.path.read_text(), "changed")

    def test_link_rejected(self):
        self.path.parent.mkdir()
        self.path.symlink_to(self.root / "other")
        with self.assertRaises(connections.SetupError):
            connections.add(self.entry)
        self.run_ssh.assert_not_called()


class ComputerForm(unittest.TestCase):
    setUpClass = classmethod(test_browser.BrowserTest.setUpClass.__func__)
    setUp = test_browser.BrowserTest.setUp
    provider = test_browser.BrowserTest.provider
    site = test_browser.BrowserTest.site

    def test_setup_action(self):
        with self.site(self.playwright.webkit, 1280, 800) as (page, server):
            q = page.locator
            checks = []
            def save(route):
                checks.append(route.request.post_data_json)
                route.fulfill(json=dict(saved=True))
            page.route("**/api/server", lambda r: r.fulfill(json={"configured": False}))
            page.route("**/api/connections", save)
            q("#machine").select_option("server")
            expect(q("#pc-state")).to_have_text("Set up")
            q("#pc-state").click()
            q("#connect-host").fill("linux.example.invalid")
            q("#connect-user").fill("developer")
            test_browser.BrowserTest.snap(page, "computer")
            page.get_by_role("button", name="Test and save").click()
            expect(q("#starter")).to_contain_text("SSH verified")
            self.assertEqual(checks, [dict(target="server", host="linux.example.invalid", user="developer", port=22)])
            self.assertEqual(self.requests, [])
