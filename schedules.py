"""Desktop user loops. Only the native chat queue can start a provider."""
from datetime import datetime, timedelta
import hashlib
import re
import sqlite3
import threading

from core import PROVIDERS, Problem, identifier, now

POLL_SECONDS = 5
MAX_LAG_MS = 3 * POLL_SECONDS * 1000
FIELDS = ("name", "prompt", "workspace_id", "provider", "kind", "minutes", "at")


def _next(loop, stamp):
    """The next future slot, preserving interval phase and using the Mac's local clock."""
    if loop["kind"] == "manual":
        return None
    if loop["kind"] == "interval":
        period = loop["minutes"] * 60_000
        anchor = loop.get("next_run") or stamp
        return anchor + (1 + (stamp - anchor) // period) * period
    hour, minute = map(int, loop["at"].split(":"))
    day = datetime.fromtimestamp(stamp / 1000).date()
    # Skip a nonexistent spring-forward time. Run the first fall-back occurrence only.
    for offset in range(3):
        local = datetime.combine(day + timedelta(days=offset), datetime.min.time()).replace(hour=hour, minute=minute)
        due = int(local.timestamp() * 1000)
        if due > stamp and datetime.fromtimestamp(due / 1000) == local:
            return due
    raise ValueError("Invalid local time")


def _validate(chat, body):
    if set(body) != {"action", "id", *FIELDS}:
        raise Problem(400, "Provide the loop name, prompt, agent, folder and schedule.")
    for key, limit in (("name", 120), ("prompt", 32000)):
        value = body[key]
        if (not isinstance(value, str) or not 0 < len(value.strip()) <= limit or
                "\0" in value or re.search(r"[\ud800-\udfff]", value)):
            raise Problem(400, f"Enter a {key} of up to {limit:,} characters.")
    if body["provider"] not in PROVIDERS:
        raise Problem(400, "Choose Codex or Claude.")
    kind, minutes, at = body["kind"], body["minutes"], body["at"]
    if not ((kind == "manual" and minutes is None and at is None) or
            (kind == "interval" and type(minutes) is int and 1 <= minutes <= 525600 and at is None) or
            (kind == "daily" and minutes is None and isinstance(at, str) and
             re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", at, re.ASCII))):
        raise Problem(400, "Choose a whole number of minutes or a daily time.")
    chat.workspace(identifier(body["workspace_id"]))
    return dict(body, name=body["name"].strip(), prompt=body["prompt"].strip())


def _snapshot(chat):
    loops = [dict(row, enabled=bool(row["enabled"])) for row in chat.db.execute(
        "SELECT * FROM schedules ORDER BY next_run IS NULL, next_run, name COLLATE NOCASE")]
    runs = [dict(row) for row in chat.db.execute("""
        SELECT s.id,s.name,r.stamp,r.source,t.chat_id,coalesce(t.status,r.outcome) AS status
        FROM schedule_runs r JOIN schedules s ON s.id=r.schedule_id
        LEFT JOIN turns t ON t.request_id=r.request_id ORDER BY r.rowid DESC LIMIT 50""")]
    return {"loops": loops, "runs": runs, "active": sum(item["enabled"] for item in loops)}


def _dispatch(chat, loop, stamp, key, *, automatic=False, skip=None):
    """Commit a claim before dispatch. A crash can lose a slot but cannot replay one."""
    rid = "schedule_" + hashlib.sha256((loop["id"] + "/" + key).encode()).hexdigest()
    if chat.db.execute("SELECT 1 FROM schedule_runs WHERE request_id=?", (rid,)).fetchone():
        # A local-clock correction may select a calendar slot already claimed.
        if automatic:
            with chat.db:
                chat.db.execute("UPDATE schedules SET next_run=? WHERE id=?", (_next(loop, stamp), loop["id"]))
        return
    if not skip and (chat.busy() or chat.executing):
        if not automatic:
            raise Problem(409, "This computer is busy. Try again after the current turn finishes.")
        skip = "busy"
    with chat.db:
        if automatic:
            chat.db.execute("UPDATE schedules SET next_run=? WHERE id=?", (_next(loop, stamp), loop["id"]))
        chat.db.execute("INSERT INTO schedule_runs VALUES (?,?,?,?,?)",
                        (rid, loop["id"], stamp, "scheduled" if automatic else "manual", skip or "interrupted"))
    if skip:
        return
    try:
        chat.submit(dict(request_id=rid, provider=loop["provider"], text=loop["prompt"],
                         workspace_id=loop["workspace_id"], title=loop["name"], permission="read-only"))
    except Problem:
        with chat.db:
            chat.db.execute("UPDATE schedule_runs SET outcome='error' WHERE request_id=?", (rid,))
        if not automatic:
            raise


class Scheduler:
    def __init__(self, chat):
        self.chat = chat
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._work, name="local-schedules", daemon=True)
        with chat.lock, chat.db:
            chat.db.executescript("""
                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, prompt TEXT NOT NULL, workspace_id TEXT NOT NULL,
                    provider TEXT NOT NULL, kind TEXT NOT NULL, minutes INTEGER, at TEXT,
                    enabled INTEGER NOT NULL, next_run INTEGER);
                CREATE TABLE IF NOT EXISTS schedule_runs (
                    request_id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL REFERENCES schedules(id),
                    stamp INTEGER NOT NULL, source TEXT NOT NULL, outcome TEXT NOT NULL);
            """)
            self.last_poll = now()
            # Startup never reclaims a missed slot, even if the app was closed briefly.
            for row in chat.db.execute("SELECT * FROM schedules WHERE enabled AND next_run<=?", (self.last_poll,)).fetchall():
                chat.db.execute("UPDATE schedules SET next_run=? WHERE id=?", (_next(dict(row), self.last_poll), row["id"]))

    def _work(self):
        while not self.stop.wait(POLL_SECONDS):
            try:
                self.tick()
            except sqlite3.Error:
                # The next pass uses the persisted claim. Never retry an uncertain submission here.
                continue

    def tick(self):
        with self.chat.lock:
            if self.stop.is_set() or self.chat.closed:
                return
            stamp = now()
            stale = stamp - self.last_poll > MAX_LAG_MS
            self.last_poll = stamp
            due = self.chat.db.execute(
                "SELECT * FROM schedules WHERE enabled AND next_run<=? ORDER BY next_run", (stamp,)).fetchall()
            for row in due:
                _dispatch(self.chat, dict(row), stamp, "slot/" + str(row["next_run"]),
                          automatic=True, skip="missed" if stale or stamp - row["next_run"] > MAX_LAG_MS else None)

    def change(self, body):
        chat, action = self.chat, body.get("action")
        loop_id = identifier(body.get("id"))
        row = chat.db.execute("SELECT * FROM schedules WHERE id=?", (loop_id,)).fetchone()
        if action == "create":
            item = _validate(chat, body)
            if row:
                if any(row[key] != item[key] for key in FIELDS):
                    raise Problem(409, "A different loop already uses this ID.")
                return
            with chat.db:
                chat.db.execute("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,?,1,?)",
                                (loop_id, *(item[key] for key in FIELDS), _next(item, now())))
            return
        if not row:
            raise Problem(404, "Loop not found.")
        if action in ("resume", "pause") and set(body) == {"action", "id"}:
            enabled = action == "resume"
            if enabled != bool(row["enabled"]):
                if enabled:
                    chat.workspace(row["workspace_id"])
                with chat.db:
                    chat.db.execute("UPDATE schedules SET enabled=?,next_run=? WHERE id=?",
                                    (enabled, _next(dict(row), now()) if enabled else None, loop_id))
            return
        if action == "run" and set(body) == {"action", "id", "request_id", "confirmed"} and body["confirmed"] is True:
            _dispatch(chat, dict(row), now(), "manual/" + identifier(body["request_id"]))
            return
        raise Problem(400, "Choose Pause, Resume or confirm Run now.")


def start(server):
    with server.chat.lock:
        if getattr(server, "schedules", None) is None:
            server.schedules = Scheduler(server.chat)
            server.schedules.thread.start()


def stop(server):
    with server.chat.lock:
        controller = getattr(server, "schedules", None)
        if controller is None:
            return
        controller.stop.set()
        server.schedules = None
    controller.thread.join()


def route(server, method, path, body):
    if path != "/api/schedules" or method not in ("GET", "POST"):
        return None
    with server.chat.lock:
        controller = getattr(server, "schedules", None)
        if controller is None or server.chat.closed:
            raise Problem(503, "Local loops are unavailable.")
        if method == "POST":
            controller.change(body)
        return _snapshot(server.chat)
