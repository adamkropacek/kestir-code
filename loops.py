"""Maintenance loops that run inside the KESTIR Core process, only while it is open.

    controller = loops.install(server)   # after server.chat exists
    controller.status() / .run(id) / .configure(id, enabled)
    controller.close()                   # before server.server_close()

Every pass holds server.chat.lock and uses the server's own connection. Unknown ids raise
ValueError. Intervals are in seconds, last_run is in milliseconds. Settings and counters
live in memory. No pass sends a message, edits message text or starts a provider.

ServerLoops is separate: a read-only view of the timers that run on the server.
"""

import http.client
import ipaddress
import json
import os
import socket
import sqlite3
import ssl
import stat
import sys
import threading
import time

import server_host

BUDGET = 2.0  # Longest time, in seconds, one pass may keep the app waiting.
LOCK_WAIT = 5.0
DAMAGED = "Problem: database is damaged, nothing was changed"
BY_CHAT = "CREATE INDEX by_chat ON turns(chat_id,seq)"
INTERRUPTED = "Interrupted. This message will not be sent again automatically."


def count(number, one, many=None):
    return f"{number} {one if number == 1 else many or one + 's'}"


def index_sql(db):
    return dict(tuple(row) for row in db.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"))


def database_path(db):
    return next((row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"), "")


def check_database(chat, indexes):
    path = database_path(chat.db)
    if path and not os.path.exists(path):
        return "Problem: database file is missing from disk", 0
    if [row[0] for row in chat.db.execute("PRAGMA quick_check(5)")] != ["ok"]:
        # Writing to a damaged file can destroy what is still readable.
        return DAMAGED, 0
    missing = indexes.keys() - index_sql(chat.db).keys()
    for name in sorted(missing):
        chat.db.execute(indexes[name])
    return (f"Restored {count(len(missing), 'index', 'indexes')}" if missing else "Healthy"), len(missing)


def check_drafts(chat, indexes):
    columns = {row[1] for row in chat.db.execute("PRAGMA table_info(drafts)")}
    if not {"chat_id", "request_id", "text", "provider"} <= columns:
        return "Skipped: no compatible drafts table", 0
    # A draft is stale only if its own request was committed with identical text, in the
    # same chat and for the same provider. A draft outside any chat must match the turn
    # that opened its chat. Anything else is kept.
    with chat.db:
        stale = chat.db.execute("""
            SELECT chat_id,request_id,text,provider FROM drafts WHERE EXISTS (
                SELECT 1 FROM turns t JOIN chats c ON c.id=t.chat_id
                WHERE t.request_id=drafts.request_id COLLATE BINARY AND t.text=drafts.text COLLATE BINARY
                AND coalesce(t.turn_provider,c.provider)=drafts.provider
                AND (t.chat_id=drafts.chat_id OR (
                    NOT EXISTS (SELECT 1 FROM chats WHERE id=drafts.chat_id)
                    AND NOT EXISTS (SELECT 1 FROM turns e WHERE e.chat_id=t.chat_id AND e.seq<t.seq))))
            """).fetchall()
        for row in stale:
            chat._promote_followup(*row)
        dropped = len(stale)
    return (f"Removed {count(dropped, 'sent draft')}" if dropped else "No stale drafts"), dropped


def check_turns(chat, indexes):
    """Release chats blocked by an active turn that no worker owns. Never dispatches the turn."""
    # Core inserts a turn and registers its job under one lock hold, so inside the lock
    # an active turn with no job can never finish on its own.
    owned = set(chat.pending) | {job.rid for job in chat.executing.values()}
    orphans = [tuple(row) for row in chat.db.execute(
        "SELECT request_id, chat_id FROM turns WHERE status IN ('queued','running')") if row[0] not in owned]
    if orphans:
        message = getattr(sys.modules.get(type(chat).__module__), "INTERRUPTED", INTERRUPTED)
        with chat.db:
            for rid, cid in orphans:
                chat.db.execute("UPDATE turns SET status='interrupted', error=? WHERE request_id=?", (message, rid))
                chat.db.execute("UPDATE chats SET updated_at=max(updated_at+1,?) WHERE id=?",
                                (time.time_ns() // 1_000_000, cid))
    if not all(thread.is_alive() for thread in chat.threads):
        return "Problem: a reply worker stopped, restart the app", len(orphans)
    return (f"Released {count(len(orphans), 'stuck message')}" if orphans else "No stuck messages"), len(orphans)


def check_access(chat, indexes):
    path = database_path(chat.db)
    if not path:
        return "Skipped: no database file", 0
    fixed = 0
    for target in (os.path.dirname(path), path, path + "-journal", path + "-wal", path + "-shm"):
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            continue
        if os.name == "nt":
            from windows.storage import safe_entry
            if not safe_entry(target):
                return "Problem: unexpected link in local data", fixed
            continue
        if stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid():
            return "Problem: data folder has an unexpected owner or link", fixed
        if info.st_mode & 0o077:
            os.chmod(target, stat.S_IMODE(info.st_mode) & 0o700)
            fixed += 1
    if os.name == "nt":
        return "Local files checked for links", fixed
    return (f"Restricted {count(fixed, 'item')} to your account" if fixed else "Private"), fixed


# id: (name, interval in seconds, check returning (result, repairs))
CHECKS = {
    "database": ("Database check", 900, check_database),
    "drafts": ("Draft cleanup", 60, check_drafts),
    "turns": ("Stuck messages", 30, check_turns),
    "access": ("File privacy", 300, check_access),
}


class Controller:
    def __init__(self, chat):
        self.chat = chat
        with chat.lock:
            # Core has just declared its indexes, so these are the definitions to restore later.
            self.indexes = {"by_chat": BY_CHAT, **index_sql(chat.db)}
        self.checks = dict(CHECKS)
        self.loops = {key: {"id": key, "name": name, "enabled": True, "interval": interval,
                            "last_run": None, "result": "Not run yet", "repairs": 0}
                      for key, (name, interval, _) in self.checks.items()}
        self.due = dict.fromkeys(self.checks, time.monotonic())
        self.stopping = False
        self.wake = threading.Condition()
        self.thread = threading.Thread(target=self._work, name="kestir-loops", daemon=True)
        self.thread.start()

    def status(self):
        with self.wake:
            return {"loops": [dict(loop) for loop in self.loops.values()]}

    def configure(self, id, enabled):
        if id not in self.checks or not isinstance(enabled, bool):
            raise ValueError("Unknown loop or setting.")
        with self.wake:
            if enabled and not self.loops[id]["enabled"]:
                self.due[id] = time.monotonic()
            self.loops[id]["enabled"] = enabled
            self.wake.notify_all()
        return self.status()

    def run(self, id):
        """Run one pass now, in the calling thread. Works for a disabled loop too."""
        if id not in self.checks:
            raise ValueError("Unknown loop.")
        self._pass(id)
        return self.status()

    def close(self):
        with self.wake:
            self.stopping = True
            self.wake.notify_all()
        if self.thread is not threading.current_thread():
            self.thread.join()

    def _work(self):
        while True:
            with self.wake:
                while not self.stopping:
                    due, key = min(((self.due[key], key) for key, loop in self.loops.items() if loop["enabled"]),
                                   default=(None, None))
                    wait = None if key is None else due - time.monotonic()
                    if wait is not None and wait <= 0:
                        break
                    self.wake.wait(wait)
                if self.stopping:
                    return
            self._pass(key)

    def _pass(self, key):
        try:
            result, repairs = self._check(self.checks[key][2])
        except Exception as exc:
            # The type is enough to act on. Messages could carry paths or stored text.
            result, repairs = f"Failed: {type(exc).__name__}", 0
        with self.wake:
            loop = self.loops[key]
            loop.update(last_run=time.time_ns() // 1_000_000, result=result, repairs=loop["repairs"] + repairs)
            self.due[key] = time.monotonic() + loop["interval"]

    def _check(self, check):
        chat = self.chat
        if not chat.lock.acquire(timeout=LOCK_WAIT):
            return "Skipped: app is busy", 0
        try:
            if self.stopping:
                return "Skipped: app is closing", 0
            # Core sets closed under this lock before it closes the connection, and also
            # when it could not record a reply. The connection is off limits in both cases.
            if chat.closed:
                return "Skipped: chat is closed, restart the app if it stays open", 0
            if chat.db.in_transaction:
                return "Skipped: another write is open", 0
            deadline = time.monotonic() + BUDGET

            def expired():
                return self.stopping or time.monotonic() > deadline
            chat.db.set_progress_handler(expired, 10_000)
            try:
                return check(chat, self.indexes)
            except sqlite3.DatabaseError as exc:
                # Heavier damage raises instead of appearing in the quick_check report.
                code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                    return DAMAGED, 0
                if code == sqlite3.SQLITE_INTERRUPT:
                    return "Incomplete: stopped to keep the app responsive", 0
                raise
            finally:
                chat.db.set_progress_handler(None, 0)
        finally:
            chat.lock.release()


def install(server):
    return Controller(server.chat)


SERVER_HOST = server_host.REMOTES.get("loops_host")
SERVER_PATH = "/server-loops/status"
SERVER_TIMEOUT = 10
SERVER_LIMIT = 256 * 1024
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
REUSE = 5  # Seconds. The server caches its own answer for the same time.
CURRENT = 90  # Seconds. Three missed refreshes and the rows are no longer current.
STATES = ("running", "succeeded", "failed", None)
LAST_DATE = 8_640_000_000_000_000  # The latest millisecond a browser can show as a date.


class TailnetConnection(http.client.HTTPSConnection):
    """HTTPS that refuses to leave Tailscale, whatever DNS answers. http.client uses no proxy."""

    def connect(self):
        rows = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        address = next((row[4][0] for row in rows
                        if any(ipaddress.ip_address(row[4][0]) in network for network in TAILNET)), None)
        if address is None:
            raise OSError("Not a Tailscale address.")
        plain = socket.create_connection((address, self.port), self.timeout)
        try:
            self.sock = ssl.create_default_context().wrap_socket(plain, server_hostname=self.host)
        except BaseException:
            plain.close()
            raise


def fetch_server_loops(connect=TailnetConnection):
    """One GET without credentials. http.client follows no redirect, so any other status fails."""
    if not SERVER_HOST:
        raise OSError("Server loops are not configured.")
    connection = connect(SERVER_HOST, timeout=SERVER_TIMEOUT)
    try:
        connection.request("GET", SERVER_PATH, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Unexpected status.")
        body = response.read(SERVER_LIMIT + 1)
    finally:
        connection.close()
    if len(body) > SERVER_LIMIT:
        raise ValueError("Unexpected size.")
    return body


def parse_server_loops(body):
    """Return (rows, time in ms). Only the documented fields pass, one wrong field rejects the answer."""
    def text(value, limit=500):
        return isinstance(value, str) and len(value) <= limit

    def moment(value):
        return type(value) is int and 0 <= value <= LAST_DATE

    fields = {
        "id": lambda value: text(value, 200) and value != "",
        "name": lambda value: text(value, 200) and value != "",
        "description": text, "host": text, "schedule": text,
        "enabled": lambda value: type(value) is bool,
        "state": lambda value: value is None or text(value) and value in STATES,
        "lastRunAt": lambda value: value is None or moment(value),
        "nextRunAt": lambda value: value is None or moment(value),
    }
    data = json.loads(body)
    rows = data["loops"]
    if not moment(data["generatedAt"]) or not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("Unexpected answer.")
    if not all(valid(row[key]) for row in rows for key, valid in fields.items()):
        raise ValueError("Unexpected loop.")
    return [{key: row[key] for key in fields} for row in rows], data["generatedAt"]


class ServerLoops:
    """Last known server timers, kept in memory. Nothing is read until a window asks for them."""

    def __init__(self, fetch=fetch_server_loops):
        self.fetch = fetch
        self.lock = threading.Lock()
        self.loops, self.updated_at = [], None
        self.failed = self.pending = False
        self.tried = self.read = None

    def status(self):
        """Answer at once with what is known and, if that is old, start one read in the background."""
        with self.lock:
            # Wall clock, because the monotonic clock stops while the Mac sleeps.
            now = time.time()
            if not self.pending and (self.tried is None or not 0 <= now - self.tried < REUSE):
                threading.Thread(target=self._refresh, name="kestir-server-loops", daemon=True).start()
                self.pending = True
            old = self.read is not None and not 0 <= now - self.read <= CURRENT
            return {"loops": [dict(loop) for loop in self.loops], "updated_at": self.updated_at,
                    "failed": self.failed, "stale": self.failed or old, "pending": self.pending}

    def _refresh(self):
        answer = None
        try:
            answer = parse_server_loops(self.fetch())
        except Exception:
            pass  # The page only says that the jobs can't be reached. Reasons could name private hosts.
        with self.lock:
            self.tried = time.time()
            self.failed, self.pending = answer is None, False
            if answer is not None:
                self.loops, self.updated_at = answer
                self.read = self.tried
