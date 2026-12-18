"""Read-only probes with simulated transports and Linux counters."""

import io
import json
import os
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pc
import server_host as host
import server_worker as worker


class Transport(unittest.TestCase):
    def setUp(self):
        remotes = {key: {"host": key + ".example.invalid", "user": "tester"} for key in ("pc", "server")}
        self.enterContext(patch.object(host, "REMOTES", remotes))

    def test_unconfigured_never_launches_ssh(self):
        with patch.object(host, "REMOTES", {}), patch("subprocess.run") as query:
            for probe, error in ((pc.metrics, pc.PCError), (host.metrics, host.ServerError)):
                with self.assertRaisesRegex(error, "not configured"):
                    probe()
            query.assert_not_called()

    def test_windows_uses_one_fixed_command_without_provider_or_workspace_probes(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, b'{"cpu":0}')) as query:
            self.assertEqual(pc.metrics(), {"cpu": 0})
        query.assert_called_once()
        command = query.call_args.args[0]
        self.assertEqual(command, pc._command(pc._METRICS))
        self.assertLess(len(command[-1]), 8191)
        self.assertEqual(query.call_args.kwargs["input"], b"")
        self.assertEqual(query.call_args.kwargs["timeout"], 12)
        for value in ("USERPROFILE", "APPDATA", "Folder ", "Tool ", "ReadLine", "Start-Process"):
            self.assertNotIn(value, pc._METRICS)

    def test_linux_requests_metrics_only(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, b'{"cores":4}')) as query:
            self.assertEqual(host.metrics(), {"cores": 4})
        query.assert_called_once()
        self.assertEqual(json.loads(query.call_args.kwargs["input"]), {"action": "metrics"})

    def test_transport_failure_and_malformed_response(self):
        for probe, error in ((pc.metrics, pc.PCError), (host.metrics, host.ServerError)):
            for reply in (subprocess.TimeoutExpired("ssh", 1), subprocess.CompletedProcess([], 0, b"[]")):
                with self.subTest(probe=probe), patch("subprocess.run", side_effect=[reply]) as query:
                    with self.assertRaises(error):
                        probe()
                    query.assert_called_once()

    @unittest.skipUnless(hasattr(os, "getuid"), "POSIX worker")
    def test_metrics_requires_the_existing_worker_identity(self):
        self.enterContext(patch.object(worker.os, "umask"))
        self.enterContext(patch.object(worker.signal, "signal"))
        self.enterContext(patch.object(worker.signal, "alarm"))
        self.enterContext(patch.object(worker.os, "getuid", return_value=1000))
        uid = self.enterContext(patch.object(worker.os, "geteuid", return_value=0))
        stdin = SimpleNamespace(buffer=io.BytesIO(host._packet(action="metrics")))
        self.enterContext(patch.object(worker.sys, "stdin", stdin))
        stdout = self.enterContext(patch.object(worker.sys, "stdout", io.StringIO()))
        with patch.object(worker, "metrics", return_value={"cpu": 12}) as probe:
            self.assertEqual(worker.main(), worker.FAILED)
            probe.assert_not_called()
            uid.return_value = 1000
            self.assertEqual(worker.main(), 0)
            probe.assert_called_once_with()
            self.assertEqual(json.loads(stdout.getvalue()), {"cpu": 12})


class LinuxCounters(unittest.TestCase):
    def setUp(self):
        self.stats = [
            "cpu 100 0 50 100 30 0 0 0 12 0\ncpu0 0 0 0 0\n",
            "cpu 120 0 60 160 40 0 0 0 18 2\n",
        ]
        self.files = {
            "/proc/meminfo": "MemTotal: 1024 kB\nMemFree: 32 kB\nMemAvailable: 256 kB\n",
            "/proc/uptime": "123.75 99.1",
            "/proc/net/dev": (
                "lo: 901 0 0 0 0 0 0 0 902\n"
                "eth0: 101 0 0 0 0 0 0 0 203\neth1: 9 0 0 0 0 0 0 0 7\n"
                "br0: 110 0 0 0 0 0 0 0 210\neth0.1: 30 0 0 0 0 0 0 0 40\n"
            ),
        }
        self.devices = {"/sys/class/net/eth0/device", "/sys/class/net/eth1/device"}

        def read(path):
            if str(path) not in self.files:
                raise FileNotFoundError
            return self.files[str(path)]

        self.enterContext(patch.object(worker.Path, "read_text", autospec=True, side_effect=read))
        self.enterContext(patch.object(worker.Path, "open", side_effect=lambda: io.StringIO(self.stats.pop(0))))
        self.enterContext(patch.object(worker.Path, "exists", autospec=True,
                                       side_effect=lambda path: str(path) in self.devices))
        self.sleep = self.enterContext(patch.object(worker.time, "sleep"))
        self.hostname = self.enterContext(patch.object(worker.socket, "gethostname", return_value="node.example.invalid"))
        self.cores = self.enterContext(patch.object(worker.os, "cpu_count", return_value=4))
        disk = SimpleNamespace(total=10000, used=7000)
        self.disk = self.enterContext(patch.object(worker.shutil, "disk_usage", return_value=disk))

    def test_snapshot_excludes_caches_guest_ticks_and_duplicate_interfaces(self):
        self.assertEqual(worker.metrics(), {
            "name": "node", "cores": 4, "cpu": 30.0, "uptime": 123,
            "memory_used": 768 * 1024, "memory_total": 1024 * 1024,
            "disk_used": 7000, "disk_total": 10000, "rx_bytes": 110, "tx_bytes": 210,
        })
        self.disk.assert_called_once_with("/")
        self.sleep.assert_called_once_with(0.25)

    def test_partial_counters_and_virtual_default_route(self):
        self.stats[1] = self.stats[0]
        self.cores.side_effect = OSError
        self.files["/proc/meminfo"] = "MemTotal: 1024 kB\nMemFree: 32 kB\n"
        self.disk.side_effect = PermissionError
        self.devices.clear()
        self.files["/proc/net/route"] = "eth0 00000000 0 3 0 0 0 00000000\n" * 2
        self.assertEqual(worker.metrics(), {
            "name": "node", "uptime": 123,
            "memory_total": 1024 * 1024, "rx_bytes": 101, "tx_bytes": 203,
        })

    def test_missing_counters_do_not_look_idle(self):
        self.stats[0] = "cpu invalid\n"
        self.files = {"/proc/uptime": "invalid", "/proc/net/dev": "lo: 0 0 0 0 0 0 0 0 0\n"}
        self.hostname.return_value = "<bad>.example.invalid"
        self.cores.return_value = None
        self.disk.side_effect = OSError
        self.assertEqual(worker.metrics(), {})


if __name__ == "__main__":
    unittest.main()
