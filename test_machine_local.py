import ctypes
import struct
import subprocess
import sys
import unittest
from unittest import mock

import machine_local as ml

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                             200000.
Pages inactive:                           190000.
Pages speculative:                        5000.
Pages throttled:                          0.
Pages wired down:                         100000.
Pages purgeable:                          2000.
"Translation faults":                     123456789.
File-backed pages:                        150000.
Anonymous pages:                          240000.
Pages stored in compressor:               80000.
Pages occupied by compressor:             30000.
"""

NETSTAT = """Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll
lo0        16384 <Link#1>                         500     0     900000      500     0     900000     0
lo0        16384 127           127.0.0.1          500     -     900000      500     -     900000     -
en0        1500  <Link#11>   aa:bb:cc:00:00:01   1000     0    5000000      800     0    2000000     0
en0        1500  fe80::1%en0 fe80::1             1000     -    5000000      800     -    2000000     -
en0        1500  192.0.2       192.0.2.2       1000     -    5000000      800     -    2000000     -
en1        1500  <Link#12>   aa:bb:cc:00:00:02     10     0        300        5     0        100     0
en5*       1500  <Link#13>   aa:bb:cc:00:00:03     99     0      99999       99     0      99999     0
utun0      1380  <Link#14>                        700     0    4000000      600     0    1500000     0
bridge0    1500  <Link#15>   aa:bb:cc:00:00:04     10     0       7777       10     0       7777     0
awdl0      1500  <Link#16>   aa:bb:cc:00:00:05     10     0       8888       10     0       8888     0
"""


class FakeProbe:
    def __init__(self, samples=((0, 0, 100, 0), (50, 25, 125, 0))):
        self.samples = list(samples)

    def cpu_sample(self):
        return self.samples.pop(0)

    cpu_percent = staticmethod(ml._mac_cpu_percent)

    def memory(self):
        return 4, 8

    def disk(self):
        return 10, 20

    def uptime(self):
        return 3600

    def network(self):
        return 111, 222


class CpuTests(unittest.TestCase):
    def test_mac_ticks(self):
        self.assertEqual(ml._mac_cpu_percent((0, 0, 0, 0), (30, 10, 50, 10)), 50.0)

    def test_mac_tick_wraparound(self):
        a = (2 ** 32 - 10, 0, 2 ** 32 - 10, 0)
        b = (10, 0, 10, 0)
        self.assertEqual(ml._mac_cpu_percent(a, b), 50.0)

    def test_no_elapsed_ticks_is_none(self):
        self.assertIsNone(ml._mac_cpu_percent((1, 2, 3, 4), (1, 2, 3, 4)))

    def test_windows_kernel_includes_idle(self):
        # idle +60, kernel +80 (includes idle), user +20 -> busy 40 of 100
        self.assertEqual(ml._win_cpu_percent((0, 0, 0), (60, 80, 20)), 40.0)

    def test_percent_clamped(self):
        self.assertEqual(ml._percent(150, 100), 100.0)
        self.assertEqual(ml._percent(-5, 100), 0.0)


class MemoryParseTests(unittest.TestCase):
    def test_activity_monitor_style(self):
        expected = (240000 - 2000 + 100000 + 30000) * 16384
        self.assertEqual(ml._parse_vm_stat(VM_STAT), expected)

    def test_fallback_without_anonymous(self):
        text = VM_STAT.replace("Anonymous pages:", "Other pages:")
        self.assertEqual(ml._parse_vm_stat(text), (200000 + 100000 + 30000) * 16384)

    def test_missing_page_size_or_fields(self):
        self.assertIsNone(ml._parse_vm_stat(VM_STAT.splitlines(True)[1]))
        self.assertIsNone(ml._parse_vm_stat(VM_STAT.replace("Pages wired down", "x")))
        self.assertIsNone(ml._parse_vm_stat(""))


class NetstatParseTests(unittest.TestCase):
    def test_sums_up_physical_link_rows_once(self):
        self.assertEqual(ml._parse_netstat(NETSTAT), (5000000 + 300, 2000000 + 100))

    def test_no_qualifying_interface(self):
        only_virtual = "\n".join(l for l in NETSTAT.splitlines() if not l.startswith("en"))
        self.assertIsNone(ml._parse_netstat(only_virtual))
        self.assertIsNone(ml._parse_netstat(""))

    def test_garbage_rows_ignored(self):
        text = NETSTAT + "en2 1500 <Link#20> aa:bb x y z a b c d\n"
        self.assertEqual(ml._parse_netstat(text), (5000300, 2000100))


class WindowsInterfaceTests(unittest.TestCase):
    def test_struct_layout(self):
        self.assertEqual(ctypes.sizeof(ml.MIB_IF_ROW2), 1352)
        self.assertEqual(ml.MIB_IF_ROW2.InOctets.offset, 1208)
        self.assertEqual(ml.MIB_IF_ROW2.OutOctets.offset, 1280)

    def test_filtering_and_dedupe(self):
        rows = [
            (1, 6, 1, 0x01, 100, 10),    # ethernet, up, hardware
            (1, 6, 1, 0x01, 100, 10),    # duplicate LUID
            (2, 6, 1, 0x03, 100, 10),    # filter layer over the same NIC
            (3, 24, 1, 0x01, 999, 999),  # loopback
            (4, 71, 2, 0x01, 999, 999),  # Wi-Fi down
            (5, 53, 1, 0x00, 999, 999),  # virtual adapter
            (6, 71, 1, 0x05, 50, 5),     # Wi-Fi up, hardware
        ]
        self.assertEqual(ml._win_sum_interfaces(rows), (150, 15))
        self.assertIsNone(ml._win_sum_interfaces(rows[2:5]))

    def test_system_root_validation(self):
        with mock.patch.dict(ml.os.environ, {"SystemDrive": "D:"}):
            self.assertEqual(ml._win_system_root(), "D:\\")
        with mock.patch.dict(ml.os.environ, {"SystemDrive": "..\\x"}):
            self.assertEqual(ml._win_system_root(), "C:\\")


class MiscTests(unittest.TestCase):
    def test_boottime(self):
        raw = struct.pack("=qi4x", 1000, 5)
        self.assertEqual(ml._parse_boottime(raw, 4600.7), 3600)
        self.assertIsNone(ml._parse_boottime(b"", 10))
        self.assertIsNone(ml._parse_boottime(raw, 10))  # clock before boot

    def test_disk_total_minus_available(self):
        usage = (100, 30, 50)
        with mock.patch.object(ml.shutil, "disk_usage", return_value=usage):
            self.assertEqual(ml._disk("/"), (50, 100))

    def test_run_handles_timeout_and_failure(self):
        with mock.patch.object(ml.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("x", 1)):
            self.assertIsNone(ml._run(["/usr/bin/true"]))
        failed = subprocess.CompletedProcess([], 1, b"out")
        with mock.patch.object(ml.subprocess, "run", return_value=failed):
            self.assertIsNone(ml._run(["/usr/bin/true"]))
        ok = subprocess.CompletedProcess([], 0, b"out")
        with mock.patch.object(ml.subprocess, "run", return_value=ok):
            self.assertEqual(ml._run(["/usr/bin/true"]), "out")


class CollectTests(unittest.TestCase):
    def test_full_snapshot_shape(self):
        sleeps = []
        clock = iter([0.0, 0.05])
        snap = ml._collect(FakeProbe(), sleep=sleeps.append, monotonic=lambda: next(clock))
        self.assertEqual(snap["cpu"], 75.0)
        self.assertEqual((snap["memory_used"], snap["memory_total"]), (4, 8))
        self.assertEqual((snap["disk_used"], snap["disk_total"]), (10, 20))
        self.assertEqual((snap["rx_bytes"], snap["tx_bytes"]), (111, 222))
        self.assertEqual(snap["uptime"], 3600)
        self.assertIn("cores", snap)
        self.assertNotIn("os", snap)
        self.assertNotIn("label", snap)
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 0.2)

    def test_cached_cpu_ticks_retry_and_distinguish_real_idle(self):
        first = (0, 0, 100, 0)
        for last, expected in (((50, 25, 125, 0), 75), ((0, 0, 120, 0), 0), (first, None)):
            sleeps = []
            probe = FakeProbe([first, first, first, last])
            snap = ml._collect(probe, sleep=sleeps.append, monotonic=lambda: 0.0)
            self.assertEqual(sleeps, [0.25, 0.25, 0.75])
            self.assertEqual(snap.get("cpu"), expected)
            self.assertEqual(snap["memory_total"], 8)

    def test_partial_failures_are_absent_not_zero(self):
        probe = FakeProbe()
        probe.memory = lambda: (None, 8)
        probe.disk = mock.Mock(side_effect=OSError("boom"))
        probe.network = lambda: None
        probe.uptime = mock.Mock(side_effect=RuntimeError)
        snap = ml._collect(probe, sleep=lambda s: None)
        self.assertEqual(snap["memory_total"], 8)
        for key in ("memory_used", "disk_used", "disk_total", "rx_bytes", "tx_bytes", "uptime"):
            self.assertNotIn(key, snap)
        self.assertIn("cpu", snap)

    def test_cpu_absent_when_sampling_fails(self):
        probe = FakeProbe()
        probe.cpu_sample = mock.Mock(side_effect=OSError)
        sleep = mock.Mock()
        snap = ml._collect(probe, sleep=sleep)
        self.assertNotIn("cpu", snap)
        sleep.assert_not_called()

    def test_unsupported_platform(self):
        with mock.patch.object(ml.sys, "platform", "linux"):
            self.assertEqual(ml.local_snapshot(), {})


@unittest.skipUnless(sys.platform == "darwin", "macOS smoke test")
class MacSmokeTest(unittest.TestCase):
    def test_local_values_are_sane(self):
        snap = ml.local_snapshot()
        self.assertTrue(0 <= snap["cpu"] <= 100)
        self.assertGreater(snap["cores"], 0)
        self.assertTrue(0 < snap["memory_used"] <= snap["memory_total"])
        self.assertTrue(0 < snap["disk_used"] <= snap["disk_total"])
        self.assertGreater(snap["uptime"], 0)
        for key in ("rx_bytes", "tx_bytes"):  # absent only without an up en* interface
            if key in snap:
                self.assertGreaterEqual(snap[key], 0)


if __name__ == "__main__":
    unittest.main()
