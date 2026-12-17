"""Read the same bounded, numeric usage windows as the macOS meter."""
from datetime import datetime
import json
import os
from pathlib import Path
from itertools import islice
import win_provider

TAIL = 128 * 1024


def window(value, reset=None):
    if type(value) not in (int, float) or not 0 <= value <= 100:
        return None
    reset = reset * 1000 if type(reset) is int and 0 < reset <= 8_640_000_000_000 else None
    return {"usedPct": value, "resetAtMs": reset}


def record(raw):
    if b'"token_count"' not in raw or b'"event_msg"' not in raw:
        return None
    try:
        event = json.loads(raw)
        data = event["payload"]
        limits = data["rate_limits"]
        if event["type"] != "event_msg" or data["type"] != "token_count" or limits["limit_id"] != "codex":
            return None
        stamp = event["timestamp"]
        if not stamp.endswith("Z"):
            return None
        observed = int(datetime.fromisoformat(stamp).timestamp() * 1000)
        plan = limits.get("plan_type")
        keys = {300: "session", 10080: "weekly"}
        result = dict(observedAtMs=observed, session=None, weekly=None,
                      plan=plan if plan in ("free","go","plus","pro","team","business","enterprise","edu") else None)
        for key in ("primary", "secondary"):
            item = limits.get(key) or {}
            duration = item.get("window_minutes", item.get("window_duration_mins"))
            if duration in keys:
                result[keys[duration]] = window(item.get("used_percent"), item.get("resets_at"))
        return observed, result if result["session"] or result["weekly"] else None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError, RecursionError):
        return None


def folders(parent, digits):
    if not win_provider.check_folder(parent):
        return []
    return sorted((p for p in islice(parent.iterdir(), 512)
                   if len(p.name) == digits and p.name.isdigit() and win_provider.check_folder(p)), reverse=True)


def codex(root):
    days = (day for year in folders(root, 4)[:2] for month in folders(year, 2)[:2] for day in folders(month, 2))
    candidates = []
    for day in islice(days, 3):
        for path in islice(day.iterdir(), 512):
            if path.match("rollout-*.jsonl") and win_provider.trusted_file(path):
                candidates.append((path.stat().st_mtime, path))
    newest = (0, None)
    for _, path in sorted(candidates, reverse=True)[:8]:
        with path.open("rb") as f:
            start = max(0, os.fstat(f.fileno()).st_size - TAIL)
            f.seek(start)
            lines = f.read(TAIL).splitlines()
        for line in lines[1 if start else 0:]:
            item = record(line)
            if item and item[0] > newest[0]:
                newest = item
    return newest[1]


def claude(path):
    if not win_provider.trusted_file(path) or path.stat().st_size > TAIL:
        return None
    with path.open("rb") as f:
        data = json.loads(f.read(TAIL))
    if data["version"] not in (1, 2):
        return None
    sample = max((s for s in data["samples"] if type(s.get("t")) is int and 0 < s["t"] < 8640000000000000),
                 key=lambda s: s["t"])
    return dict(observedAtMs=sample["t"], session=window(sample["u"].get("fh")),
                weekly=window(sample["u"].get("sd")), plan=None)


def snapshot():
    result = {}
    for key, reader, path in (("codex", codex, Path.home() / ".codex/sessions"),
                              ("claude", claude, Path(os.environ["APPDATA"]) / "Claude/plan-usage-history.json")):
        try:
            result[key] = reader(path)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            pass
    return result
