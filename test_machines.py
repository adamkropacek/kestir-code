"""Machine analytics against synthetic probes and an in-memory chat database."""

from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core
import extensions
import machines
import mobile
import pc
import server_host


class Machines(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        self.chat = SimpleNamespace(provider=core.native_provider, db=db, lock=threading.RLock(),
                                    executing={}, pending={})
        self.server = SimpleNamespace(chat=self.chat, capability="desktop")
        self.now = 1_800_000_000  # Aligned with every chart interval.
        clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now)
        self.enterContext(patch.object(machines, "time", clock))
        self.enterContext(patch.object(machines, "os", SimpleNamespace(name="posix")))
        self.enterContext(patch.object(core, "_machine_label", return_value="workstation"))
        self.local = self.enterContext(patch.object(machines.machine_local, "local_snapshot",
                                                    side_effect=lambda: {"cpu": 12}))
        self.pc = self.enterContext(patch.object(pc, "metrics", return_value={"cpu": 20}))
        self.linux = self.enterContext(patch.object(server_host, "metrics", return_value={"cpu": 30}))
        self.remotes = {key: dict(host=f"{key}.example.invalid", user="sample-user")
                        for key in ("pc", "server")}
        self.enterContext(patch.object(server_host, "REMOTES", self.remotes))

    def get(self, suffix=""):
        return extensions.route(self.server, "GET", "/api/machines" + suffix, {})

    def rejected(self, suffix, status=404):
        with self.assertRaises(core.Problem) as failure:
            self.get(suffix)
        self.assertEqual(failure.exception.status, status)

    def assert_no_probes(self):
        for probe in (self.local, self.pc, self.linux):
            probe.assert_not_called()

    def test_only_authenticated_native_desktop_can_request_samples_or_inventory(self):
        for capability, provider in ((None, core.native_provider), ("desktop", lambda: None)):
            self.server.capability, self.chat.provider = capability, provider
            for suffix in ("", "/mac/1h", "/server/24h"):
                self.rejected(suffix, 403)
        self.assertFalse(hasattr(self.server, "machines"))
        self.assert_no_probes()

    def test_phone_and_post_do_not_expose_machines(self):
        for path in ("/api/machines", "/api/machines/pc/1h"):
            with self.assertRaises(core.Problem) as failure:
                mobile.chat_route(self.chat, path, None)
            self.assertEqual(failure.exception.status, 404)
            self.assertIsNone(extensions.route(self.server, "POST", path, {"target": "pc"}))
        self.assert_no_probes()

    def test_only_exact_target_and_chart_interval_paths_are_accepted(self):
        for suffix in ("/", "/mac", "/mac/1h/", "/pc/1m", "/server/1H", "/mac/30d?host=X",
                       "/server/1h/extra", "/other/1h", "/../pc/1h", "/loops_host/24h"):
            with self.subTest(suffix=suffix):
                self.rejected(suffix)
        self.assert_no_probes()
        for period, span, step in (("1h", 3600, 30), ("24h", 86400, 300),
                                   ("7d", 604800, 1800), ("30d", 2592000, 7200)):
            response = self.get("/mac/" + period)
            self.assertEqual((response["span"], response["step"]), (span, step))
            self.assertEqual(len(response["series"]), 1)
        self.local.assert_called_once_with()

    def test_windows_uses_the_local_slot_and_never_tries_ssh(self):
        machines.os.name = "nt"
        self.assertEqual(self.get()["machines"], [
            dict(id="mac", system="Windows", running=[], queued=[])])
        for key in ("pc", "server"):
            self.rejected(f"/{key}/1h")
        self.assert_no_probes()
        self.assertTrue(self.get("/mac/1h")["online"])
        self.local.assert_called_once_with()
        self.pc.assert_not_called()
        self.linux.assert_not_called()

    def test_unconfigured_remotes_and_timer_service_are_not_machine_destinations(self):
        self.remotes.clear()
        self.remotes["loops_host"] = "timers.example.invalid"
        self.assertEqual([row["id"] for row in self.get()["machines"]], ["mac"])
        for key in ("pc", "server", "loops_host"):
            self.rejected(f"/{key}/1h")
        self.assert_no_probes()

    def test_replacing_a_configured_destination_starts_a_separate_history(self):
        del self.remotes["pc"]
        self.assertEqual([row["id"] for row in self.get()["machines"]], ["mac", "server"])
        self.rejected("/pc/1h")
        self.get("/server/1h")
        self.now += 30
        self.remotes["server"] = dict(host="replacement.example.invalid", user="sample-user")
        self.server = SimpleNamespace(chat=self.chat, capability="desktop")
        self.assertEqual(len(self.get("/server/1h")["series"]), 1)
        self.assertEqual(self.chat.db.execute("SELECT COUNT(DISTINCT device) FROM machine_samples").fetchone()[0], 2)
        self.pc.assert_not_called()

    def test_inventory_uses_frozen_job_targets_without_prompt_or_workspace(self):
        def job(rid, cid, **options):
            return core.Job(rid, cid, "codex", "hidden prompt", None, dict(options, workspace="hidden path"))

        self.chat.executing = {"chat1": job("request1", "chat1", machine="pc"),
                               "chat2": job("request2", "chat2")}
        self.chat.pending = {"request3": job("request3", "chat1", machine="server"),
                             "request4": job("request4", "chat3", machine="pc"),
                             "request5": job("request5", "chat3", machine="pc"),
                             "request6": job("request6", "hidden", machine="unknown")}
        self.assertEqual(self.get(), {"machines": [
            dict(id="mac", system="macOS", running=["chat2"], queued=[]),
            dict(id="pc", system="Windows", running=["chat1"], queued=["chat3", "chat3"]),
            dict(id="server", system="Linux", running=[], queued=["chat1"])]})
        self.assert_no_probes()

    def test_only_valid_measurements_and_short_names_leave_the_probe(self):
        self.linux.return_value = dict(cpu=12.34, cores=4, uptime=123, memory_used=3, memory_total=8,
                                       disk_used=0, disk_total=100, name="node-2", rx_bytes=17,
                                       token="hidden", host="hidden", command="hidden", prompt="hidden")
        sample = self.get("/server/1h")
        self.assertEqual(sample["metrics"], dict(cpu=12.3, cores=4, uptime=123, memory_used=3,
                                                 memory_total=8, memory=37.5, disk_used=0,
                                                 disk_total=100, disk=0, name="node-2"))
        self.assertNotIn("hidden", json.dumps(sample))
        stored = "\n".join(self.chat.db.iterdump())
        for marker in ("hidden", "node-2", "example.invalid", "sample-user"):
            self.assertNotIn(marker, stored)

    def test_invalid_or_partial_fields_are_not_zero_filled(self):
        for raw in (None, [], {"cpu": True}, {"cpu": float("nan")}, {"uptime": float("inf")},
                    {"cpu": 101}, {"cores": 1.5}, {"cores": 0}, {"rx_bytes": -1},
                    {"tx_bytes": 2 ** 65}, {"disk_used": 4, "disk_total": 3},
                    {"memory_used": 0, "memory_total": 0}, {"memory_total": 50},
                    {"cpu": "23", "name": "node"}):
            with self.subTest(raw=raw):
                self.assertEqual(machines._clean(raw), {})
        for name in ("node.example.invalid", "node\n", "a" * 64, "<script>", "path/to/user"):
            self.assertEqual(machines._clean({"cpu": 0, "name": name}), {"cpu": 0})

    def test_rate_uses_elapsed_seconds_and_resets_after_reboot_or_a_long_gap(self):
        def sample(delay, uptime, rx, tx):
            self.now += delay
            self.pc.return_value = dict(uptime=uptime, rx_bytes=rx, tx_bytes=tx)
            result = self.get("/pc/1h")["metrics"].copy()
            self.assertEqual(result.pop("uptime"), uptime)
            return result

        self.assertEqual(sample(0, 30, 100, 200), {})
        self.assertEqual(sample(5, 35, 200, 200), dict(rx=20, tx=0))
        self.assertEqual(sample(10, 45, 50, 230), dict(tx=3))
        self.assertEqual(sample(5, 2, 100, 280), {})
        self.assertEqual(sample(91, 93, 191, 371), {})
        self.assertEqual(sample(5, 98, 201, 386), dict(rx=2, tx=3))

    def test_offline_is_cached_without_fabricated_points_and_recovery_restarts_rates(self):
        self.pc.side_effect = [dict(cpu=40, rx_bytes=200), pc.PCError("hidden transport error"),
                               dict(cpu=0, rx_bytes=560)]
        first = self.get("/pc/1h")
        self.now += 30
        offline = self.get("/pc/1h")
        self.assertFalse(offline["online"])
        self.assertEqual(offline["metrics"], {})
        self.assertNotIn("hidden", json.dumps(offline))
        self.assertEqual(offline["last_seen"], first["checked"])
        self.assertEqual(offline["series"], first["series"])
        self.now += 4
        self.assertEqual(self.get("/pc/1h"), offline)
        self.now += 26
        recovered = self.get("/pc/1h")
        self.assertTrue(recovered["online"])
        self.assertEqual(recovered["metrics"], {"cpu": 0})
        self.assertEqual(recovered["last_seen"], self.now)
        self.assertEqual(len(recovered["series"]), 2)
        self.assertEqual(self.pc.call_count, 3)

    def test_series_averages_and_peaks_are_separate_from_the_latest_sample(self):
        self.linux.side_effect = [dict(cpu=80, memory_used=1, memory_total=4, disk_used=3, disk_total=4),
                                  dict(cpu=20, memory_used=3, memory_total=4, disk_used=1, disk_total=4)]
        self.get("/server/1h")
        self.now += 30
        detail = self.get("/server/1h")
        self.assertEqual([row["cpu"] for row in detail["series"]], [80, 20])
        daily = self.get("/server/24h")
        self.assertEqual(daily["metrics"]["cpu"], 20)
        self.assertEqual(daily["last_seen"], self.now)
        self.assertEqual(len(daily["series"]), 1)
        row = daily["series"][0]
        self.assertEqual((row["start"], row["end"]), (self.now - 30, self.now))
        self.assertEqual((row["cpu"], row["memory"], row["disk"]), (50, 50, 50))
        self.assertEqual((row["peak"], row["samples"]), (80, 2))
        self.assertEqual((row["memory_peak"], row["disk_peak"], row["memory_count"]), (75, 75, 2))
        self.assertEqual((row["rx_count"], row["rx_peak"]), (0, None))
        self.assertEqual(self.linux.call_count, 2)

    def test_time_windows_and_retention_exclude_expired_points(self):
        self.get("/mac/1h")
        self.now += 3601
        self.assertEqual(len(self.get("/mac/1h")["series"]), 1)
        self.assertEqual(len(self.get("/mac/24h")["series"]), 2)
        self.now += 31 * 86400
        self.assertEqual(len(self.get("/mac/30d")["series"]), 1)
        self.assertEqual(self.chat.db.execute("SELECT COUNT(*) FROM machine_samples").fetchone()[0], 1)

    def test_live_metrics_survive_unavailable_history(self):
        self.chat.db.execute("PRAGMA query_only=ON")
        result = self.get("/mac/1h")
        self.assertTrue(result["history_unavailable"])
        self.assertEqual(result["series"], [])
        self.assertEqual(result["metrics"]["cpu"], 12)

    def test_slow_pc_does_not_lock_the_chat_or_mac_and_simultaneous_reads_share_one_probe(self):
        started, release = threading.Event(), threading.Event()

        def slow_probe():
            started.set()
            if not release.wait(5):
                raise AssertionError("PC probe was never released")
            return {"cpu": 50}

        self.pc.side_effect = slow_probe
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(self.get, "/pc/1h")
            try:
                self.assertTrue(started.wait(2))
                self.assertTrue(self.chat.lock.acquire(timeout=1))
                self.chat.lock.release()
                second = pool.submit(self.get, "/pc/24h")
                mac = pool.submit(self.get, "/mac/1h").result(timeout=2)
                self.assertEqual(mac["metrics"]["cpu"], 12)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=2)["metrics"], second.result(timeout=2)["metrics"])
        self.pc.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
