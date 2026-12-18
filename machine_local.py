"""Local machine snapshot for the Analytics "Machines" dashboard.

local_snapshot() returns a flat dict for the current macOS or Windows PC:

    cpu           all-core utilization in percent (0-100), sampled over ~0.25 s
    cores         logical CPU count
    memory_used   bytes in actual use (reclaimable cache excluded)
    memory_total  physical memory bytes
    disk_used     system volume bytes, computed as total minus available
    disk_total    system volume bytes
    uptime        seconds since boot
    rx_bytes      cumulative received bytes, active non-loopback interfaces
    tx_bytes      cumulative sent bytes, same interfaces

A metric that cannot be read is left out (never reported as zero).
Unsupported platforms return an empty dict. Stdlib only; macOS uses
absolute-path system tools with timeouts plus ctypes, Windows uses ctypes
only (no child processes, so no console windows).
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import time

CPU_INTERVAL = 0.25
CMD_TIMEOUT = 2.0
_CMD_ENV = {"LC_ALL": "C", "LANG": "C", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}


# ---------------------------------------------------------------- helpers

def _safe(fn):
    try:
        return fn()
    except Exception:  # one failing metric must not break the snapshot
        return None


def _percent(busy, total):
    if total <= 0:
        return None
    return round(min(max(busy * 100.0 / total, 0.0), 100.0), 1)


def _run(args):
    """Run a fixed system command; return stdout text or None."""
    try:
        res = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=CMD_TIMEOUT, env=_CMD_ENV, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.decode("ascii", "replace")


def _disk(path):
    total, _used, free = shutil.disk_usage(path)
    if total <= 0:
        return None, None
    # total minus available: on APFS the free space is shared by the
    # container, so per-volume "used" would understate the real usage.
    return max(total - free, 0), total


# ---------------------------------------------------------------- macOS

_U32 = 2 ** 32


def _mac_cpu_percent(a, b):
    """a, b: (user, system, idle, nice) tick tuples; counters are uint32."""
    d = [(y - x) % _U32 for x, y in zip(a, b)]
    busy = d[0] + d[1] + d[3]
    return _percent(busy, busy + d[2])


def _parse_vm_stat(text):
    """Memory in use like Activity Monitor: app (anonymous minus purgeable)
    + wired + compressed. File-backed cache and free pages are excluded."""
    m = re.search(r"page size of (\d+) bytes", text)
    if not m:
        return None
    page = int(m.group(1))
    pages = {}
    for line in text.splitlines():
        key, sep, val = line.partition(":")
        val = val.strip().rstrip(".")
        if sep and val.isdigit():
            pages[key.strip().lower()] = int(val)
    wired = pages.get("pages wired down")
    compressed = pages.get("pages occupied by compressor")
    if wired is None or compressed is None:
        return None
    anon = pages.get("anonymous pages")
    if anon is not None:
        app = max(anon - pages.get("pages purgeable", 0), 0)
    else:
        app = pages.get("pages active")
        if app is None:
            return None
    return (app + wired + compressed) * page


_MAC_IFACE = re.compile(r"en\d+")  # physical / USB / Thunderbolt Ethernet and Wi-Fi


def _parse_netstat(text):
    """Sum Ibytes/Obytes from `netstat -ibn` link rows of up en* interfaces.

    Only one <Link#n> row per interface is used (address rows repeat the same
    counters). Loopback, tunnels (utun, ipsec), bridges, awdl/llw and VM
    interfaces are skipped because they mirror traffic counted elsewhere.
    Down interfaces carry a trailing '*' in netstat output.
    """
    seen = {}
    for line in text.splitlines():
        tok = line.split()
        if len(tok) < 10 or tok[0] == "Name":
            continue
        name = tok[0]
        if name in seen or not _MAC_IFACE.fullmatch(name):
            continue
        if not tok[2].startswith("<Link#"):
            continue
        try:  # trailing columns: Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll
            seen[name] = (int(tok[-5]), int(tok[-2]))
        except ValueError:
            continue
    if not seen:
        return None
    return sum(v[0] for v in seen.values()), sum(v[1] for v in seen.values())


def _parse_boottime(raw, now):
    if not raw or len(raw) < 8:
        return None
    (sec,) = struct.unpack("=q", raw[:8])
    up = now - sec
    return int(up) if sec > 0 and up >= 0 else None


_mac_cache = {}


def _libsystem():
    lib = _mac_cache.get("lib")
    if lib is None:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        lib.sysctlbyname.argtypes = [ctypes.c_char_p, ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]
        lib.sysctlbyname.restype = ctypes.c_int
        lib.mach_host_self.argtypes = []
        lib.mach_host_self.restype = ctypes.c_uint32
        lib.host_statistics.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.c_uint32)]
        lib.host_statistics.restype = ctypes.c_int
        _mac_cache["host"] = lib.mach_host_self()  # cached: each call adds a port ref
        _mac_cache["lib"] = lib
    return lib


def _mac_sysctl(name, size):
    lib = _libsystem()
    buf = ctypes.create_string_buffer(size)
    length = ctypes.c_size_t(size)
    if lib.sysctlbyname(name.encode("ascii"), buf, ctypes.byref(length), None, 0) != 0:
        return None
    return buf.raw[:length.value]


class MacProbe:
    @staticmethod
    def cpu_sample():
        lib = _libsystem()
        info = (ctypes.c_uint32 * 4)()
        count = ctypes.c_uint32(4)
        HOST_CPU_LOAD_INFO = 3
        if lib.host_statistics(_mac_cache["host"], HOST_CPU_LOAD_INFO,
                               ctypes.byref(info), ctypes.byref(count)) != 0 or count.value < 4:
            return None
        return tuple(info)

    cpu_percent = staticmethod(_mac_cpu_percent)

    @staticmethod
    def memory():
        total = None
        raw = _safe(lambda: _mac_sysctl("hw.memsize", 8))
        if raw and len(raw) == 8:
            total = struct.unpack("=Q", raw)[0] or None
        text = _run(["/usr/bin/vm_stat"])
        used = _safe(lambda: _parse_vm_stat(text)) if text else None
        if used is not None and total is not None:
            used = min(used, total)
        return used, total

    @staticmethod
    def disk():
        data = "/System/Volumes/Data"  # APFS data volume; "/" is the sealed system snapshot
        return _disk(data if os.path.isdir(data) else "/")

    @staticmethod
    def uptime():
        return _parse_boottime(_mac_sysctl("kern.boottime", 16), time.time())

    @staticmethod
    def network():
        text = _run(["/usr/sbin/netstat", "-ibn"])
        return _parse_netstat(text) if text else None


# ---------------------------------------------------------------- Windows

_u8, _u16, _u32, _u64 = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint64


class MIB_IF_ROW2(ctypes.Structure):
    """netioapi.h MIB_IF_ROW2 with fixed-width types (sizeof 1352 on Windows)."""
    _fields_ = [
        ("InterfaceLuid", _u64), ("InterfaceIndex", _u32), ("InterfaceGuid", _u8 * 16),
        ("Alias", _u16 * 257), ("Description", _u16 * 257),
        ("PhysicalAddressLength", _u32), ("PhysicalAddress", _u8 * 32),
        ("PermanentPhysicalAddress", _u8 * 32), ("Mtu", _u32), ("Type", _u32),
        ("TunnelType", _u32), ("MediaType", _u32), ("PhysicalMediumType", _u32),
        ("AccessType", _u32), ("DirectionType", _u32), ("InterfaceAndOperStatusFlags", _u8),
        ("OperStatus", _u32), ("AdminStatus", _u32), ("MediaConnectState", _u32),
        ("NetworkGuid", _u8 * 16), ("ConnectionType", _u32),
        ("TransmitLinkSpeed", _u64), ("ReceiveLinkSpeed", _u64),
        ("InOctets", _u64), ("InUcastPkts", _u64), ("InNUcastPkts", _u64), ("InDiscards", _u64),
        ("InErrors", _u64), ("InUnknownProtos", _u64), ("InUcastOctets", _u64),
        ("InMulticastOctets", _u64), ("InBroadcastOctets", _u64),
        ("OutOctets", _u64), ("OutUcastPkts", _u64), ("OutNUcastPkts", _u64), ("OutDiscards", _u64),
        ("OutErrors", _u64), ("OutUcastOctets", _u64), ("OutMulticastOctets", _u64),
        ("OutBroadcastOctets", _u64), ("OutQLen", _u64),
    ]


_IF_TYPE_LOOPBACK = 24
_IF_OPER_UP = 1
_FLAG_HARDWARE = 0x01
_FLAG_FILTER = 0x02


def _win_sum_interfaces(rows):
    """rows: (luid, type, oper_status, flags, in_octets, out_octets).

    Keeps up, non-loopback hardware interfaces and skips filter interfaces
    (WFP/QoS layers repeat the counters of the adapter beneath them).
    """
    seen = {}
    for luid, if_type, oper, flags, rx, tx in rows:
        if (oper != _IF_OPER_UP or if_type == _IF_TYPE_LOOPBACK
                or not flags & _FLAG_HARDWARE or flags & _FLAG_FILTER or luid in seen):
            continue
        seen[luid] = (rx, tx)
    if not seen:
        return None
    return sum(v[0] for v in seen.values()), sum(v[1] for v in seen.values())


def _win_cpu_percent(a, b):
    """a, b: (idle, kernel, user) FILETIME totals; kernel includes idle."""
    idle = b[0] - a[0]
    total = (b[1] - a[1]) + (b[2] - a[2])
    return _percent(total - idle, total)


def _win_system_root():
    drive = os.environ.get("SystemDrive", "C:")
    return (drive if re.fullmatch(r"[A-Za-z]:", drive) else "C:") + "\\"


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", _u32), ("dwMemoryLoad", _u32), ("ullTotalPhys", _u64),
                ("ullAvailPhys", _u64), ("ullTotalPageFile", _u64), ("ullAvailPageFile", _u64),
                ("ullTotalVirtual", _u64), ("ullAvailVirtual", _u64),
                ("ullAvailExtendedVirtual", _u64)]


class WindowsProbe:
    @staticmethod
    def _kernel32():
        return ctypes.WinDLL("kernel32", use_last_error=True)

    @staticmethod
    def cpu_sample():
        k = WindowsProbe._kernel32()
        idle, kern, user = _u64(), _u64(), _u64()
        if not k.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return None
        return idle.value, kern.value, user.value

    cpu_percent = staticmethod(_win_cpu_percent)

    @staticmethod
    def memory():
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if not WindowsProbe._kernel32().GlobalMemoryStatusEx(ctypes.byref(st)) or not st.ullTotalPhys:
            return None, None
        # Available includes the standby list, so cache is not counted as used.
        return st.ullTotalPhys - st.ullAvailPhys, st.ullTotalPhys

    @staticmethod
    def disk():
        return _disk(_win_system_root())

    @staticmethod
    def uptime():
        k = WindowsProbe._kernel32()
        k.GetTickCount64.restype = _u64
        return int(k.GetTickCount64() // 1000)

    @staticmethod
    def network():
        if ctypes.sizeof(MIB_IF_ROW2) != 1352:
            return None
        ip = ctypes.WinDLL("iphlpapi")
        ip.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        ip.GetIfTable2.restype = _u32
        ip.FreeMibTable.argtypes = [ctypes.c_void_p]
        ip.FreeMibTable.restype = None
        table = ctypes.c_void_p()
        if ip.GetIfTable2(ctypes.byref(table)) != 0 or not table.value:
            return None
        try:
            n = _u32.from_address(table.value).value
            arr = (MIB_IF_ROW2 * n).from_address(table.value + 8)  # Table[] is 8-aligned
            rows = [(r.InterfaceLuid, r.Type, r.OperStatus, r.InterfaceAndOperStatusFlags,
                     r.InOctets, r.OutOctets) for r in arr]
        finally:
            ip.FreeMibTable(table)
        return _win_sum_interfaces(rows)


# ---------------------------------------------------------------- snapshot

def _probe_for(platform):
    if platform == "darwin":
        return MacProbe
    if platform == "win32":
        return WindowsProbe
    return None


def _collect(probe, sleep=time.sleep, monotonic=time.monotonic):
    out = {}

    def put(key, value):
        if value is not None:
            out[key] = value

    start = monotonic()
    first = _safe(probe.cpu_sample)  # other metrics run inside the CPU window

    put("cores", _safe(os.cpu_count))
    for prefix, fn in (("memory", probe.memory), ("disk", probe.disk)):
        pair = _safe(fn) or (None, None)
        put(prefix + "_used", pair[0])
        put(prefix + "_total", pair[1])
    put("uptime", _safe(probe.uptime))
    net = _safe(probe.network) or (None, None)
    put("rx_bytes", net[0])
    put("tx_bytes", net[1])

    if first is not None:
        remaining = CPU_INTERVAL - (monotonic() - start)
        if remaining > 0:
            sleep(remaining)
        second = _safe(probe.cpu_sample)
        # macOS can return cached host ticks for about a second. Identical
        # counters do not mean 0% load. Bound the total wait to 1.25 seconds.
        for delay in (0.25, 0.75):
            if second is not None and second != first:
                break
            sleep(delay)
            second = _safe(probe.cpu_sample)
        if second is not None and second != first:
            put("cpu", _safe(lambda: probe.cpu_percent(first, second)))
    return out


def local_snapshot() -> dict:
    """Snapshot of this machine; {} on unsupported platforms."""
    probe = _probe_for(sys.platform)
    if probe is None:
        return {}
    return _collect(probe)
