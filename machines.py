"""Demand-driven machine analytics for the authenticated desktop."""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time

import core
import machine_local
import pc
import server_host


RANGES = {"1h": (3600, 30), "24h": (86400, 300), "7d": (604800, 1800), "30d": (2592000, 7200)}
HISTORY = """
    CREATE TABLE IF NOT EXISTS machine_samples (
        device BLOB NOT NULL, slot INTEGER NOT NULL, observed INTEGER NOT NULL,
        cpu REAL, memory REAL, disk REAL, rx REAL, tx REAL,
        PRIMARY KEY(device, slot)
    ) WITHOUT ROWID
"""
SERIES = """
    SELECT min(observed) AS start, max(observed) AS end, round(avg(cpu), 1) AS cpu,
           max(cpu) AS peak, round(avg(memory), 1) AS memory, round(avg(disk), 1) AS disk,
           round(avg(rx)) AS rx, round(avg(tx)) AS tx, count(*) AS samples,
           count(cpu) AS cpu_count, count(memory) AS memory_count, count(disk) AS disk_count,
           count(rx) AS rx_count, count(tx) AS tx_count, max(memory) AS memory_peak,
           max(disk) AS disk_peak, max(rx) AS rx_peak, max(tx) AS tx_peak
      FROM machine_samples
     WHERE device=? AND slot BETWEEN ? AND ? AND observed BETWEEN ? AND ?
     GROUP BY slot / ? ORDER BY slot / ?
"""


def configured():
    # The chat protocol calls the local slot "mac" on both desktop platforms.
    if os.name == "nt":
        return {"mac": ("Windows", "local")}
    targets = {"mac": ("macOS", "local")}
    for key, system in (("pc", "Windows"), ("server", "Linux")):
        if key in server_host.REMOTES:
            targets[key] = (system, server_host.REMOTES[key])
    return targets


def _device_key(key, identity):
    # A replacement connection starts its own history. Never persist an SSH
    # destination, account, address, machine name or command in sample rows.
    return hashlib.sha256(json.dumps([key, identity], sort_keys=True).encode()).digest()


def _clean(raw):
    if not isinstance(raw, dict):
        return {}
    result = {}
    for key, limit in (("cpu", 100), ("cores", 65536), ("uptime", 10 ** 10),
                       ("memory_used", 2 ** 60), ("memory_total", 2 ** 60),
                       ("disk_used", 2 ** 70), ("disk_total", 2 ** 70),
                       ("rx_bytes", 2 ** 64), ("tx_bytes", 2 ** 64)):
        n = raw.get(key)
        if type(n) not in (int, float) or not 0 <= n <= limit:
            continue
        if key == "cores" and (type(n) is not int or n == 0):
            continue
        result[key] = round(n, 1) if key == "cpu" else int(n)
    for field in ("memory", "disk"):
        used, total = result.get(field + "_used"), result.get(field + "_total")
        if total and used is not None and used <= total:
            result[field] = round(100 * used / total, 1)
        else:
            result.pop(field + "_total", None)
            result.pop(field + "_used", None)
    if result and isinstance(raw.get("name"), str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", raw["name"]):
        result["name"] = raw["name"]
    return result


def _rates(metrics, previous, elapsed):
    # Interface counters may reset on reboot, or when switching networks.
    valid = (previous and 0 < elapsed <= 90 and
             metrics.get("uptime", 0) >= previous.get("uptime", 0))
    for field in ("rx", "tx"):
        key = field + "_bytes"
        latest = metrics.pop(key, None)
        first = previous.get(key)
        if valid and first is not None and latest is not None and latest >= first:
            metrics[field] = round((latest - first) / elapsed)


class Monitor:
    """One instance per desktop. No scheduler, socket listener or background SSH."""

    def __init__(self, chat):
        self.chat = chat
        self.targets = configured()
        self.locks = {key: threading.Lock() for key in self.targets}
        self.last = {}
        self.counters = {}
        self.cleaned = 0

    def inventory(self):
        rows = {key: dict(id=key, system=system, running=[], queued=[])
                for key, (system, _) in self.targets.items()}
        # Count actual jobs by their frozen destination, including queued jobs
        # on a different computer from the one selected in the editor.
        with self.chat.lock:
            for state, jobs in (("running", self.chat.executing), ("queued", self.chat.pending)):
                for job in jobs.values():
                    machine = job.options.get("machine", "mac")
                    if machine in rows:
                        rows[machine][state].append(job.cid)
        return {"machines": list(rows.values())}

    def _sample(self, key):
        previous = self.last.get(key)
        if previous and time.monotonic() - previous[0] < 5:
            return previous[1], False
        try:
            if key == "mac":
                raw = machine_local.local_snapshot()
                raw["name"] = core._machine_label()
            elif key == "pc":
                raw = pc.metrics()
            else:
                raw = server_host.metrics()
            values = _clean(raw)
        except (OSError, pc.PCError, server_host.ServerError, ValueError):
            values = {}
        now, tick = int(time.time()), time.monotonic()
        online = bool(values) or key == "mac"
        counters = {field: values[field] for field in ("uptime", "rx_bytes", "tx_bytes") if field in values}
        _rates(values, self.counters.get(key, {}), tick - previous[0] if previous else 0)
        self.counters[key] = counters
        waiting = any(name in counters for name in ("rx_bytes", "tx_bytes")) and not ({"rx", "tx"} & values.keys())
        sample = dict(online=online, checked=now, metrics=values, network_pending=waiting)
        self.last[key] = (tick, sample)
        return sample, True

    def _history(self, device, sample, fresh, period):
        span, step = RANGES[period]
        now = sample["checked"]
        start = now - span
        metrics = sample["metrics"]
        with self.chat.lock, self.chat.db as db:
            db.execute(HISTORY)
            if now - self.cleaned >= 86400:
                db.execute("DELETE FROM machine_samples WHERE slot < ?", ((now - RANGES["30d"][0]) // 30,))
                self.cleaned = now
            if fresh and sample["online"] and metrics:
                db.execute("INSERT OR REPLACE INTO machine_samples VALUES (?,?,?,?,?,?,?,?)",
                           (device, now // 30, now, *(metrics.get(k) for k in ("cpu", "memory", "disk", "rx", "tx"))))
            last = db.execute("SELECT observed FROM machine_samples WHERE device=? ORDER BY slot DESC LIMIT 1",
                              (device,)).fetchone()
            seen = last[0] if last else None
            series = [dict(row) for row in db.execute(SERIES, (device, start // 30, now // 30,
                                                               start, now, step // 30, step // 30))]
        return dict(series=series, last_seen=seen, span=span, step=step)

    def read(self, path):
        if path == "/api/machines":
            return self.inventory()
        match = re.fullmatch(r"/api/machines/(mac|pc|server)/(1h|24h|7d|30d)", path)
        if not match or match[1] not in self.targets:
            raise core.Problem(404, "Machine not found.")
        key, period = match.groups()
        with self.locks[key]:
            # Each device gets its own request and lock. Never block the chat
            # database or a second machine while waiting for a slow SSH peer.
            sample, fresh = self._sample(key)
            device = _device_key(key, self.targets[key][1])
            try:
                history = self._history(device, sample, fresh, period)
            except sqlite3.Error:
                history = dict(series=[], history_unavailable=True)
            return dict(sample, **history)
