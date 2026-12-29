"""Private, single-user KESTIR chat. Bind exclusively to IPv4 loopback."""

import base64
import binascii
import hashlib
import hmac
import json
import os
if os.name == "nt":
    from windows import storage
else:
    import fcntl
import inspect
from dataclasses import dataclass, field
import re
import signal
import socket
import sqlite3
import struct
import tempfile
import threading
import time
import unicodedata
import uuid
import zlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import accounts
import ollama_local
import events
import run_history
import ecosystem
import run_record
import providers
import server_host
from providers import native_provider


def initial_title(text, project=None):
    if Path(__file__).with_name("sources.py").is_file():
        try:
            from sources import title_for
            value = title_for(text, project=project)
            if isinstance(value, str) and value.strip():
                return value.strip()[:140]
        except Exception:
            pass
    # Never echo an unfiltered prompt if the title formatter is unavailable.
    return "Chat" if text.strip() else "Screenshot"


PORT = 42817
STATE = (Path(os.environ["LOCALAPPDATA"]) / "KESTIR Core" / "Local" if os.name == "nt"
         else Path.home() / "Library/Application Support/KESTIR Core")
INDEX = Path(__file__).with_name("index.html")
MAX_IMAGE = 5 * 1024 * 1024
# Bound per-turn file/argument overhead as well as the encoded bytes.
# The request digest records the image count in one byte.
MAX_IMAGES = 100
MAX_IMAGE_TOTAL = 20 * 1024 * 1024
MAX_BODY = 8 * 1024 * 1024
MAX_MESSAGE_BODY = 28 * 1024 * 1024  # 20 MiB in base64 plus text and JSON
PNG_PREFIX = "data:image/png;base64,"
ACTIVE = ("queued", "running")
INTERRUPTED = "Interrupted. This message will not be sent again automatically."
FAILED = "The run ended unexpectedly. Check for file changes before retrying."
SENT_TOGETHER = "Sent together with the next message."



class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value):
        raise Problem(400, "Invalid or missing ID.")
    return value


def png(value):
    if value is None:
        return None
    invalid = Problem(400, "Attach a PNG screenshot up to 5 MB.")
    if (not isinstance(value, str) or not value.startswith(PNG_PREFIX)
            or len(value) > len(PNG_PREFIX) + ((MAX_IMAGE + 2) // 3) * 4):
        raise invalid
    try:
        data = base64.b64decode(value[len(PNG_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        raise invalid
    if not (45 <= len(data) <= MAX_IMAGE) or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise invalid
    # Inspect the container without inflating untrusted pixel data.
    offset, has_pixels = 8, False
    while offset + 12 <= len(data):
        size, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + size + 12
        if end > len(data) or zlib.crc32(data[offset + 4:end - 4]) != struct.unpack_from(">I", data, end - 4)[0]:
            raise invalid
        if offset == 8:
            if tag != b"IHDR" or size != 13:
                raise invalid
            w, h = struct.unpack_from(">II", data, 16)
            if not (0 < w <= 8192 and 0 < h <= 8192 and w * h <= 24_000_000):
                raise invalid
        elif tag in (b"IHDR", b"acTL"):
            raise invalid
        if tag == b"IDAT" and size:
            has_pixels = True
        if tag == b"IEND":
            if size or end != len(data) or not has_pixels:
                raise invalid
            return data
        offset = end
    raise invalid


def message_images(body):
    """Keep the original single-image provider contract and reject ambiguous input."""
    if "images" not in body:
        return png(body.get("image"))
    values = body["images"]
    if body.get("image") is not None or not isinstance(values, list):
        raise Problem(400, "Use a single image or one list of images.")
    if len(values) > MAX_IMAGES:
        raise Problem(400, f"Attach up to {MAX_IMAGES} images per message.")
    images, total = [], 0
    for value in values:
        data = png(value)
        if data is None:
            raise Problem(400, "Each attachment must be a PNG screenshot.")
        total += len(data)
        if total > MAX_IMAGE_TOTAL:
            raise Problem(400, "Attach up to 20 MB of screenshots per message.")
        images.append(data)
    if len(images) > 1:
        return tuple(images)
    return images[0] if images else None


def now():
    return time.time_ns() // 1_000_000


MAX_PENDING = 40
# A new conversation must not wait for unrelated ones. This only guards against a runaway.
WORKERS_PER_HOST = 10
RUN_FIELDS = ("permission", "effort", "model", "speed", "machine", "workspace_id", "pc_workspace", "server_workspace")
REMOTE_FOLDERS = {"pc": "pc_workspace", "server": "server_workspace"}
DRAFT_FIELDS = {*RUN_FIELDS, "remote_enabled"}
SETTINGS = {"title", "group", "color", *DRAFT_FIELDS}
PROVIDERS = ("codex", "claude")
CHAT_PROVIDERS = (*PROVIDERS, "custom")
PERMISSIONS = ("read-only", "workspace-write", "bypass")
EFFORT = ("default", "auto", *providers.CODEX_EFFORTS)
COLUMNS = {
    # A title is automatic only while it matches the last value we supplied.
    # Keep this marker out of the web and phone response schemas.
    "generated_title": "TEXT",
    "title_source": "TEXT",
    "remote_enabled": "INTEGER NOT NULL DEFAULT 1",
    "archived": "INTEGER NOT NULL DEFAULT 0",
    "pinned": "INTEGER NOT NULL DEFAULT 0",
    "pin_rank": "INTEGER",
    "unread_request_id": "TEXT",
    "source_seen": "INTEGER",
    "source_active": "INTEGER",
    "source_project": "TEXT",
    "source_machine": "TEXT",
    "group_name": "TEXT NOT NULL DEFAULT ''",
    "sidebar_parent": "TEXT",  # NULL follows the real branch, '' is an explicit root.
    "color": "TEXT NOT NULL DEFAULT ''",
    "permission": "TEXT NOT NULL DEFAULT 'read-only'",
    "effort": "TEXT NOT NULL DEFAULT 'default'",
    "workspace_id": "TEXT NOT NULL DEFAULT 'default'",
    "model": "TEXT NOT NULL DEFAULT ''",
    "speed": "TEXT NOT NULL DEFAULT 'standard'",
    "machine": "TEXT NOT NULL DEFAULT 'mac'",
    "pc_workspace": "TEXT NOT NULL DEFAULT 'default'",
    "server_workspace": "TEXT NOT NULL DEFAULT 'default'",
    "parent_id": "TEXT", "parent_request_id": "TEXT",
    "detached_prefix": "INTEGER NOT NULL DEFAULT 0",
    "is_subsession": "INTEGER NOT NULL DEFAULT 0",
}
TURN_COLUMNS = {
    "run_record": "TEXT",  # No prompts, commands, paths or instructions.
    "plan_snapshot": "TEXT",  # Filtered public checklist only, no raw tool data.
    "separate_turn": "INTEGER NOT NULL DEFAULT 0",
    "shared_revision": "TEXT NOT NULL DEFAULT ''",
    "context_scope": "TEXT",  # Local equality key only. Never in options, receipts or provider payloads.
    "context_tokens": "INTEGER",  # Last measured input, independent of cumulative analytics.
    "steered_to": "TEXT",  # Stable progress ID for messages answered in one live turn.
    "turn_provider": "TEXT",
    "options": "TEXT NOT NULL DEFAULT '{}'",
    "started_at": "INTEGER",
    "finished_at": "INTEGER",
    "image_count": "INTEGER",  # Earlier turns retain their original has_image flag.
}

# The oldest active turn has priority over the last submitted one, even if a
# later queued turn was cancelled. Each chat can have just one running turn.
SUMMARY = """SELECT c.id,c.title,c.provider,c.updated_at,c.unread_request_id,c.remote_enabled,c.archived,c.pinned,c.pin_rank,c.source_seen,c.source_active,c.source_project,c.source_machine,
                    (SELECT CASE WHEN options!='{}' THEN created_at END FROM turns WHERE chat_id=c.id ORDER BY seq DESC LIMIT 1) AS last_sent_at,
                    (SELECT finished_at FROM turns WHERE chat_id=c.id AND finished_at IS NOT NULL
                        AND options!='{}' ORDER BY finished_at DESC LIMIT 1) AS last_finished_at,
                    c.group_name AS "group",c.sidebar_parent,c.color,c.permission,
                    c.effort,c.model,c.speed,c.machine,c.workspace_id,c.pc_workspace,c.server_workspace,c.parent_id,c.parent_request_id,c.is_subsession,
                    COALESCE(a.status,(SELECT CASE WHEN status='waiting' AND error IS NULL
                            AND typeof(reply)='text' AND length(trim(reply))>0
                            AND json_extract(CASE WHEN json_valid(run_record) THEN run_record END,'$.reason')='operation_denied'
                            THEN 'done' ELSE status END FROM turns WHERE chat_id=c.id
                                       ORDER BY seq DESC LIMIT 1),'idle') AS status,
                    (SELECT CASE WHEN status='done' THEN
                        substr(rtrim(reply, char(9,10,13,32) || '*_`"”»’)]'),-1) IN ('?','？') ELSE 0 END
                        FROM turns WHERE chat_id=c.id ORDER BY seq DESC LIMIT 1) AS ends_in_question,
                    a.request_id AS active_request_id,
                    a.created_at AS active_created_at, a.started_at AS active_started_at,
                    CASE WHEN json_extract(a.options,'$.persistent') THEN 'persistent'
                        ELSE json_extract(a.options,'$.effort') END AS active_effort,
                    a.turn_provider AS active_provider,
                    json_extract(a.options,'$.model') AS active_model,
                    json_extract(a.options,'$.speed') AS active_speed,
                    json_extract(a.options,'$.machine') AS active_machine,
                    CASE json_extract(a.options,'$.machine')
                        WHEN 'mac' THEN json_extract(a.options,'$.workspace_id')
                        WHEN 'pc' THEN json_extract(a.options,'$.pc_workspace')
                        WHEN 'server' THEN json_extract(a.options,'$.server_workspace')
                    END AS active_workspace,
                    (SELECT count(*) FROM turns WHERE chat_id=c.id AND status='queued') AS queued_count
             FROM chats c LEFT JOIN turns a ON a.seq=(
                 SELECT seq FROM turns WHERE chat_id=c.id AND status IN ('queued','running') ORDER BY seq LIMIT 1
             )"""
# A message that never started is safe to run after a restart. A started one never repeats.
# Saved previews are for display only. Never replay images, phone or scheduled requests.
RESTORE_WINDOW = 12 * 60 * 60 * 1000
RESTORABLE = """(status='queued' AND started_at IS NULL AND steered_to IS NULL AND options!='{}' AND created_at>?
                AND coalesce(image_count,has_image)=0 AND substr(request_id,1,6)!='phone_'
                AND substr(request_id,1,9)!='schedule_' AND substr(request_id,1,7)!='resume_')"""
ACK = "SELECT chat_id, request_id, status, coalesce(image_count,has_image) AS image_count FROM turns WHERE request_id=?"


def draft_key(body):
    """Unsents have their own namespace. A draft slot is never a runnable chat ID."""
    cid, slot = body.get("chat_id"), body.get("draft_id")
    if slot is not None:
        if cid is not None:
            raise Problem(400, "A new draft cannot also be a conversation.")
        return "~new:" + identifier(slot)
    return identifier(cid) if cid is not None else ""


def _summary(row):
    return dict(row, remote_enabled=bool(row["remote_enabled"]), archived=bool(row["archived"]), pinned=bool(row["pinned"]))


def _group_name(value, *, allow_root=False, existing=()):
    if not isinstance(value, str) or not value.isprintable():
        raise Problem(400, "Choose a printable group name.")
    if allow_root and value == "":
        return ""
    name = unicodedata.normalize("NFC", " ".join(value.split()))
    if not 1 <= len(name) <= 80:
        raise Problem(400, "Choose a group name of 1 to 80 characters.")
    # Legacy labels may contain repeated spaces or decomposed accents. Keep their stored spelling.
    if value in existing:
        return value
    return next((g for g in existing if _group_key(g) == name.casefold()), name)


def _group_key(name):
    return unicodedata.normalize("NFC", " ".join(name.split())).casefold()


def _machine_label():
    try:
        return socket.gethostname().partition(".")[0].strip() or "Mac"
    except OSError:
        return "Mac"


@dataclass
class Job:
    rid: str
    cid: str
    provider: str
    text: str
    image: bytes | tuple[bytes, ...] | None
    options: dict
    cancel: threading.Event = field(default_factory=threading.Event)
    started: float | None = None
    separate: bool = False
    sending: str | None = None
    additions: list[str] = field(default_factory=list)
    live: bool = False
    record: dict = field(default_factory=dict)
    native_thread: dict = field(default_factory=dict)
    work_path: str = ""
    context_scope: str | None = None
    account_state: tuple | None = None
    checking_input: bool = False
    retry_input_at: float = 0.0


@dataclass(frozen=True)
class SourceRequest:
    """Values captured under Chat.lock. No SQLite access during the lookup."""
    token: str
    allowed: bool
    machine: str
    wid: str
    provider: str
    text: str
    private: bool
    path: str | None
    home: Path
    account: str | Path | None
    account_state: tuple | None
    native: bool


def _proposal(text):
    # Plan actions belong to the user's request. The provider chooses the format.
    return isinstance(text, str) and bool(text.strip())


class LiveInput:
    """Reserve the head of this conversation until the CLI confirms or declines it."""
    RETRY_SECONDS = 2

    def __init__(self, chat, job):
        self.chat, self.job = chat, job

    def _candidate(self):
        chat, job = self.chat, self.job
        if (chat.closed or chat.executing.get(job.cid) is not job or job.cancel.is_set()
                or job.sending or job.rid.startswith(("schedule_", "phone_"))):
            return
        follow = next((j for j in chat.pending.values() if j.cid == job.cid), None)
        if not follow or follow.separate or follow.rid.startswith(("phone_", "schedule_")):
            return
        if follow.image and job.native_thread:
            return  # Keep attachments in a separate, ephemeral request.
        if follow.options.get("without_memory") or job.context_scope == "private":
            return  # Do not put an explicit privacy request into a persistent thread.
        # A normal follow-up can steer an explicit run without inheriting its launch action.
        scope = {k: v for k, v in job.options.items() if k in RUN_FIELDS}
        if job.options.get("account_id"):
            scope["account_id"] = job.options["account_id"]
        if job.options.get("workflow") != "plan" and (job.provider, scope) == (follow.provider, follow.options):
            return follow

    def take(self):
        chat, job = self.chat, self.job
        with chat.lock:
            follow = self._candidate()
            if not follow or follow.checking_input or follow.retry_input_at > time.monotonic():
                return
            guard = chat._live_guard(job)
            try:
                request = chat._prepare_sources(follow)
            except Problem:
                follow.retry_input_at = time.monotonic() + self.RETRY_SECONDS
                return
            follow.checking_input = True
        try:
            result = chat._sources(request)
            with chat.lock:
                if self._candidate() is not follow:
                    return
                rev, _, _, audit = chat._for_job(follow, request, result)
                if audit.get("scope_unavailable"):
                    follow.retry_input_at = time.monotonic() + self.RETRY_SECONDS
                    return
                if (chat._live_guard(job) != guard or request.account_state != job.account_state
                        or follow.context_scope != job.context_scope
                        or rev != (job.record or {}).get("shared_revision", "")):
                    # A confirmed mismatch stays at the head for its own fresh run, even after restart.
                    with chat.db:
                        chat.db.execute("UPDATE turns SET separate_turn=1 WHERE request_id=? AND status='queued'",
                                        (follow.rid,))
                    follow.separate = True
                    return
                with chat.db:
                    changed = chat.db.execute("UPDATE turns SET status='sending' WHERE request_id=? AND status='queued'",
                                              (follow.rid,))
                    if not changed.rowcount:
                        return
                    chat._update(job.cid, {})
                job.sending = follow.rid
                return follow
        except Problem:
            with chat.lock:
                follow.retry_input_at = time.monotonic() + self.RETRY_SECONDS
        finally:
            with chat.lock:
                follow.checking_input = False

    def resolve(self, accepted):
        # A dropped acknowledgement is not proof of rejection. Never repeat such a prompt.
        chat, job = self.chat, self.job
        with chat.lock, chat.db:
            rid = job.sending
            if not rid or chat.closed:
                return
            if accepted is False:
                chat.db.execute("UPDATE turns SET status='queued' WHERE request_id=?", (rid,))
            else:
                chat.pending.pop(rid, None)
                if accepted is True and not job.cancel.is_set():
                    chat.db.execute("UPDATE turns SET status='steered',steered_to=?,options=?,started_at=? WHERE request_id=?",
                                    (job.rid, json.dumps(job.options), now(), rid))
                    if job.record:
                        chat.db.execute("UPDATE turns SET shared_revision=?,context_scope=? WHERE request_id=?",
                                        (job.record.get("shared_revision", ""), job.context_scope, rid))
                    job.additions.append(rid)
                    if job.record:
                        run_record.save(chat.db, job, "executing")
                else:
                    if job.record:
                        job.record["checks"]["pending_changes"] = True
                    chat.db.execute("UPDATE turns SET status='interrupted',error=? WHERE request_id=?",
                                    ("Delivery to the live run could not be confirmed. Check before resending.", rid))
            job.sending = None
            chat._update(job.cid, {})
            chat.lock.notify_all()


def _accepts_options(provider):
    # Check before dispatch. Retrying after a TypeError would risk a second paid request.
    try:
        inspect.signature(provider).bind(None, None, None, None, None, options={})
    except (TypeError, ValueError):
        return False
    return True


class Chat:
    def __init__(self, root, provider, usage_provider=dict):
        if os.name == "nt":
            storage.prepare(root)
        else:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if root.is_symlink() or root.stat().st_uid != os.getuid():
                raise PermissionError("Invalid local storage directory.")
            root.chmod(0o700)
        self.root = root
        self.guard = (root / "instance.lock").open("a+b")
        try:
            if os.name == "nt":
                storage.lock(self.guard)
            else:
                fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(root / "chat.sqlite3", check_same_thread=False)
            if os.name != "nt":
                (root / "chat.sqlite3").chmod(0o600)
            self.db.row_factory = sqlite3.Row
            self.db.executescript("""
                PRAGMA synchronous=FULL;
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS context_access (
                    destination TEXT PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)), revision TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, provider TEXT NOT NULL, updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turns (
                    seq INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, chat_id TEXT NOT NULL REFERENCES chats(id),
                    digest BLOB NOT NULL, text TEXT NOT NULL, has_image INTEGER NOT NULL, created_at INTEGER NOT NULL,
                    status TEXT NOT NULL, reply TEXT, error TEXT
                );
                CREATE INDEX IF NOT EXISTS by_chat ON turns(chat_id,seq);
                CREATE INDEX IF NOT EXISTS by_active ON turns(chat_id,seq) WHERE status IN ('queued','running');
                CREATE INDEX IF NOT EXISTS by_queue ON turns(chat_id) WHERE status='queued';
                CREATE TABLE IF NOT EXISTS prompt_images (
                    request_id TEXT NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
                    ordinal INTEGER NOT NULL, content BLOB NOT NULL,
                    PRIMARY KEY(request_id,ordinal)
                );
                CREATE TABLE IF NOT EXISTS agent_results (
                    id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
                    name TEXT NOT NULL, status TEXT NOT NULL, created_at INTEGER NOT NULL, finished_at INTEGER,
                    summary TEXT NOT NULL, summary_kind TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS agent_turn ON agent_results(request_id);
                CREATE TABLE IF NOT EXISTS agent_activity (
                    agent_id TEXT PRIMARY KEY REFERENCES agent_results(id) ON DELETE CASCADE,
                    snapshot TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claude_threads (
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                    request_id TEXT UNIQUE NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
                    workspace TEXT NOT NULL, session_id TEXT UNIQUE NOT NULL,
                    assistant_id TEXT NOT NULL, digest TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS codex_threads (
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
                    request_id TEXT UNIQUE NOT NULL REFERENCES turns(request_id) ON DELETE CASCADE,
                    workspace TEXT NOT NULL, thread_id TEXT UNIQUE NOT NULL, turn_id TEXT NOT NULL,
                    input_count INTEGER NOT NULL, output_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turn_usage (
                    request_id TEXT PRIMARY KEY REFERENCES turns(request_id) ON DELETE CASCADE,
                    model TEXT, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claude_limits (
                    period TEXT PRIMARY KEY, observed INTEGER NOT NULL, reset INTEGER NOT NULL, percent REAL
                );
                CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL);
                CREATE TABLE IF NOT EXISTS sidebar_groups (name TEXT PRIMARY KEY NOT NULL);
                CREATE TABLE IF NOT EXISTS deleted_requests (fingerprint BLOB PRIMARY KEY NOT NULL) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS drafts (
                    chat_id TEXT PRIMARY KEY, text TEXT NOT NULL, provider TEXT NOT NULL, request_id TEXT, updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS draft_labels (
                    chat_id TEXT PRIMARY KEY REFERENCES drafts(chat_id) ON DELETE CASCADE, label TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS draft_permissions (
                    chat_id TEXT PRIMARY KEY REFERENCES drafts(chat_id) ON DELETE CASCADE, permission TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS draft_settings (
                    chat_id TEXT PRIMARY KEY REFERENCES drafts(chat_id) ON DELETE CASCADE, settings TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS held_drafts (
                    chat_id TEXT PRIMARY KEY REFERENCES drafts(chat_id) ON DELETE CASCADE, text TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS draft_origins (
                    chat_id TEXT PRIMARY KEY, request_id TEXT NOT NULL
                );
            """)
            existing = {row["name"] for row in self.db.execute("PRAGMA table_info(chats)")}
            for key, definition in COLUMNS.items():
                if key not in existing:
                    self.db.execute(f"ALTER TABLE chats ADD COLUMN {key} {definition}")
            existing = {row["name"] for row in self.db.execute("PRAGMA table_info(turns)")}
            for key, definition in TURN_COLUMNS.items():
                if key not in existing:
                    self.db.execute(f"ALTER TABLE turns ADD COLUMN {key} {definition}")
            self.db.execute("""CREATE INDEX IF NOT EXISTS by_completion ON turns(chat_id,finished_at)
                               WHERE finished_at IS NOT NULL AND options!='{}'""")
            import outputs
            outputs.initialize(self.db)
            accounts.initialize(self.db)
            self._interrupt()
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.guard.close()
            raise
        self.lock = threading.Condition()
        self.provider = provider
        self.accounts = accounts.Accounts(self, usage_provider)
        self.models = providers.codex_models()
        self.claude_models = providers.claude_models()
        self.pc_info = None
        self.pc_lock = threading.Lock()
        self.pc_checked = -100.0
        self.server_info = None
        self.server_lock = threading.Lock()
        self.server_checked = -100.0
        self.has_options = _accepts_options(provider)
        self.pending = {}
        self.executing = {}
        self.views = {}
        # A desktop change invalidates a phone grant even if the old settings are restored.
        self.scope_versions = {}
        self.closed = False
        # One short request to the chat's own subscription names it. The name does
        # not depend on what the working model was told.
        self.namer = self._model_name if provider is native_provider else None
        self.name_api_chats = False  # API models are billed per request. Keep local titles there.
        self.naming = {}
        self.naming_requests = {}
        self.naming_tries = {}
        self.naming_slots = threading.BoundedSemaphore(2)
        self._restore()
        self.threads = [threading.Thread(target=self._work, daemon=True)
                        for _ in range(WORKERS_PER_HOST * (1 + len(REMOTE_FOLDERS)))]
        for thread in self.threads:
            thread.start()

    def _destinations(self, wid):
        """Choices come from registered connections. Browser input never supplies paths or URLs."""
        choices = {}
        for row in self.accounts.rows():
            if row["provider"] == "custom" and row["enabled"]:
                key = ecosystem.digest("api", wid, row["id"], row["model_id"], row["protocol"], row["url"])
                choices[("custom", row["id"])] = (key, row["name"] + " · " + row["url"])
        for model in self.accounts.ollama.models():
            if model["ollama"] == "pc":
                choices[("custom", model["id"])] = (ecosystem.digest("ollama", wid, model["id"]), model["name"])
        if wid == "default" and os.name != "nt":
            for machine in REMOTE_FOLDERS:
                remote = getattr(server_host, "REMOTES", None)
                if remote is not None and not remote.get(machine):
                    continue
                address = remote[machine] if remote is not None else getattr(
                    ollama_local.pc if machine == "pc" else server_host, "_SSH", machine)
                choices[(machine, "")] = (ecosystem.digest("ssh", machine, address),
                                           "Windows PC" if machine == "pc" else "Linux server")
        return choices

    def context_access(self, body):
        with self.lock:
            if not isinstance(body, dict) or set(body) not in ({"workspace_id"}, {"workspace_id", "key", "allow", "revision"}):
                raise Problem(400, "Choose a connection and folder.")
            wid = identifier(body["workspace_id"])
            folder = self.workspace(wid)
            if "key" in body:
                raise Problem(409, "Context sharing is disabled. Your agent manages its own memory.")
            return {"folder": folder["name"], "entries": []}

    def _access(self, key):
        row = self.db.execute("SELECT allowed,revision FROM context_access WHERE destination=?", (key,)).fetchone()
        return (row[0] == 1, row[1]) if row else (False, "")

    def _destination(self, provider, options):
        machine = options["machine"]
        if self.provider is not native_provider:
            return "", False
        if machine == "mac" and provider != "custom":
            return "", True
        wid = options["workspace_id"] if machine == "mac" else "default"
        account = options.get("account_id") or options.get("model")
        if machine == "mac" and (account or "").startswith("ollama-"):
            if any(m["id"] == account and m["ollama"] == "mac" for m in self.accounts.ollama.models()):
                return "local:" + ecosystem.digest(account), True
        dest = ("custom", account) if machine == "mac" else (machine, "")
        entry = self._destinations(wid).get(dest)
        if not entry:
            return "unavailable", False
        # Only the selected connection matters. Legacy grants never authorize uploads.
        return "endpoint:" + entry[0], False

    def _live_guard(self, job):
        return (self.scope_versions.get(job.cid, 0), self.accounts.selection(job.provider, job.options.get("model")),
                job.context_scope, (job.record or {}).get("shared_revision", ""))

    def _source_request(self, provider, options, text):
        token, allowed = self._destination(provider, options)
        machine, wid = options["machine"], options["workspace_id"]
        private = bool(options.get("without_memory")) or os.environ.get("PAMET_VKLADANI") == "0"
        if source := options.get("plan_from"):
            earlier = self.db.execute("SELECT text,context_scope,run_record FROM turns WHERE request_id=?",
                                      (source,)).fetchone()
            if not earlier:
                raise Problem(409, "Review the original plan before sending.")
            receipt = run_history.settings(earlier[2]) or {}
            policy = receipt.get("ecosystem") or {}
            if policy.get("scope_unavailable") or policy.get("ambiguous"):
                raise Problem(409, "The original plan has no verified client. Create a new plan before sending.")
            private = private or earlier[1] == "private" or bool(receipt.get("without_memory"))
        path = self.workspace(wid)["path"] if machine == "mac" else None
        account = account_state = None
        if provider in accounts.NATIVE:
            account = os.environ.get(accounts.NATIVE[provider])
            if options.get("account_id"):
                account = self.root / "Profiles" / identifier(options["account_id"])
        if machine == "mac" and self.provider is native_provider:
            aid = options.get("account_id") or provider
            row = self.db.execute("SELECT id,provider,enabled,ready,changed FROM provider_accounts WHERE id=?",
                                  (aid,)).fetchone()
            account_state = tuple(row) if row else None
        return SourceRequest(token, allowed, machine, wid, provider, text, private, path,
                             Path.home(), account, account_state, self.provider is native_provider)

    @staticmethod
    def _sources(request):
        # A folder and its selected endpoint define the boundary. Never derive
        # it from the prompt, local files, a client classifier or another agent.
        revision = ecosystem.digest(request.machine, request.wid, request.path, request.token,
                                    request.provider, str(request.account), request.account_state)
        audit = {"private": request.private, "ui_only": True}
        scope = "private" if request.private else "native/" + revision
        return request.token, revision, "", "", audit, scope

    def _prepare_sources(self, job):
        request = self._source_request(job.provider, job.options, job.text)
        queued = self.db.execute("SELECT shared_revision FROM turns WHERE request_id=? AND chat_id=?",
                                 (job.rid, job.cid)).fetchone()
        if not queued or queued[0] != request.token:
            raise Problem(409, "Connection or access changed while queued. Review Settings and send again.")
        return request

    def _for_job(self, job, request=None, result=None):
        if request is None:
            request = self._prepare_sources(job)
            result = self._sources(request)
        if self._prepare_sources(job) != request:
            raise Problem(409, "Account, workspace or access changed during lookup. Review Settings and send again.")
        _, revision, rules, references, audit, client = result
        if job.options.get("plan_from") and (audit.get("ambiguous") or audit.get("scope_unavailable")):
            raise Problem(409, "Could not verify the plan's client. No messages were sent. Review the original plan.")
        job.context_scope = client
        job.account_state = request.account_state
        return revision, rules, references, audit

    def _interrupt(self, finished_at=None):
        # A controlled shutdown has a known cutoff. Recovery after a crash does not.
        with self.db:
            self.db.execute("""UPDATE chats SET updated_at=max(updated_at+1,?) WHERE id IN
                               (SELECT chat_id FROM turns WHERE status IN ('queued','running','sending','steered'))""", (now(),))
            self.db.execute("""UPDATE turns SET run_record=json_set(run_record, '$.phase','interrupted',
                               '$.reason','interrupted') WHERE status IN ('running','steered','sending')
                               AND json_valid(run_record)""")
            self.db.execute("""UPDATE turns SET status='interrupted', error=?,
                               finished_at=CASE WHEN started_at IS NOT NULL THEN ? END
                               WHERE status IN ('queued','running','sending','steered') AND NOT """ + RESTORABLE,
                            (INTERRUPTED, finished_at, now() - RESTORE_WINDOW))

    def _restore(self):
        for row in self.db.execute("""SELECT t.*,coalesce(t.turn_provider,c.provider) AS run_provider
                                      FROM turns t JOIN chats c ON c.id=t.chat_id WHERE t.status='queued' ORDER BY t.seq"""):
            settings = run_history.settings(row["options"])
            if (not settings or not run_history.scope(settings) or row["run_provider"] not in CHAT_PROVIDERS
                    or not isinstance(row["text"], str) or not 0 < len(row["text"].strip()) <= 32000
                    or not isinstance(row["request_id"], str) or not isinstance(settings.get("workspace_id"), str)
                    or any(type(settings[k]) is not bool for k in ("persistent", "without_memory") if k in settings)
                    or ("plan_from" in settings and (settings.get("workflow") != "run"
                        or not isinstance(settings["plan_from"], str) or not settings["plan_from"]))
                    or settings.get("permission") not in PERMISSIONS or settings.get("effort") not in EFFORT
                    or not isinstance(settings.get("model"), str) or not isinstance(settings.get("speed"), str)
                    or settings.get("workflow") not in (None, "run", "plan")
                    or settings.get("workflow") == "plan" and settings["permission"] != "read-only"
                    or ("account_id" in settings and not isinstance(settings["account_id"], str))
                    or set(settings) - {*RUN_FIELDS, "workflow", "plan_from", "persistent", "without_memory", "account_id"}):
                # Never turn a damaged queue row into a default (possibly more privileged) job.
                with self.db:
                    self.db.execute("UPDATE turns SET status='interrupted',error=? WHERE seq=?",
                                    ("Saved settings are invalid. Review the request before continuing.", row["seq"]))
                continue
            self.pending[row["request_id"]] = Job(row["request_id"], row["chat_id"], row["run_provider"], row["text"],
                                                  None, settings, separate=bool(row["separate_turn"]))

    def busy(self):
        with self.lock:
            return bool(self.pending) or any(not j.cancel.is_set() for j in self.executing.values())

    def interrupt(self, *, updating=False):
        with self.lock:
            self.closed = True
            self.pending.clear()
            for job in self.executing.values():
                job.cancel.set()
            for _, cancel in self.naming.values():
                cancel.set()
            self.lock.notify_all()
            self._interrupt(now())

    def close(self):
        if not self.closed:
            self.interrupt()
        for thread in self.threads:
            thread.join()
        with self.lock:
            naming = [thread for thread, _ in self.naming.values()]
        for thread in naming:
            thread.join(10)
        self.accounts.ollama.close()
        self.db.close()
        self.guard.close()

    def register_workspace(self, path):
        """Called only by the native folder picker, never with an HTTP path."""
        path = Path(path)
        if not path.is_absolute():
            raise Problem(400, "Choose an absolute folder path.")
        if os.name == "nt":
            import win_provider
            if not win_provider.check_folder(path):
                raise Problem(400, "Choose a local folder without links.")
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise Problem(400, "The selected folder is unavailable.") from None
        if not path.is_dir() or path == Path(path.anchor):
            raise Problem(400, "Choose a project folder.")
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO workspaces(id,path) VALUES (?,?)", (uuid.uuid4().hex, str(path)))
            wid = self.db.execute("SELECT id FROM workspaces WHERE path=?", (str(path),)).fetchone()[0]
            return self._workspace(wid, path)

    @staticmethod
    def _workspace(wid, path):
        return {"id": wid, "path": str(path), "name": Path(path).name}

    def view(self, path):
        """Called only after a native click on a reply link, never with an HTTP path.

        Opens one folder read-only. It is kept in memory and cannot be used to run a message.
        """
        from workspace import _allowed
        path = Path(path).resolve(strict=True)
        try:
            parts = path.relative_to(Path.home().resolve()).parts
        except ValueError:
            raise Problem(404, "Only files in your home folder can be shown.") from None
        if not parts or not all(map(_allowed, parts)):
            raise Problem(404, "Hidden and sensitive items are not available.")
        folder = path if path.is_dir() else path.parent
        key = "view_" + hashlib.sha256(os.fsencode(folder)).hexdigest()[:24]
        with self.lock:
            self.views.pop(key, None)
            self.views[key] = folder
            while len(self.views) > 64:
                self.views.pop(next(iter(self.views)))
        return {"workspace_id": key, "name": folder.name, "root": str(folder), "path": "" if path.is_dir() else path.name}

    def workspace(self, workspace_id=None, *, views=False):
        if workspace_id in (None, "default"):
            return self._workspace("default", providers.WORKSPACE)
        with self.lock:
            if views and workspace_id in self.views:
                path = self.views[workspace_id]
            else:
                row = self.db.execute("SELECT path FROM workspaces WHERE id=?", (identifier(workspace_id),)).fetchone()
                if not row:
                    raise Problem(404, "Choose a folder in the native picker first.")
                path = Path(row["path"])
            try:
                if not path.is_dir() or path.resolve(strict=True) != path:
                    raise Problem(409, "The selected folder has changed. Choose it again.")
            except (OSError, RuntimeError):
                raise Problem(409, "The selected folder is unavailable.") from None
            return self._workspace(workspace_id, path)

    def workspaces(self):
        with self.lock:
            return {"workspaces": [self.workspace()] + [
                self._workspace(*row) for row in self.db.execute("SELECT id,path FROM workspaces ORDER BY rowid DESC")
            ]}

    def pc_status(self):
        # A slow machine must not hold up the SQLite lock or block a chat on this Mac.
        import pc
        with self.pc_lock:
            if (time.monotonic() - self.pc_checked > 8 or not (self.pc_info or {}).get("online")
                    or self.pc_info.get("claude_signed_in") is False):
                self.pc_info = pc.status() if self.provider is native_provider else {
                    "online": False, "providers": [], "folders": [], "models": []}
                self.pc_checked = time.monotonic()
            return self.pc_info

    def server_status(self):
        with self.server_lock:
            if time.monotonic() - self.server_checked > 8 or not (self.server_info or {}).get("online"):
                self.server_info = server_host.status() if self.provider is native_provider else {
                    "online": False, "providers": [], "folders": [], "models": []}
                self.server_checked = time.monotonic()
            return self.server_info

    def drafts(self):
        with self.lock:
            rows = self.db.execute("""SELECT d.*,COALESCE(h.text,'') AS held,l.label,p.permission,s.settings FROM drafts d
                LEFT JOIN draft_settings s ON s.chat_id=d.chat_id
                LEFT JOIN draft_permissions p ON p.chat_id=d.chat_id
                LEFT JOIN draft_labels l ON l.chat_id=d.chat_id
                LEFT JOIN held_drafts h ON h.chat_id=d.chat_id WHERE NOT EXISTS (
                SELECT 1 FROM turns t WHERE t.request_id=d.request_id) ORDER BY d.updated_at DESC""")
            results = []
            for row in rows:
                item = dict(row, chat_id=row["chat_id"] or None)
                if item["chat_id"] and item["chat_id"].startswith("~new:"):
                    item.update(draft_id=item["chat_id"][5:], chat_id=None)
                if not item["label"]:
                    item.pop("label")
                if not item["permission"]:
                    item.pop("permission")
                settings = item.pop("settings")
                if settings:
                    item.update(json.loads(settings))
                results.append(item)
            return {"drafts": results}

    def receipt(self, rid):
        with self.lock:
            ack = self.db.execute(ACK, (identifier(rid),)).fetchone()
            return {"accepted": bool(ack), **(dict(ack) if ack else {})}

    def _reject_deleted_request(self, rid):
        # A retry of the first send has no chat ID. Never let it start a fresh run.
        if rid and self.db.execute("SELECT 1 FROM deleted_requests WHERE fingerprint=?",
                                   (hashlib.sha256(rid.encode()).digest(),)).fetchone():
            raise Problem(409, "This message belonged to a deleted conversation.")

    def _promote_followup(self, slot, rid, text, provider):
        """Called under the chat lock, in the same transaction as the send or cleanup."""
        if not text:
            # Only the slot that actually submitted the image can claim later snapshots.
            self.db.execute("DELETE FROM draft_origins WHERE request_id=? AND chat_id<>?", (rid, slot))
        row = self.db.execute("""SELECT d.request_id,d.text,d.provider,h.text AS held
            FROM drafts d LEFT JOIN held_drafts h ON h.chat_id=d.chat_id WHERE d.chat_id=?""", (slot,)).fetchone()
        if row and (row["request_id"] not in (None, rid) or row["text"] != text or row["provider"] != provider):
            return
        # A first snapshot can arrive after submit, even when no draft exists yet.
        self.db.execute("INSERT OR REPLACE INTO draft_origins VALUES (?,?)", (slot, rid))
        if row and row["held"]:
            self.db.execute("UPDATE drafts SET text=?,request_id=NULL,updated_at=? WHERE chat_id=?",
                            (row["held"], now(), slot))
            self.db.execute("DELETE FROM held_drafts WHERE chat_id=?", (slot,))
        elif row:
            self.db.execute("DELETE FROM drafts WHERE chat_id=?", (slot,))

    def save_draft(self, body):
        if body.keys() - {"chat_id", "draft_id", "text", "provider", "request_id", "held", *DRAFT_FIELDS}:
            raise Problem(400, "Unknown draft field.")
        cid = draft_key(body)
        rid = identifier(body["request_id"]) if body.get("request_id") is not None else None
        text, model = body.get("text"), body.get("provider")
        held = body.get("held", "")
        if cid and not cid.startswith("~new:") and body.keys() & DRAFT_FIELDS:
            raise Problem(400, "Save settings on the conversation.")
        if (not isinstance(text, str) or len(text) > 32000 or model not in CHAT_PROVIDERS
                or not isinstance(held, str) or len(held) > 256000):
            raise Problem(400, "Invalid draft.")
        with self.lock, self.db:
            if cid and not cid.startswith("~new:"):
                self._chat(cid)
            self._reject_deleted_request(rid)
            if rid and self.db.execute(ACK, (rid,)).fetchone():
                # The editor still posts the sent text with its unsent continuation in held.
                origin = held and self.db.execute("""SELECT d.text,d.provider,d.request_id
                    FROM draft_origins o JOIN turns t ON t.request_id=o.request_id
                    JOIN chats c ON c.id=t.chat_id LEFT JOIN drafts d ON d.chat_id=o.chat_id
                    WHERE o.chat_id=? AND o.request_id=? AND t.text=? AND coalesce(t.turn_provider,c.provider)=?""",
                    (cid, rid, text, model)).fetchone()
                if not origin:
                    return {"ok": True}
                if origin["text"] is not None:
                    before = origin["text"]
                    if (origin["request_id"] is None and origin["provider"] == model and before
                            and len(held) > len(before) and held.startswith(before)):
                        self.db.execute("UPDATE drafts SET text=?,updated_at=? WHERE chat_id=?", (held, now(), cid))
                    return {"ok": True}
                text, held, rid = held, "", None
            else:
                # Any independent edit or explicit clear closes the old snapshot stream.
                self.db.execute("DELETE FROM draft_origins WHERE chat_id=?", (cid,))
                if not text and held:
                    if rid:  # Image-only send: the follow-up is already the visible text.
                        self.db.execute("INSERT INTO draft_origins VALUES (?,?)", (cid, rid))
                    text, held, rid = held, "", None
            settings = self._metadata(body, draft=True)
            permission = settings.pop("permission", None)
            if text or (settings and not rid):
                self.db.execute("""INSERT OR REPLACE INTO drafts(chat_id,text,provider,request_id,updated_at)
                                 VALUES (?,?,?,?,?)""", (cid, text, model, rid, now()))
                if permission:
                    self.db.execute("INSERT INTO draft_permissions VALUES(?,?)", (cid, permission))
                if settings:
                    self.db.execute("INSERT INTO draft_settings VALUES(?,?)", (cid, json.dumps(settings)))
                if held:
                    self.db.execute("INSERT INTO held_drafts VALUES(?,?)", (cid, held))
            else:
                self.db.execute("DELETE FROM drafts WHERE chat_id=?", (cid,))
        return {"ok": True}

    def list_changed(self, stamp, *, phone=False):
        # A read acknowledgement changes the badge without reordering the list.
        # The paired phone and older clients use only the two public counters.
        with self.lock:
            count, total, unread = self.db.execute(
                "SELECT count(*),coalesce(sum(updated_at),0),count(unread_request_id) FROM chats"
                + (" WHERE remote_enabled=1" if phone else "")).fetchone()
            suffix = f"-{unread}" if stamp.count("-") == 2 else ""
            return {"changed": stamp != f"{count}-{total}{suffix}"}

    def mark_read(self, body):
        # A late acknowledgement must never clear a newer reply or reorder the sidebar.
        cid, rid = identifier(body.get("chat_id")), identifier(body.get("request_id"))
        with self.lock, self.db:
            self.db.execute("UPDATE chats SET unread_request_id=NULL WHERE id=? AND unread_request_id=?", (cid, rid))
        return {"ok": True}

    def list_chats(self, *, phone=False):
        with self.lock:
            where = " WHERE c.remote_enabled=1" if phone else ""
            rows = self.db.execute(SUMMARY + where + " ORDER BY c.updated_at DESC, c.rowid DESC")
            result = {"chats": [_summary(row) for row in rows]}
            if phone:
                visible_ids = {chat["id"] for chat in result["chats"]}
                for chat in result["chats"]:
                    if chat["parent_id"] and chat["parent_id"] not in visible_ids:
                        chat.pop("parent_id")
                        chat.pop("parent_request_id")
                    if chat["sidebar_parent"] is None:
                        chat.pop("sidebar_parent")
                    elif chat["sidebar_parent"] not in visible_ids:
                        # A hidden manual parent must not fall back to the original branch.
                        chat["sidebar_parent"] = ""
            else:
                result["sidebar_groups"] = self._sidebar_groups()
            return result

    def _sidebar_groups(self):
        # Older installations only stored the group on the chat itself.
        names = self.db.execute("""SELECT name FROM sidebar_groups
                                  UNION SELECT group_name FROM chats WHERE group_name!=''""")
        return sorted((row[0] for row in names), key=str.casefold)

    def _sidebar_placement(self, chat, group, parent=""):
        """Return the root changes and move its visual descendants in the caller's transaction."""
        cid = chat["id"]
        if chat["archived"]:
            raise Problem(409, "Archived conversations cannot be moved.")
        if parent:
            target = self._chat(parent)
            if target["archived"]:
                raise Problem(409, "Choose an active conversation.")
            # Include real branches even when a pin or previous move currently hides that edge.
            if self.db.execute("""WITH RECURSIVE ancestors(id) AS (
                    SELECT ? UNION SELECT c.parent_id FROM chats c JOIN ancestors a ON c.id=a.id
                    UNION SELECT c.sidebar_parent FROM chats c JOIN ancestors a ON c.id=a.id)
                    SELECT 1 FROM ancestors WHERE id=?""", (parent, cid)).fetchone():
                raise Problem(409, "Choose a conversation outside this branch.")
            group = target["group"]
        if group != chat["group"]:
            # Keep even an empty original group. This write also opens the SQLite transaction.
            self.db.executemany("INSERT OR IGNORE INTO sidebar_groups VALUES (?)",
                                [(name,) for name in (group, chat["group"]) if name])
            self.db.execute("""WITH RECURSIVE subtree(id) AS (
                    SELECT ? UNION SELECT c.id FROM chats c JOIN subtree t
                    ON coalesce(c.sidebar_parent,c.parent_id)=t.id
                    WHERE c.archived=0 AND c.group_name=?)
                    UPDATE chats SET group_name=?,updated_at=updated_at+1
                    WHERE id IN (SELECT id FROM subtree) AND id!=?""",
                            (cid, chat["group"], group, cid))
        return dict(group=group, sidebar_parent=parent, pinned=False, pin_rank=None)

    def _delete_chat(self, cid):
        with self.lock:
            if self.closed:
                raise Problem(503, "The local server is shutting down.")
            chat = self._chat(cid)
            if (chat["active_request_id"] or cid in self.executing or any(j.cid == cid for j in self.pending.values())
                    or self.db.execute("SELECT 1 FROM turns WHERE chat_id=? AND status='sending'", (cid,)).fetchone()):
                raise Problem(409, "Wait for running and queued messages to finish or stop them first.")
            with self.db:
                ids = [row[0] for row in self.db.execute("SELECT request_id FROM turns WHERE chat_id=?", (cid,))]
                self.db.executemany("INSERT OR IGNORE INTO deleted_requests VALUES (?)",
                                    ((hashlib.sha256(rid.encode()).digest(),) for rid in ids))
                if chat["group"]:
                    self.db.execute("INSERT OR IGNORE INTO sidebar_groups VALUES (?)", (chat["group"],))
                # Copied branch history stays in the child. Keep its prefix out of usage counts
                # even after the fork marker disappears. Leave unrelated manual placements alone.
                self.db.execute("""UPDATE chats AS child SET detached_prefix=(
                    SELECT count(*) FROM turns h JOIN turns fork ON fork.request_id=child.parent_request_id
                    WHERE h.chat_id=? AND fork.chat_id=h.chat_id AND h.seq<=fork.seq AND h.status IN ('done','imported')),
                    parent_id=NULL,parent_request_id=NULL,is_subsession=0,updated_at=updated_at+1
                    WHERE parent_id=?""", (cid, cid))
                self.db.execute("UPDATE chats SET sidebar_parent='',updated_at=updated_at+1 WHERE sidebar_parent=?", (cid,))
                tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "schedule_runs" in tables:
                    # Preserve the claim and outcome without a link back to the deleted turn.
                    self.db.execute("""UPDATE schedule_runs SET outcome=(SELECT status FROM turns
                        WHERE request_id=schedule_runs.request_id)
                        WHERE request_id IN (SELECT request_id FROM turns WHERE chat_id=?)""", (cid,))
                if "transferred" in tables:
                    self.db.execute("DELETE FROM transferred WHERE chat_id=?", (cid,))
                self.db.execute("""DELETE FROM draft_origins WHERE chat_id=? OR request_id IN
                    (SELECT request_id FROM turns WHERE chat_id=?)""", (cid, cid))
                self.db.execute("""DELETE FROM drafts WHERE chat_id=? OR
                    ((chat_id='' OR substr(chat_id,1,5)='~new:') AND request_id IN
                    (SELECT request_id FROM turns WHERE chat_id=?))""", (cid, cid))
                import outputs
                outputs.forget_chat(self.db, cid)
                self.db.execute("DELETE FROM turns WHERE chat_id=?", (cid,))
                self.db.execute("DELETE FROM chats WHERE id=?", (cid,))
            self.scope_versions[cid] = self.scope_versions.get(cid, 0) + 1
            events.forget_chat(cid, ids)
            return {"ok": True}

    def sidebar(self, body):
        if isinstance(body, dict) and body.get("action") == "delete" and set(body) == {"action", "chat_id"}:
            return self._delete_chat(body["chat_id"])
        with self.lock, self.db:
            if self.closed:
                raise Problem(503, "The local server is shutting down.")
            if not isinstance(body, dict):
                raise Problem(400, "Invalid sidebar request.")
            action, keys = body.get("action"), set(body)
            groups = self._sidebar_groups()
            if action == "move" and keys in ({"action", "chat_id", "parent_id"}, {"action", "chat_id", "group"}):
                chat = self._chat(body["chat_id"])
                if "parent_id" in body:
                    placement = self._sidebar_placement(chat, "", identifier(body["parent_id"]))
                else:
                    group = _group_name(body["group"], allow_root=True, existing=groups)
                    if group and group not in groups:
                        raise Problem(404, "Group not found.")
                    placement = self._sidebar_placement(chat, group)
                self._update(chat["id"], placement)
            elif (action in ("create", "ungroup") and keys == {"action", "name"}
                  or action == "rename" and keys == {"action", "name", "new_name"}):
                name = _group_name(body["name"], existing=groups)
                if action != "create" and name not in groups:
                    raise Problem(404, "Group not found.")
                new = name if action == "create" else ""
                if action == "rename":
                    new = _group_name(body["new_name"])
                if new and any(_group_key(g) == _group_key(new) and (action == "create" or g != name) for g in groups):
                    raise Problem(409, "A group with this name already exists.")
                if action != "create":
                    self.db.execute("DELETE FROM sidebar_groups WHERE name=?", (name,))
                    if action == "ungroup":
                        # Two inherited roots in different groups must not suddenly nest on merge.
                        self.db.execute("""UPDATE chats AS c SET sidebar_parent='',updated_at=updated_at+1
                            WHERE c.sidebar_parent IS NULL AND c.group_name IN (?,'') AND EXISTS (
                                SELECT 1 FROM chats p WHERE p.id=c.parent_id AND p.group_name IN (?,'')
                                AND p.group_name!=c.group_name)""", (name, name))
                    self.db.execute("UPDATE chats SET group_name=?,updated_at=updated_at+1 WHERE group_name=?",
                                    (new, name))
                if new:
                    self.db.execute("INSERT INTO sidebar_groups VALUES (?)", (new,))
            else:
                raise Problem(400, "Invalid sidebar request.")
            return {"ok": True}

    def _chat(self, cid):
        chat = self.db.execute(SUMMARY + " WHERE c.id=?", (identifier(cid),)).fetchone()
        if not chat:
            raise Problem(404, "Conversation not found.")
        return _summary(chat)

    def prompt_image(self, rid, ordinal):
        with self.lock:
            row = self.db.execute("SELECT content FROM prompt_images WHERE request_id=? AND ordinal=?",
                                  (identifier(rid), ordinal)).fetchone()
        if not row or not isinstance(row[0], bytes):
            raise Problem(404, "Image not found.")
        return {"content": base64.b64encode(row[0]).decode("ascii")}

    def detail(self, cid, limit=None, before=None):
        with self.lock:
            chat = self._chat(cid)
            params = [cid]
            clause = " FROM turns WHERE chat_id=?"
            if before is not None:
                marker = self.db.execute("SELECT seq FROM turns WHERE chat_id=? AND request_id=?",
                                         (cid, identifier(before))).fetchone()
                if not marker:
                    raise Problem(404, "This message is not in this conversation.")
                clause += " AND seq<?"
                params.append(marker[0])
            sql = ("SELECT request_id,steered_to,text,reply,status,error,created_at,started_at,finished_at,has_image,run_record,"
                   "CASE WHEN has_image THEN EXISTS(SELECT 1 FROM prompt_images i WHERE i.request_id=turns.request_id) END AS has_previews,"
                   "coalesce(image_count,has_image) AS image_count,turn_provider AS provider,"
                   "json_extract(CASE WHEN json_valid(options) THEN options END,'$.model') AS model,json_extract(CASE WHEN json_valid(options) THEN options END,'$.effort') AS effort,"
                   "json_extract(CASE WHEN json_valid(options) THEN options END,'$.workflow') AS workflow,json_extract(CASE WHEN json_valid(options) THEN options END,'$.persistent') AS persistent,"
                   "coalesce(plan_snapshot,(SELECT p.plan_snapshot FROM turns p WHERE p.request_id=turns.steered_to "
                   "AND p.chat_id=turns.chat_id)) AS checkpoint,"
                   "json_extract(CASE WHEN json_valid(options) THEN options END,'$.speed') AS speed,CASE WHEN error IS NOT NULL THEN options END AS run" + clause)
            if limit is not None:
                if type(limit) is not int or not 1 <= limit <= 200:
                    raise Problem(400, "Invalid page size.")
                total = self.db.execute("SELECT count(*)" + clause, params).fetchone()[0]
                chat["earlier_count"] = max(0, total - limit)
                sql += " ORDER BY seq DESC LIMIT ?"
                params.append(limit)
            else:
                sql += " ORDER BY seq"
            turns = [dict(row, has_image=bool(row["has_image"])) for row in self.db.execute(sql, params)]
            for turn in turns:
                if turn.pop("has_previews"):
                    turn["has_previews"] = True
                turn["provider"] = turn["provider"] or chat["provider"]
                # Keep damaged values for inspection on disk, never serialize a BLOB to the client.
                if not isinstance(turn["text"], str):
                    turn["text"] = "[Unreadable message]"
                if turn["reply"] is not None and not isinstance(turn["reply"], str):
                    turn["reply"] = None
                receipt = turn.pop("run_record")
                data = run_history.settings(receipt)
                if data and data.get("v") == 1 and isinstance(data.get("checks"), dict):
                    data.pop("remote_native", None)
                    turn["run_info"] = data
                checkpoint = turn.pop("checkpoint")
                if checkpoint and (turn["reply"] or turn["status"] in ("running", "interrupted", "stopped", "error")):
                    turn.update(run_history.checkpoint(checkpoint))
                job = self.executing.get(cid)
                if job and job.live and turn["request_id"] == job.rid and turn["status"] == "running":
                    turn["can_edit_plan"] = True
                if (turn is (turns[0] if limit is not None else turns[-1]) and not before
                        and turn["workflow"] == "plan" and turn["status"] == "done" and _proposal(turn["reply"])):
                    turn["can_run_plan"] = True
                if not turn["workflow"]:
                    turn.pop("workflow")
                if not turn["persistent"]:
                    turn.pop("persistent")
                # Only expose the failed turn's own target and folder, never
                # another host's remembered settings. Mobile has its own allowlist.
                snapshot = turn.pop("run")
                if snapshot:
                    saved = run_history.settings(snapshot) or {}
                    target = saved.get("machine")
                    if target in ("mac", *REMOTE_FOLDERS):
                        field = REMOTE_FOLDERS.get(target, "workspace_id")
                        turn["run"] = {k: saved[k] for k in ("machine", field, "permission", "model", "effort", "speed")
                                       if k in saved}
            if limit is not None:
                turns.reverse()
            labels, timings, details, facts = events.activity_snapshot(cid, include_details=True, include_facts=True)
            for turn in turns:
                rid = turn.pop("steered_to") or turn["request_id"]
                if turn["status"] in ("sending", "steered") or (turn["status"] in ("done", "waiting", "incomplete") and not turn["reply"]):
                    continue
                if rid in labels:
                    turn["tools"] = labels[rid]
                    if len(facts.get(rid, ())) == len(labels[rid]):
                        turn["tool_facts"] = facts[rid]
                    if any(details.get(rid, ())):
                        turn["tool_details"] = details[rid]
                    if any(timings.get(rid, ())):
                        turn["tool_timings"] = timings[rid]
                if turn["status"] in ("done", "waiting", "incomplete"):
                    live = events.public_trace(rid)
                    if turn.get("plan") and (turn.get("run_info") or {}).get("checks", {}).get("progress_reconciled"):
                        live.pop("plan", None)  # Use the checkpoint committed with the final answer.
                    turn.update(live)
            return dict(chat, messages=turns)

    def _metadata(self, body, *, draft=False):
        values = {k: body[k] for k in SETTINGS if k in body}
        for k, v in values.items():
            if k == "remote_enabled" and type(v) is bool:
                continue
            if k == "remote_enabled" or not isinstance(v, str) or "\0" in v:
                raise Problem(400, "Invalid conversation settings.")
        if "title" in values:
            values["title"] = values["title"].strip()
            if not 0 < len(values["title"]) <= 140:
                raise Problem(400, "Choose a title of 1 to 140 characters.")
        if "group" in values:
            values["group"] = _group_name(values["group"], allow_root=True, existing=self._sidebar_groups())
        if values.get("color") and not re.fullmatch(r"#[a-fA-F0-9]{6}", values["color"]):
            raise Problem(400, "Choose a valid color.")
        if "permission" in values and values["permission"] not in PERMISSIONS:
            raise Problem(400, "Invalid permission mode.")
        if "effort" in values and values["effort"] not in EFFORT:
            raise Problem(400, "Invalid effort level.")
        if values.get("speed", "standard") not in ("standard", *providers.SPEED_TIERS):
            raise Problem(400, "Invalid speed.")
        if values.get("machine", "mac") not in ("mac", *REMOTE_FOLDERS):
            raise Problem(400, "Choose MacBook, PC or Server.")
        if values.get("model") and not providers.valid_model_id(values["model"]):
            raise Problem(400, "Invalid model.")
        if values.get("pc_workspace", "default") != "default":
            import pc
            if not pc.valid_path(values["pc_workspace"]):
                raise Problem(400, "Enter a full Windows folder path.")
        if values.get("server_workspace", "default") != "default" and not server_host.valid_path(values["server_workspace"]):
            raise Problem(400, "Enter a full Linux folder path.")
        if "workspace_id" in values and values["workspace_id"] != "default":
            # Preserve draft text when an external drive is disconnected.
            wid = identifier(values["workspace_id"])
            if not self.db.execute("SELECT 1 FROM workspaces WHERE id=?", (wid,)).fetchone():
                raise Problem(404, "Choose a folder in the native picker first.")
            if not draft and values.get("machine") not in REMOTE_FOLDERS:
                self.workspace(wid)
        return values

    def _selection(self, chat, body):
        changes = self._metadata(body)
        if "group" in changes and changes["group"] != chat["group"]:
            changes.update(self._sidebar_placement(chat, changes["group"]))
        provider = body.get("provider", chat["provider"])
        if provider not in CHAT_PROVIDERS:
            raise Problem(400, "Choose an available provider.")
        if provider != chat["provider"]:
            # Earlier versions stored the provider only on the conversation. Freeze it
            # before its first switch, in the same transaction as the validated change.
            self.db.execute("UPDATE turns SET turn_provider=? WHERE chat_id=? AND turn_provider IS NULL",
                            (chat["provider"], chat["id"]))
            changes = dict(provider=provider, model="", effort=providers.INITIAL_EFFORT, speed="standard") | changes
        elif any(k in changes and changes[k] != chat[k] for k in ("machine", "model")):
            changes.setdefault("speed", "standard")
        return changes

    def _validate_run(self, record, *, sending=False):
        if record["provider"] == "custom":
            if (self.provider is not native_provider or record["machine"] != "mac"
                    or record["permission"] != "read-only" or record["effort"] != "auto"
                    or record["speed"] != "standard"):
                raise Problem(400, "Use a local, read-only API chat.")
            if sending and not any(m["id"] == record["model"] for m in self.accounts.models()):
                if record["model"].startswith("ollama-"):
                    raise Problem(409, "Open Ollama in Accounts and choose an installed model.")
                raise Problem(409, "Choose an enabled API model in Accounts.")
            return
        level = providers.effective_effort(record["effort"])
        target = record["machine"]
        remote = target in REMOTE_FOLDERS
        if os.name == "nt" and remote:
            raise Problem(409, "Choose this PC to run a local message.")
        info = (self.server_info if target == "server" else self.pc_info) or {}
        if remote and sending:
            label = "Server" if target == "server" else "PC"
            if not info.get("online"):
                raise Problem(409, f"{label} is offline. Reconnect or select MacBook.")
            if record["provider"] not in info.get("providers", []):
                raise Problem(409, f"The selected provider is unavailable on {label}.")
            if target == "pc" and record["provider"] == "claude" and info.get("claude_signed_in") is False:
                import pc
                raise Problem(409, pc.CLAUDE_SIGN_IN)
            if target == "server":
                if record["provider"] == "claude" and record["permission"] == "bypass":
                    raise Problem(409, server_host.CLAUDE_ROOT)
                if record["provider"] == "codex" and not info.get("models"):
                    raise Problem(409, "Choose an available Codex model on the server.")
        claude = record["provider"] == "claude"
        if claude:
            models = providers.claude_aliases() if remote else self.claude_models
        else:
            models = (info.get("models") or []) if remote else self.models
            if not models and target == "pc":
                models = self.models
        selected = next((m for m in models if m["id"] == record["model"]), None)
        if record["model"] and not selected and (claude or models and (sending or not remote)):
            raise Problem(409, "Select a model available on this computer.")
        levels = selected["efforts"] if selected else (providers.EFFORT_LEVELS if claude else providers.CODEX_EFFORTS)
        if level != "default" and level not in (levels or ("auto",)):
            raise Problem(400, "Choose an effort level supported by this model.")
        if record["speed"] != "standard" and (claude or not selected or (remote and not info.get("models"))
                                               or record["speed"] not in selected.get("speeds", ())):
            raise Problem(400, "Choose a speed supported by this model on this computer.")

    def _update(self, cid, settings):
        scope = {"machine", "workspace_id", "pc_workspace", "server_workspace", "permission", "provider", "remote_enabled"} & settings.keys()
        if scope:
            old = self.db.execute("SELECT machine,workspace_id,pc_workspace,server_workspace,permission,provider,remote_enabled FROM chats WHERE id=?", (cid,)).fetchone()
            if old and any(old[k] != settings[k] for k in scope):
                self.scope_versions[cid] = self.scope_versions.get(cid, 0) + 1
        # Keys come from SETTINGS or the edit-only pinned flag.
        columns = ["group_name" if key == "group" else key for key in settings]
        fields = "".join(f"{key}=?," for key in columns)
        self.db.execute(f"UPDATE chats SET {fields}updated_at=max(updated_at+1,?) WHERE id=?",
                        (*settings.values(), now(), cid))

    def edit(self, cid, body, limit=None):
        if body.keys() == {"auto_title"} and body["auto_title"] is True:
            with self.lock:
                chat = self._chat(cid)
                request = self._naming_request(chat, recent=True)
            # The request runs outside the lock. A local name remains the fallback.
            title = self._ask_name(chat, request, threading.Event(), 20) if request else None
            with self.lock, self.db:
                chat = self._chat(cid)
                source = "model" if title else None
                title = title or self._suggest_title(chat, recent=True)
                if not title:
                    raise Problem(409, "Send a message with a topic first.")
                self._update(cid, {"title": title, "generated_title": None, "title_source": source})
                return self.detail(cid, limit)
        if not body or body.keys() - SETTINGS - {"pinned", "provider", "archived"}:
            raise Problem(400, "Unknown conversation setting.")
        with self.lock, self.db:
            existing = self._chat(cid)
            changes = self._selection(existing, body)
            if "title" in changes and (changes["title"] != existing["title"] or len(body)==1):
                changes["generated_title"] = None
                changes["title_source"] = "user"
            if changes.keys() & {"machine", "provider", "model", "effort", "speed"}:
                self._validate_run(existing | changes)
            if "machine" in body:
                changes["source_machine"] = None
            if "archived" in body:
                if type(body["archived"]) is not bool:
                    raise Problem(400, "Invalid archive setting.")
                changes["archived"] = body["archived"]
            if "pinned" in body:
                if type(body["pinned"]) is not bool:
                    raise Problem(400, "Invalid pin setting.")
                changes["pinned"] = body["pinned"]
                if body["pinned"] != existing["pinned"] or "pin_rank" in changes:
                    changes["pin_rank"] = -now() if body["pinned"] else None
            self._update(cid, changes)
            return self.detail(cid, limit)

    def branch(self, body, limit=None):
        if body.keys() - {"chat_id", "request_id", "title", "provider"}:
            raise Problem(400, "Unknown branch option.")
        parent_id = identifier(body.get("chat_id"))
        rid = body.get("request_id")
        with self.lock, self.db:
            parent = self._chat(parent_id)
            model = body.get("provider", parent["provider"])
            if model not in CHAT_PROVIDERS:
                raise Problem(400, "Choose an available provider.")
            args = (parent_id,) if rid is None else (parent_id, identifier(rid))
            end = self.db.execute("""SELECT seq,request_id FROM turns WHERE chat_id=? AND status='done' """
                                  + ("AND request_id=?" if rid is not None else "ORDER BY seq DESC LIMIT 1"), args).fetchone()
            if rid is not None and not end:
                raise Problem(409, "Choose a completed message in this conversation.")
            title = self._metadata(body).get("title", ("Branch of " + parent["title"])[:140])
            cid = uuid.uuid4().hex
            self.db.execute("""INSERT INTO chats(id,title,provider,updated_at,group_name,color,permission,
                                                 effort,workspace_id,machine,pc_workspace,server_workspace,model,speed,parent_id,parent_request_id,remote_enabled)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (cid, title, model, now(), parent["group"], parent["color"],
                             parent["permission"],
                             parent["effort"] if model == parent["provider"] else providers.INITIAL_EFFORT,
                             parent["workspace_id"], parent["machine"], parent["pc_workspace"], parent["server_workspace"],
                             parent["model"] if model == parent["provider"] else "",
                             parent["speed"] if model == parent["provider"] else "standard",
                             parent_id, end["request_id"] if end else None, parent["remote_enabled"]))
            if end:
                self.db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,image_count,created_at,started_at,finished_at,status,reply,turn_provider,options,plan_snapshot,context_scope)
                    SELECT lower(hex(randomblob(16))),?,randomblob(32),text,has_image,image_count,created_at,started_at,finished_at,status,reply,
                           coalesce(turn_provider,?),options,plan_snapshot,context_scope
                    FROM turns WHERE chat_id=? AND seq<=? AND status IN ('done','imported') ORDER BY seq""",
                    (cid, parent["provider"], parent_id, end["seq"]))
                # The copy has fresh request IDs. Match by the same ordered subset,
                # including legacy image turns that had no saved preview.
                self.db.execute("""WITH
                    original AS (SELECT request_id,row_number() OVER (ORDER BY seq) AS n FROM turns
                        WHERE chat_id=? AND seq<=? AND status IN ('done','imported') AND has_image),
                    copied AS (SELECT request_id,row_number() OVER (ORDER BY seq) AS n FROM turns
                        WHERE chat_id=? AND has_image)
                    INSERT INTO prompt_images(request_id,ordinal,content)
                    SELECT copied.request_id,i.ordinal,i.content FROM original JOIN copied USING(n)
                        JOIN prompt_images i ON i.request_id=original.request_id""", (parent_id, end["seq"], cid))
            return self.detail(cid, limit)

    def _title_project(self, settings, parent=None):
        # A registered local folder is a fallback when a prompt has no subject.
        # Avoid promoting remote paths, filenames or the user's home to a title.
        previous = parent or {}
        machine = settings.get("machine", previous.get("machine", "mac"))
        wid = settings.get("workspace_id", previous.get("workspace_id", "default"))
        project = None
        if machine == "mac" and isinstance(wid, str) and wid != "default":
            row = self.db.execute("SELECT path FROM workspaces WHERE id=?", (wid,)).fetchone()
            if row:
                folder = Path(row["path"])
                if folder != Path.home() and not folder.name.startswith("."):
                    project = folder.name
        return project

    def _new_title(self, text, settings, parent=None):
        return initial_title(text, self._title_project(settings, parent))

    def _naming_request(self, chat, *, recent=False):
        """Text for one naming request. Call with the lock held."""
        if not self.namer or chat.get("machine", "mac") != "mac":
            return None
        from sources import naming_request
        # Always stop at the most recent privacy or client boundary.
        if chat["provider"] not in PROVIDERS and not self.name_api_chats:
            return None
        rows = self.db.execute("""SELECT substr(text,1,1200),context_scope,options FROM turns
            WHERE chat_id=? ORDER BY seq DESC LIMIT 7""", (chat["id"],)).fetchall()
        if not rows:
            return None
        scope = rows[0][1] or "local"
        prompts = []
        for text, key, raw in rows:
            if prompts and (key != scope or scope == "private"):
                break
            if run_history.memory_off(text) or (run_history.settings(raw) or {}).get("without_memory"):
                return None
            prompts.append(text)
        if not recent and len(prompts) < len(rows):
            from sources import has_topic
            # The topic came earlier. A follow-up alone would name the wrong thing.
            if has_topic([row[0] for row in reversed(rows[len(prompts):])]):
                return None
        prompts.reverse()
        # Local conversations can share style within the same folder.
        # Never pass another chat's title to an external API or across a client boundary.
        examples = []
        if chat["provider"] in PROVIDERS and scope == "local":
            examples = [r[0] for r in self.db.execute("""SELECT title FROM chats AS c WHERE
                title_source='user' AND id!=? AND machine='mac' AND workspace_id=? AND
                NOT EXISTS (SELECT 1 FROM turns t WHERE t.chat_id=c.id AND
                    (coalesce(t.context_scope,'local')!='local' OR json_extract(t.options,'$.without_memory')=1))
                ORDER BY updated_at DESC LIMIT 24""", (chat["id"], chat["workspace_id"]))]
        project = self._title_project(chat) if chat["provider"] in PROVIDERS else None
        return naming_request(prompts, examples=examples, project=project)

    def _model_name(self, provider, model, request, cancel):
        if provider not in PROVIDERS:
            # Other models have no CLI. They are reached through their own account.
            if not self.name_api_chats:
                return None
            # Explicit opt-in only. No local reference files, examples or history.
            if provider != "custom":
                return None
            job = Job("", "", provider, request, None, {"model": model}, cancel=cancel,
                      record={"attempts": 1, "checks": {}})
            return self.accounts.invoke(job, request, [], {"model": model})
        env = {}
        if self.provider is native_provider:
            import provider_setup
            # Use the profile selected in Accounts, the same one that answers the chat.
            aid = self.accounts.selection(provider, model)
            row = next((r for r in self.accounts.rows() if r["id"] == aid and r["provider"] == provider), None)
            if not row or not row["enabled"]:
                raise providers.ProviderError("auth")
            env = self.accounts.environment(row)
            if not provider_setup.subscription_login(provider, env):
                raise providers.ProviderError("auth")
        providers.WORKSPACE.mkdir(mode=0o700, parents=True, exist_ok=True)
        known = self.claude_models if provider == "claude" else self.models
        # A short name does not need the working model. The smallest Claude model
        # copies names from the examples into unrelated titles.
        light = ("sonnet",) if provider == "claude" else ("gpt-6-luna", "gpt-5.6-luna")
        model = next((name for name in light if any(m.get("id") == name for m in known)), model)
        efforts = next((m.get("efforts") for m in known if m.get("id") == model), None)
        effort = "auto" if provider == "claude" and efforts == [] else "low"
        # An empty folder keeps project instructions and files out of the request.
        # Its path is visible to the model, so prefer one that names no product.
        with tempfile.TemporaryDirectory(dir=providers.WORKSPACE if providers.WINDOWS else None) as folder:
            return self.provider(provider, request, [], None, cancel, options={
                "permission": "read-only", "effort": effort, "model": model, "machine": "mac",
                "workspace": folder, "private_turn": True,
                **({"account_env": env} if env else {})})

    def _ask_name(self, chat, request, cancel, seconds):
        """A validated name or None. Never call with the lock held."""
        from sources import naming_reply
        timer = threading.Timer(seconds, cancel.set)
        timer.daemon = True
        timer.start()
        try:
            return naming_reply(self.namer(chat["provider"], chat["model"], request, cancel))
        except Exception:
            # A naming failure must never affect the conversation.
            return None
        finally:
            timer.cancel()

    def _name_later(self, chat):
        """Name a chat whose title is still automatic. Call with the lock held."""
        cid = chat["id"]
        if self.closed or cid in self.naming or self.naming_tries.get(cid, 0) >= 3:
            return
        try:
            request = self._naming_request(chat)
        except Exception:
            request = None
        # A failed first attempt is repeated with the message that had the topic.
        request = request or self.naming_requests.get(cid)
        if not request:
            return
        self.naming_requests[cid] = request
        cancel = threading.Event()
        thread = threading.Thread(target=self._name, args=(dict(chat), request, cancel), daemon=True)
        self.naming[cid] = thread, cancel
        self.naming_tries[cid] = self.naming_tries.get(cid, 0) + 1
        thread.start()

    def _name(self, chat, request, cancel):
        cid, title = chat["id"], None
        try:
            with self.naming_slots:
                if not cancel.is_set():
                    title = self._ask_name(chat, request, cancel, 60)
        finally:
            with self.lock:
                self.naming.pop(cid, None)
                if title or self.naming_tries.get(cid, 0) >= 3:
                    self.naming_requests.pop(cid, None)
                if title and not self.closed:
                    # A name the person set in the meantime always wins.
                    with self.db:
                        self.db.execute("""UPDATE chats SET title=?,generated_title=NULL,title_source='model',
                                           updated_at=max(updated_at+1,?) WHERE id=? AND title=generated_title""",
                                        (title, now(), cid))
                self.lock.notify_all()

    def _suggest_title(self, chat, *, recent=False, latest=None):
        # Use only user prompts in this conversation. Avoid persisting prompts,
        # assistant output, or paths in the naming metadata.
        order = "DESC" if recent else "ASC"
        prompts = [r[0] for r in self.db.execute(
            "SELECT substr(text,1,1024) FROM turns WHERE chat_id=? ORDER BY seq " + order + " LIMIT 5",
            (chat["id"],))]
        if not prompts:
            return None
        try:
            from sources import conversation_title, has_topic
            project = self._title_project(chat)
            if not recent and len(prompts) == 5 and not has_topic(prompts) and latest:
                # A long setup or a string of screenshots may precede the task.
                prompts.append(latest[:1024])
            # Never restyle an existing title merely because a newer formatter is installed.
            if not recent and len(prompts) > 1 and conversation_title(prompts[:-1], project=project) != chat["title"]:
                return chat["title"]
            # Learn punctuation only. No title text enters the prompt or another chat.
            separator = " "
            if chat["machine"] == "mac" and not any(run_history.memory_off(t) for t in prompts):
                styles = self.db.execute("""SELECT instr(title,' - ') > 0 FROM chats
                    WHERE title_source='user' AND id!=? AND machine='mac' AND workspace_id=?
                    AND group_name=? ORDER BY updated_at DESC LIMIT 5""",
                    (chat["id"], chat["workspace_id"], chat["group"])).fetchall()
                if len(styles) >= 2 and sum(row[0] for row in styles) * 2 > len(styles):
                    separator = " - "
            title = conversation_title(prompts, project=project, separator=separator)
            if isinstance(title, str) and title.strip() and len(title)<=140:
                if recent and title in {"Chat", "Code", "Screenshot"}:
                    return None
                return title.strip()
        except Exception:
            # A failed formatter must never prevent the message from being sent.
            pass
        return None

    def _admit(self, rid, digest):
        if self.closed:
            raise Problem(503, "The local server is shutting down.")
        self._reject_deleted_request(rid)
        known = self.db.execute("SELECT digest FROM turns WHERE request_id=?", (rid,)).fetchone()
        if known:
            if known["digest"] != digest:
                raise Problem(409, "This request ID already belongs to a different message.")
            return dict(self.db.execute(ACK, (rid,)).fetchone())
        if len(self.pending) >= MAX_PENDING:
            raise Problem(429, "The queue is full. Try again shortly.")

    def submit(self, body):
        if body.keys() - SETTINGS - {"request_id", "chat_id", "draft_id", "provider", "text", "image", "images", "save_previews", "delivery", "workflow", "plan_from"}:
            raise Problem(400, "Unknown message field.")
        save_previews = body.get("save_previews", False)
        if type(save_previews) is not bool:
            raise Problem(400, "Invalid image preview setting.")
        # Only the first send may set visibility. Later messages cannot undo a desktop opt-out.
        if body.get("chat_id") is not None and "remote_enabled" in body:
            raise Problem(400, "Change phone access on the conversation.")
        if body.get("delivery", "auto") not in ("auto", "queue", "parallel"):
            raise Problem(400, "Choose automatic delivery, queue or a parallel session.")
        parallel = body.get("delivery") == "parallel"
        if parallel and not body.get("chat_id"):
            raise Problem(400, "Open a conversation before starting a parallel session.")
        separate = body.get("delivery") == "queue"
        rid = identifier(body.get("request_id"))
        did = draft_key(body)
        cid = body.get("chat_id")
        if cid is not None:
            identifier(cid)
        model, text = body.get("provider"), body.get("text", "")
        if model not in CHAT_PROVIDERS:
            raise Problem(400, "Choose an available provider.")
        image = message_images(body)
        images = providers.image_parts(image)
        if not isinstance(text, str) or len(text) > 32000 or (not text.strip() and not image):
            raise Problem(400, "Write up to 32,000 characters or attach a screenshot.")
        workflow = body.get("workflow")
        if model == "custom" and (workflow or rid.startswith(("phone_", "schedule_"))):
            raise Problem(400, "API models are available for desktop chat only.")
        if "workflow" in body and (workflow not in ("plan", "run", "revise") or body.get("delivery", "auto") != "auto"
                                   or rid.startswith(("phone_", "schedule_"))):
            raise Problem(400, "Invalid plan action.")
        source = None
        if "plan_from" in body:
            source = identifier(body["plan_from"])
            if not cid or workflow not in ("run", "revise"):
                raise Problem(400, "Select a plan in this conversation.")
        # Retain the original digest for existing requests without advanced settings.
        digest = hashlib.sha256(json.dumps([cid, model, text], ensure_ascii=False).encode())
        if save_previews and images:
            digest.update(b"\0save_previews\0")
        if workflow:
            digest.update(b"\0workflow\0" + json.dumps([workflow, source]).encode())
            separate = True
        if parallel:
            digest.update(b"\0parallel\0")
        if separate:
            digest.update(b"\0queue\0")
        if len(images) > 1:
            digest.update(b"\x00images" + bytes([len(images)]))
            for data in images:
                digest.update(struct.pack(">I", len(data)))
                digest.update(data)
        else:
            digest.update(image or b"")
        # Explicit composer action only. Never infer privacy or routing from prose.
        private_command = bool(re.match(r"^/private(?:\s|$)", text)) and not source
        if private_command:
            text = text[len("/private")+1:]
            if not text.strip() and not image:
                raise Problem(400, "Add a message or an image after /private.")
        extras = {key: body[key] for key in body.keys() & SETTINGS}
        if "draft_id" in body:
            digest.update(did.encode())
        if extras:
            digest.update(json.dumps(extras, sort_keys=True, ensure_ascii=False).encode())
        if workflow == "revise":
            with self.lock:
                if known := self._admit(rid, digest.digest()):
                    return known
                job, scope = self._revision_target(body, cid, source, model)
                guard = self._live_guard(job)
                request = self._source_request(model, scope, text)
            result = self._sources(request)
        with self.lock:
            if known := self._admit(rid, digest.digest()):
                return known
            stamp = now()
            if workflow == "revise":
                current, current_scope = self._revision_target(body, cid, source, model)
                if (current is not job or current_scope != scope or self._live_guard(job) != guard
                        or self._source_request(model, scope, text) != request
                        or request.account_state != job.account_state):
                    raise Problem(409, "The run changed. Review it before editing.")
                return self._revise(job, scope, rid, text, digest.digest(), stamp, result)
            with self.db:
                new_conversation = parallel or cid is None
                if parallel:
                    # Independent history and worker. Commit the link and its first request
                    # together, after checking the original ID, so a retry never spawns twice.
                    parent = self._chat(cid)
                    cid = uuid.uuid4().hex
                    self.db.execute("""INSERT INTO chats(id,title,updated_at,provider,group_name,permission,
                        effort,workspace_id,machine,pc_workspace,server_workspace,model,speed,parent_id,is_subsession,remote_enabled)
                        SELECT ?,?,?,provider,group_name,permission,effort,workspace_id,machine,pc_workspace,
                               server_workspace,model,speed,id,1,remote_enabled FROM chats WHERE id=?""",
                        (cid, self._new_title(text, body, parent), stamp, parent["id"]))
                elif cid is None:
                    cid = uuid.uuid4().hex
                    title = self._new_title(text, body)
                    self.db.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES (?,?,?,?)", (cid, title, model, stamp))
                chat = self._chat(cid)
                changes = self._selection(chat, body)
                if changes.get("effort", chat["effort"]) == "default":
                    changes["effort"] = providers.INITIAL_EFFORT
                chat.update(changes)
                # The conversation keeps the selection. Each queued turn gets its own snapshot.
                # After the first local turn use local activity for grouping.
                if chat.get("source_seen") or chat.get("source_active"):
                    changes.update(source_seen=None, source_active=None, source_machine=None,
                                   source_project=(chat.get('source_project') or 'Workspace') if chat.get('source_active') else None)
                self._update(cid, changes)
                self._validate_run(chat, sending=True)
                options = {k: chat[k] for k in RUN_FIELDS}
                target = options["machine"]
                if self.provider is native_provider and target == "mac":
                    selected = self.accounts.selection(model, options["model"])
                    if selected and selected != model:
                        options["account_id"] = selected
                for host, field_name in REMOTE_FOLDERS.items():
                    if target != host:
                        options.pop(field_name)
                if target in REMOTE_FOLDERS:
                    path = options[REMOTE_FOLDERS[target]]
                    options["workspace_id"] = "default" if path == "default" else target
                else:
                    self.workspace(options["workspace_id"])
                if workflow:
                    options["workflow"] = workflow
                    if workflow == "plan":
                        options["permission"] = "read-only"
                    if source:
                        # Bind one click to the visible, most recent proposal. A second
                        # click or an intervening message must not trigger another run.
                        previous = self.db.execute("""SELECT request_id,status,options,reply,text,
                            coalesce(image_count,has_image) AS image_count FROM turns
                            WHERE chat_id=? ORDER BY seq DESC LIMIT 1""", (cid,)).fetchone()
                        if not previous or previous["request_id"] != source or previous["status"] != "done":
                            raise Problem(409, "This plan is no longer current. Review the latest message.")
                        saved = run_history.settings(previous["options"]) or {}
                        if (saved.get("workflow") != "plan" or not _proposal(previous["reply"])
                                or len(previous["text"]) + len(previous["reply"]) > run_history.LIMIT
                                or saved.get("machine") != target or saved.get(REMOTE_FOLDERS.get(target, "workspace_id"))
                                != options.get(REMOTE_FOLDERS.get(target, "workspace_id"))):
                            raise Problem(409, "Use a current plan in its original workspace.")
                        if len(images) != previous["image_count"]:
                            raise Problem(409, "Attach the plan's reference images before running it.")
                        options["plan_from"] = source
                        if saved.get("without_memory"):
                            options["without_memory"] = True
                if private_command or os.environ.get("PAMET_VKLADANI") == "0":
                    options["without_memory"] = True
                revision, _ = self._destination(model, options)
                self.db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,image_count,created_at,status,options,turn_provider,separate_turn,shared_revision)
                                   VALUES (?,?,?,?,?,?,?,'queued',?,?,?,?)""",
                                (rid, cid, digest.digest(), text, bool(image), len(images), stamp, json.dumps(options), model, separate, revision))
                if save_previews and images:
                    self.db.executemany("INSERT INTO prompt_images(request_id,ordinal,content) VALUES (?,?,?)",
                                        ((rid, i, data) for i, data in enumerate(images)))
                naming = False
                if "title" in body:
                    self.db.execute("UPDATE chats SET generated_title=NULL,title_source='user' WHERE id=?", (cid,))
                else:
                    # The first useful prompt can arrive after an attachment, a
                    # greeting or a live follow-up. Stop revisiting mature titles.
                    automatic = new_conversation or self.db.execute(
                        "SELECT 1 FROM chats WHERE id=? AND title=generated_title", (cid,)).fetchone()
                    if automatic:
                        title = self._suggest_title(chat, latest=text) or chat["title"]
                        self.db.execute("UPDATE chats SET title=?,generated_title=? WHERE id=?", (title, title, cid))
                        naming = not rid.startswith("schedule_")
                # Promote a follow-up atomically. Phone sends never consume Mac drafts.
                if not rid.startswith(("phone_", "schedule_")):
                    if body.get("chat_id") is None:
                        import outputs
                        outputs.promote(self.db, did, cid)
                    self._promote_followup(did, rid, text, model)
            self.pending[rid] = Job(rid, cid, model, text, image, options, separate=separate)
            if naming:
                self._name_later(dict(chat, provider=model))
            self.lock.notify_all()
            return {"chat_id": cid, "request_id": rid, "status": "queued", "image_count": len(images)}

    def _revision_target(self, body, cid, source, model):
        # A plan edit is addressed to one live run. It cannot change the draft,
        # the chosen scope, or ever become the next autonomous task.
        if not source or set(body) != {"request_id", "chat_id", "workflow", "plan_from", "provider", "text"}:
            raise Problem(400, "Choose a running plan.")
        job = self.executing.get(cid)
        if (not job or not job.live or job.rid != source or job.provider != model or job.cancel.is_set()
                or job.sending or any(j.cid == cid for j in self.pending.values())
                or not events.read(source).get("plan")):
            raise Problem(409, "The run changed or has pending input. Review it before editing.")
        scope = {k: v for k, v in job.options.items() if k in RUN_FIELDS or k == "account_id"}
        chat = self._chat(cid)
        if chat["provider"] != model or any(scope[k] != chat[k] for k in ("workspace_id","machine","permission")):
            raise Problem(409, "The workspace or permissions changed. Review the current run.")
        if job.options.get("account_id"):
            scope["account_id"] = job.options["account_id"]
        return job, scope

    def _revise(self, job, scope, rid, text, digest, stamp, result):
        cid, source, model = job.cid, job.rid, job.provider
        revision, version, _, _, _, client = result
        if (job.context_scope == "private" or client not in (job.context_scope, (job.context_scope or "").split("/")[0])
                or version != (job.record or {}).get("shared_revision", "")):
            raise Problem(409, "The rule files or references changed. Send a separate message instead.")
        with self.db:
            self.db.execute("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,options,
                               turn_provider,steered_to,shared_revision) VALUES (?,?,?,?,0,?,'queued',?,?,?,?)""",
                            (rid, cid, digest, text, stamp, json.dumps(job.options), model, source, revision))
            self._update(cid, {})
        self.pending[rid] = Job(rid, cid, model, text, None, scope)
        self.lock.notify_all()
        return dict(self.db.execute(ACK, (rid,)).fetchone())

    def saved_context(self, rid):
        # turn_usage includes repeated inputs from tools. It cannot measure a single context.
        with self.lock:
            row = self.db.execute("""SELECT t.context_tokens,c.thread_id,c.turn_id,c.input_count,c.output_count
                FROM turns t LEFT JOIN codex_threads c ON c.chat_id=t.chat_id AND c.request_id=t.request_id
                AND t.turn_provider='codex' AND t.status IN ('done','waiting','incomplete')
                AND t.context_scope IS NOT NULL AND t.context_scope!='private'
                WHERE t.request_id=?""", (rid,)).fetchone()
        if row:
            if type(row[0]) is int and 0 < row[0] <= 10**12:
                return row[0]
            if row[1]:
                return run_history.codex_context(*row[1:])

    def stop(self, body):
        if set(body) != {"request_id"} and not (
                set(body) == {"request_id", "only_if_queued"} and body["only_if_queued"] is True):
            raise Problem(400, "Supply the request ID.")
        rid = identifier(body["request_id"])
        with self.lock:
            row = self.db.execute(ACK, (rid,)).fetchone()
            if not row:
                raise Problem(404, "Message not found.")
            # A queued row on screen can be stale by the time the click reaches us.
            # Only an explicit Stop may interrupt a job that has already started.
            if body.get("only_if_queued") and row["status"] != "queued":
                return dict(row)
            if row["status"] in ACTIVE:
                with self.db:
                    self.db.execute("""UPDATE turns SET status='stopped',
                                       finished_at=CASE WHEN started_at IS NOT NULL THEN ? END
                                       WHERE request_id=?""", (now(), rid))
                    self._update(row["chat_id"], {})
                self.pending.pop(rid, None)
                job = self.executing.get(row["chat_id"])
                if job and job.rid == rid:
                    job.cancel.set()
                    with self.db:
                        self.db.execute("UPDATE turns SET status='stopped' WHERE steered_to=? AND status='steered'", (rid,))
                self.lock.notify_all()
            return dict(self.db.execute(ACK, (rid,)).fetchone())

    def _next(self):
        with self.lock:
            while not self.closed:
                # A saturated Mac must not consume PC or server capacity. Only
                # the first turn in each chat may compete, even across hosts.
                occupied = {}
                for running in self.executing.values():
                    target = running.options["machine"]
                    occupied[target] = occupied.get(target, 0) + 1
                blocked = set(self.executing)
                for job in self.pending.values():
                    if job.cid in blocked:
                        continue
                    blocked.add(job.cid)
                    if occupied.get(job.options["machine"], 0) >= WORKERS_PER_HOST:
                        continue
                    job = self.pending.pop(job.rid)
                    self.executing[job.cid] = job
                    return job
                self.lock.wait()
            return None

    def _work(self):
        while (job := self._next()) is not None:
            reason = None
            events.begin_request(job.rid)
            try:
                reply = self._run(job)
                if not isinstance(reply, str) or len(reply.encode()) > 1_000_000:
                    raise providers.ProviderError("output")
                if not reply.strip():
                    raise providers.ProviderError("empty")
                status, error = "done", None
            except (Problem, providers.ProviderError) as exc:
                status, reply, error = "error", None, str(exc)
                reason = exc.reason if isinstance(exc, providers.ProviderError) and exc.reason in providers.ProviderError.messages else "invalid_run"
            except InterruptedError:
                status, reply, error = "interrupted", None, INTERRUPTED
            except Exception:
                status, reply, error = "error", None, FAILED
            with self.lock:
                try:
                    if job.sending:
                        LiveInput(self, job).resolve(None)
                    with self.db:
                        for row in self.db.execute("SELECT request_id FROM turns WHERE steered_to=? AND status='queued'",
                                                   (job.rid,)).fetchall():
                            self.pending.pop(row[0], None)
                            if job.record:
                                job.record["checks"]["pending_changes"] = True
                            self.db.execute("UPDATE turns SET status='stopped',error=? WHERE request_id=?",
                                            ("The run ended before the plan edit was delivered.", row[0]))
                            self._update(job.cid, {})
                    records = [row for row in events.subagents(job.cid) if row["request_id"] == job.rid]
                    if not job.cancel.is_set():
                        if status == "done" and job.record["checks"].get("input_question") is True:
                            status, reason = "waiting", "user_decision"
                        with self.db:
                            final = job.rid
                            if job.additions:
                                # Keep each original prompt, but render the single answer after the last one.
                                final = job.additions[-1]
                                self.db.execute("""UPDATE turns SET started_at=(SELECT started_at FROM turns WHERE request_id=?),
                                                status='running' WHERE request_id=?""", (job.rid, final))
                                self.db.executemany("UPDATE turns SET status=?,reply=NULL WHERE request_id=?",
                                                    [(status, key) for key in [job.rid, *job.additions[:-1]]])
                            self.db.execute("""UPDATE turns SET status=?,reply=?,error=?,
                                               finished_at=CASE WHEN started_at IS NOT NULL THEN ? END
                                               WHERE request_id=? AND status IN ('queued','running')""",
                                            (status, reply, error, now(), final))
                            # A preparation error rolls back _run's SQLite transaction.
                            # Keep its verified scope so retry cannot evade a failed check.
                            if status == "error" and job.context_scope and not job.record.get("attempts"):
                                self.db.execute("""UPDATE turns SET context_scope=?,shared_revision=?
                                    WHERE request_id=? AND chat_id=? AND context_scope IS NULL""",
                                    (job.context_scope, job.record.get("shared_revision", ""), job.rid, job.cid))
                            run_history.commit_thread(self.db, job, status, final)
                            run_record.save(self.db, job, status, reason or status, final)
                            self._update(job.cid, {"unread_request_id": final} if status in ("done", "waiting", "incomplete") else {})
                    else:
                        with self.db:
                            row = self.db.execute("SELECT status FROM turns WHERE request_id=?", (job.rid,)).fetchone()
                            if row:
                                if row[0] == "stopped" and job.record:
                                    run_history.commit_thread(self.db, job, "stopped", job.rid)
                                run_record.save(self.db, job, row[0], row[0])
                    # Save only the same filtered fields available to the desktop.
                    # A failed preview must never roll back a delivered answer.
                    usage = events.turn_usage(job.cid, job.rid)
                    tokens = events.context_tokens(job.cid, job.rid)
                    if records or usage or tokens:
                        for row in records:
                            if row["status"] == "running":
                                row["status"] = "stopped" if job.cancel.is_set() else "unknown"
                                if job.cancel.is_set():
                                    row["finished_at"] = now()
                        try:
                            with self.db:
                                if tokens:
                                    # Steered follow-ups share one stream and one final answer.
                                    target = job.additions[-1] if job.additions else job.rid
                                    self.db.execute("UPDATE turns SET context_tokens=? WHERE chat_id=? AND request_id=?",
                                                    (tokens, job.cid, target))
                                if usage:
                                    self.db.execute("""INSERT OR IGNORE INTO turn_usage
                                        (request_id, model, input_tokens, output_tokens) VALUES (?, ?, ?, ?)""",
                                        (job.rid, *usage))
                                self.db.executemany("""INSERT OR IGNORE INTO agent_results
                                    (id,request_id,name,status,created_at,finished_at,summary,summary_kind)
                                    VALUES (:id,:request_id,:name,:status,:created_at,:finished_at,:summary,:summary_kind)""",
                                    records)
                                for row in records:
                                    trace = events.agent_activity(job.cid, row["id"], row["status"])
                                    if trace and (trace["entries"] or trace["plan"]):
                                        self.db.execute("INSERT OR IGNORE INTO agent_activity VALUES (?, ?)",
                                                        (row["id"], json.dumps(trace, ensure_ascii=False)))
                        except sqlite3.Error:
                            pass
                except sqlite3.Error:
                    # If completion cannot be recorded, stop dispatch rather than guessing
                    # whether to replay a turn. Startup reconciles the unfinished rows.
                    self.closed = True
                    self.pending.clear()
                    for other in self.executing.values():
                        other.cancel.set()
                finally:
                    events.finish_request(job.rid)
                    self.executing.pop(job.cid)
                    self.lock.notify_all()
            del job, reply

    def record_limits(self, info):
        """Keep only the two numeric Claude Code windows, never the source event."""
        if not isinstance(info, dict):
            return
        windows = info.get("unifiedWindows")
        windows = windows if isinstance(windows, dict) else {}
        stamp = now()
        rows = []
        for key, period, hours in (("five_hour", "session", 5), ("seven_day", "weekly", 168)):
            window = windows.get(key)
            if not isinstance(window, dict):
                if info.get("rateLimitType") != key:
                    continue
                window = info
            reset = window.get("resetsAt", window.get("resets_at"))
            if type(reset) not in (int, float) or not 0 < reset < 10**14:
                continue
            reset = int(reset * 1000 if reset < 10**11 else reset)
            if not stamp < reset <= stamp + (hours * 60 + 5) * 60000:
                continue
            used = window.get("utilization")
            percent = None
            if type(used) in (int, float) and 0 <= used <= 100:
                percent = min(100, used * 100) if window is not info or used <= 1 else used
            rows.append((period, stamp, reset, percent))
        if rows:
            try:
                with self.lock, self.db:
                    self.db.executemany("""INSERT INTO claude_limits VALUES (?,?,?,?)
                        ON CONFLICT(period) DO UPDATE SET observed=excluded.observed,
                            reset=excluded.reset,percent=excluded.percent
                        WHERE excluded.observed>=claude_limits.observed""", rows)
            except sqlite3.Error:
                pass  # A missed meter update must not interrupt a reply.

    def account_usage(self, snapshot):
        with self.lock:
            stamp = now()
            rows = self.db.execute("SELECT * FROM claude_limits WHERE observed<=? AND reset>?",
                                   (stamp, stamp)).fetchall()
        if not rows:
            return snapshot
        # Desktop history has no reset times. Keep CLI windows independent of
        # desktop percentages, which may belong to a different signed-in account.
        report = {"observedAtMs": max(row["observed"] for row in rows), "source": "Claude Code"}
        for row in rows:
            report[row["period"]] = {"usedPct": row["percent"], "resetAtMs": row["reset"],
                                     "observedAtMs": row["observed"]}
        return dict(snapshot, claude=report)

    def _plan_writer(self, job):
        last = None

        def save(snapshot):
            nonlocal last
            value = json.dumps(snapshot, ensure_ascii=False)
            if value == last:
                return
            with self.lock:
                if self.closed or job.cancel.is_set() or self.executing.get(job.cid) is not job:
                    return
                try:
                    with self.db:
                        self.db.execute("UPDATE turns SET plan_snapshot=? WHERE request_id=? AND status='running'",
                                        (value, job.rid))
                    last = value
                except sqlite3.Error:
                    pass  # A missed progress update must not abort the provider.
        return save

    def _begin_run(self, job):
        self.db.execute("UPDATE turns SET status='running' WHERE request_id=?", (job.rid,))
        self._update(job.cid, {})
        job.record = run_record.begin(job)
        run_record.save(self.db, job, job.record["phase"])

    def _run(self, job):
        request = result = None
        if self.provider is native_provider:
            with self.lock, self.db:
                if self.closed or job.cancel.is_set():
                    raise InterruptedError()
                self._begin_run(job)
                request = self._prepare_sources(job)
            result = self._sources(request)
        with self.lock, self.db:
            if self.closed or job.cancel.is_set() or self.executing.get(job.cid) is not job:
                raise InterruptedError()
            if request is None:
                # Injected providers have no library access. Publish the running
                # state atomically with dispatch preparation, as before.
                self._begin_run(job)
            target = job.options["machine"]
            field_name = REMOTE_FOLDERS.get(target)
            path = job.options[field_name] if field_name else self.workspace(job.options["workspace_id"])["path"]
            desktop = (self.provider is native_provider and job.provider == "codex" and target == "mac"
                       and job.options["permission"] == "bypass" and job.options.get("workflow") != "plan"
                       and not job.rid.startswith(("schedule_", "phone_")))
            native = desktop and run_history.codex_conversation(job.options)
            revision, _, _, audit = self._for_job(job, request, result)
            self.db.execute("UPDATE turns SET shared_revision=?,context_scope=? WHERE request_id=?",
                            (revision, job.context_scope, job.rid))
            if revision:
                job.record["shared_revision"] = revision
            if self.provider is native_provider:
                job.record["ecosystem"] = audit
            private_turn = bool(job.options.get("without_memory") or audit.get("private"))
            if private_turn:
                job.record["without_memory"] = True
            remote_thread = None
            if native and not private_turn:
                job.record["native_delivery"] = True
                job.native_thread = run_history.thread_for(self.db, job, path)
            elif (target == "mac" and self.provider is native_provider and not private_turn
                  and not job.rid.startswith("phone_") and run_history.claude_enabled(self.root, job)):
                job.native_thread = run_history.claude_thread_for(self.db, job, path)
            elif (target in REMOTE_FOLDERS and self.provider is native_provider and not private_turn
                  and not job.rid.startswith(("schedule_", "phone_")) and run_history.codex_conversation(job.options)):
                remote_thread = server_host.thread_for(self.db, job, path, request.token)

            history = []
            if job.options.get("plan_from") or (job.provider == "custom" and not private_turn):
                try:
                    history, job.record["history"] = run_history.delivery(self.db, job)
                except run_history.LatestTooLarge:
                    raise Problem(409, "This conversation exceeds the transport limit. Start a new chat. Nothing sent.") from None
                except ValueError:
                    raise Problem(409, "The original plan or attachment is unavailable. Nothing sent.") from None
            elif private_turn:
                job.record["history_mode"] = "private"
            run_record.save(self.db, job, job.record["phase"])
            job.started = time.monotonic()
            self.db.execute("UPDATE turns SET started_at=? WHERE request_id=?", (now(), job.rid))
        options = dict(job.options, chat_id=job.cid, request_id=job.rid, workspace=path, ui_only=True)
        if remote_thread is not None:
            options["remote_thread"] = remote_thread
        interactive = not job.rid.startswith(("schedule_", "phone_"))
        if interactive:
            options["on_plan"] = self._plan_writer(job)
        job.work_path = path
        options["run_receipt"] = job.record
        if job.provider == "custom":
            # Only approved content crosses this boundary. No local paths, settings or tools.
            self._validate_run(dict(options, provider=job.provider), sending=True)
            if options.get("workflow") or job.rid.startswith(("phone_", "schedule_")):
                raise Problem(400, "API models are available for desktop chat only.")
            job.record["attempts"] += 1
            outbound = {"chat_id": job.cid, "request_id": job.rid}
            return self._route_account(job, job.text, history, outbound)
        if desktop:
            options["native_codex"] = True
            if job.native_thread:
                options["native_thread"] = job.native_thread
        options["private_turn"] = private_turn
        if job.native_thread.get("claude"):
            options["claude_thread"] = job.native_thread
        answer = self._invoke_job(job, job.text, history, options)
        if job.native_thread.get("claude") and job.native_thread.get("confirmed"):
            job.native_thread["digest"] = run_history.claude_digest(
                path, *job.native_thread["confirmed"], job.native_thread["identity"], job.native_thread.get("profile"))
        return answer

    def _invoke_job(self, job, prompt, history, options):
        target = options["machine"]
        planning = options.get("workflow") == "plan"
        job.record["attempts"] += 1
        if self.provider is native_provider:
            with self.lock, self.db:
                if job.cancel.is_set():
                    raise InterruptedError()
                run_record.save(self.db, job, "planning" if planning else "executing")
        if target == "server" and self.provider is native_provider:
            try:
                return server_host.run(job.provider, prompt, history, job.image, job.cancel, options=options)
            except server_host.ServerError as exc:
                raise Problem(409, str(exc)) from None
        if target == "pc" and self.provider is native_provider:
            import pc
            try:
                return pc.run(job.provider, prompt, history, job.image, job.cancel, options=options)
            except pc.PCError as exc:
                raise Problem(409, str(exc)) from None
        if job.provider == "claude" and self.provider is native_provider:
            options["on_limits"] = self.record_limits
        if (target == "mac" and options.get("workflow") != "plan" and not job.rid.startswith(("schedule_", "phone_"))
                and (self.provider is native_provider or getattr(self.provider, "live_input", False))
                and (job.provider == "claude" or options["permission"] == "bypass")):
            # Restricted Codex runs keep exec --ignore-user-config and its tool restrictions.
            options["live_input"] = LiveInput(self, job)
            job.live = True
        if self.provider is native_provider and target == "mac":
            return self._route_account(job, prompt, history, options)
        kwargs = {"options": options} if self.has_options else {}
        return self.provider(job.provider, prompt, history, job.image, job.cancel, **kwargs)

    def _route_account(self, job, prompt, history, options):
        try:
            return self.accounts.invoke(job, prompt, history, dict(options, model=job.options.get("model")))
        except accounts.AccountError as exc:
            raise Problem(409, str(exc)) from None


STATIC = {
    "/": (INDEX, "text/html"),
    "/favicon.ico": (INDEX.with_name("favicon.ico"), "image/x-icon"),
    "/brand.png": (INDEX.with_name("brand.png"), "image/png"),
    "/brand@2x.png": (INDEX.with_name("brand@2x.png"), "image/png"),
    "/THIRD_PARTY_NOTICES.txt": (INDEX.with_name("THIRD_PARTY_NOTICES.txt"), "text/plain"),
    **{"/" + name: (INDEX.with_name(name), "application/javascript")
       for name in ("starter.js", "accounts.js", "extras.js", "insights.js", "machines.js", "overview.js", "controls.js", "markdown.js", "viewer.js",
                    "schedules.js", "permission.js", "queue.js")},
}


PROMPT_IMAGE_ROUTE = re.compile(r"/api/prompt-image/([a-zA-Z0-9_-]{1,100})/(0|[1-9][0-9]?)")
PAGE_ROUTE = re.compile(r"/api/chats/([a-zA-Z0-9_-]{1,100})/page/([0-9]{1,3})(?:/([a-zA-Z0-9_-]{1,100}))?")


_MEDIA_SENT = object()


def _media_range(headers, size):
    """Return one inclusive byte interval, or None for a 416 response."""
    if not headers:
        return 0, size - 1
    match = len(headers) == 1 and re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", headers[0].strip(), re.I)
    if not match:
        return None
    start, end = match.groups()
    if not start:
        return (max(0, size - int(end)), size - 1) if end and int(end) else None
    first, last = int(start), min(int(end), size - 1) if end else size - 1
    return (first, last) if first <= last else None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log submitted text, request IDs, or URLs.

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send_data(self, status, data):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        mime = STATIC.get(self.path, (None, "application/json"))[1] if isinstance(data, bytes) else "application/json"
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        # WebKit inherits frame-ancestors on local blob previews. Deny framing the
        # HTTP document itself via XFO, without blocking the sandboxed file inside.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-inline'; frame-src blob:; "
                         "style-src 'unsafe-inline'; font-src data:; img-src 'self' data: blob:; connect-src 'self' blob:; "
                         "media-src 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def send_media(self, token):
        from extensions import open_media
        with open_media(self.server, token) as (fd, mime, size):
            ranges = self.headers.get_all("Range", [])
            interval = _media_range(ranges, size)
            first, last = interval or (0, -1)
            remaining = last - first + 1
            try:
                self.send_response(416 if interval is None else 206 if ranges else 200)
                self.send_header("Accept-Ranges", "bytes")
                if ranges:
                    section = f"{first}-{last}" if interval else "*"
                    self.send_header("Content-Range", f"bytes {section}/{size}")
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(remaining))
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                while remaining and self.command != "HEAD" and not self.server.chat.closed:
                    chunk = os.pread(fd, min(256 * 1024, remaining), first)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    first += len(chunk)
                    remaining -= len(chunk)
            except OSError:
                # Seeking routinely aborts an in-flight response. Never append a JSON error.
                self.close_connection = True
        return _MEDIA_SENT

    def route(self):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get_all("Origin", [])
        post = self.command == "POST"
        if (self.headers.get_all("Host") != [host] or
                self.headers.get("Sec-Fetch-Dest") in ("frame", "iframe", "embed", "object") or
                ((post or origin) and origin != ["http://" + host]) or
                (post and self.headers.get_all("X-Kestir") != ["1"])):
            raise Problem(403, "Access denied.")
        if self.server.capability is not None:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("kestir")
            if not cookie or not cookie.value.isascii() or not hmac.compare_digest(cookie.value, self.server.capability):
                raise Problem(403, "Access denied.")
        body = {}
        chat = self.server.chat
        if not post:
            if match := re.fullmatch(r"/api/media/([0-9a-f]{48})", self.path):
                return self.send_media(match[1])
            if self.command == "HEAD":
                raise Problem(404, "Not found.")
            if self.path in STATIC:
                source = STATIC[self.path][0]
                if not source.is_file() or source.is_symlink():
                    raise Problem(404, "Not found.")
                return source.read_bytes()
            if match := re.fullmatch(r"/api/receipt/([a-zA-Z0-9_-]{1,100})", self.path):
                return chat.receipt(match[1])
            if match := PROMPT_IMAGE_ROUTE.fullmatch(self.path):
                return chat.prompt_image(match[1], int(match[2]))
            if self.path == "/api/drafts":
                return chat.drafts()
            if self.path == "/api/models":
                native = bool(self.server.capability and chat.provider is native_provider)
                if native:
                    # An installation or sign-in can change the local catalog without a restart.
                    catalogs = chat.accounts.catalogs()
                    with chat.lock:
                        chat.models, chat.claude_models = catalogs
                return {"models": chat.models, "claude": chat.claude_models,
                        "claude_aliases": providers.claude_aliases(), "setup": native,
                        "ollama_targets": ollama_local.targets() if native else [],
                        "accounts_enabled": native, "custom": chat.accounts.models() if native else [],
                        "account_names": {r["id"]: r["name"] for r in chat.accounts.rows()} if native else {}}
            if self.path in ("/api/pc", "/api/server"):
                if self.server.capability is None:
                    raise Problem(403, "Open the desktop app.")
                return chat.pc_status() if self.path == "/api/pc" else chat.server_status()
            if self.path == "/api/workspaces":
                return dict(chat.workspaces(), machine_label=_machine_label())
            if self.path == "/api/usage":
                try:
                    usage = self.server.usage_provider()
                except Exception:
                    usage = {}
                return chat.accounts.displayed_usage(chat.account_usage(usage if isinstance(usage, dict) else {}))
            if match := PAGE_ROUTE.fullmatch(self.path):
                return chat.detail(match[1], int(match[2]), match[3])
            if match := re.fullmatch(r"/api/changes/([0-9]{1,10}-[0-9]{1,24}(?:-[0-9]{1,10})?)", self.path):
                return chat.list_changed(match[1])
            if self.path == "/api/chats":
                return self.server.chat.list_chats()
            if match := re.fullmatch(r"/api/chats/([a-zA-Z0-9_-]{1,100})", self.path):
                return self.server.chat.detail(match[1])
        else:
            if self.headers.get_content_type() != "application/json" or len(self.headers.get_all("Content-Type", [])) != 1:
                raise Problem(415, "Use a JSON request.")
            lengths = self.headers.get_all("Content-Length", [])
            if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not re.fullmatch("[0-9]{1,10}", lengths[0]):
                raise Problem(400, "Invalid request size.")
            size = int(lengths[0])
            if size > (MAX_MESSAGE_BODY if self.path == "/api/messages" else MAX_BODY):
                raise Problem(413, "Request too large.")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise Problem(400, "Incomplete message.")
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict):
                raise Problem(400, "Invalid request.")
            if self.path == "/api/sidebar":
                if not self.server.capability:
                    raise Problem(403, "Open the desktop app.")
                return chat.sidebar(body)
            if self.path == "/api/connections":
                if os.name == "nt" or not self.server.capability or chat.provider is not native_provider:
                    raise Problem(403, "Use the Mac app to add a computer.")
                import connections
                try:
                    return connections.add(body)
                except connections.SetupError as exc:
                    raise Problem(409, str(exc)) from None
            if self.path == "/api/server-folder":
                if self.server.capability is None or chat.provider is not native_provider:
                    raise Problem(403, "Open the desktop app.")
                path = body.get("path")
                try:
                    if set(body) != {"path"} or not server_host.check_folder(path):
                        raise Problem(400, "Enter an existing absolute Linux folder without symbolic links.")
                except server_host.ServerError as exc:
                    raise Problem(409, str(exc)) from None
                return {"path": path}
            if self.path == "/api/ollama":
                if not self.server.capability or chat.provider is not native_provider:
                    raise Problem(403, "Open the desktop app.")
                if (set(body) != {"target", "action"} or body["target"] not in ollama_local.targets()
                        or body["action"] not in ("list", "start")):
                    raise Problem(400, "Choose an available Ollama computer and action.")
                try:
                    state, models = chat.accounts.ollama.scan(body["target"], body["action"])
                except ollama_local.OllamaError as exc:
                    raise Problem(409, str(exc)) from None
                return dict(state=state, target=body["target"], models=models, custom=chat.accounts.models())
            if self.path == "/api/pc-folder":
                if self.server.capability is None or chat.provider is not native_provider:
                    raise Problem(403, "Open the desktop app.")
                import pc
                path = body.get("path")
                try:
                    if set(body) != {"path"} or not pc.check_folder(path):
                        raise Problem(400, "Enter an existing folder on a local Windows drive.")
                except pc.PCError as exc:
                    raise Problem(409, str(exc)) from None
                return {"path": path}
            if self.path == "/api/read":
                return chat.mark_read(body)
            if self.path == "/api/messages":
                return chat.submit(body)
            if self.path == "/api/stop":
                return chat.stop(body)
            if self.path == "/api/drafts":
                return chat.save_draft(body)
            if match := re.fullmatch(r"/api/branch/page/([0-9]{1,3})", self.path):
                return chat.branch(body, int(match[1]))
            if (match := PAGE_ROUTE.fullmatch(self.path)) and match[3] is None:
                return chat.edit(match[1], body, int(match[2]))
            if self.path == "/api/branch":
                return chat.branch(body)
            if match := re.fullmatch(r"/api/chats/([a-zA-Z0-9_-]{1,100})", self.path):
                return chat.edit(match[1], body)
        if self.path == "/api/context-access":
            if not post or not self.server.capability or chat.provider is not native_provider:
                raise Problem(403, "Open the desktop app.")
            return chat.context_access(body)
        if self.path == "/api/accounts":
            if not self.server.capability or chat.provider is not native_provider:
                raise Problem(403, "Open the desktop app.")
            try:
                if post and body in ({"action":"sync"}, {"action":"catalog"}):
                    return chat.accounts.sync(body["action"]=="catalog")
                if post and set(body) == {"action", "id"} and body["action"] == "verify" and isinstance(body["id"], str):
                    return chat.accounts.sync(only=body["id"])
                if post:
                    chat.accounts.change(body)
                return chat.accounts.snapshot()
            except accounts.AccountError as exc:
                raise Problem(409, str(exc)) from None
        if self.path == "/api/providers":
            if not self.server.capability or chat.provider is not native_provider:
                raise Problem(403, "Open the desktop app.")
            import provider_setup
            if not post:
                try:
                    return chat.accounts.setup_status()
                except accounts.AccountError as exc:
                    raise Problem(409, str(exc)) from None
            if (set(body) != {"provider", "action"} or body["provider"] not in PROVIDERS
                    or body["action"] not in ("install", "login")):
                raise Problem(400, "Invalid provider setup request.")
            try:
                if body["action"] == "login":
                    chat.accounts.start_login(body["provider"])
                else:
                    provider_setup.perform(body["provider"], body["action"])
            except (provider_setup.SetupError, accounts.AccountError) as exc:
                raise Problem(409, str(exc)) from None
            return {"ok": True}
        if self.path == "/api/schedules" and getattr(self.server, "schedules", None) is not None:
            import schedules
            return schedules.route(self.server, self.command, self.path, body)
        if self.server.extension_route is not None:
            result = self.server.extension_route(self.server, self.command, self.path, body)
            if result is not None:
                return result
        raise Problem(404, "Not found.")

    def do_GET(self):
        try:
            status, result = 200, self.route()
            if result is _MEDIA_SENT:
                return
        except Problem as exc:
            status, result = exc.status, {"error": str(exc)}
        except (ValueError, RecursionError):
            status, result = 400, {"error": "Invalid request."}
        except Exception:
            status, result = 500, {"error": "Unable to process this request."}
        try:
            self.send_data(status, result)
        except OSError:
            pass  # The committed request is still queryable after a disconnect.

    do_POST = do_GET
    do_HEAD = do_GET


class Server(ThreadingHTTPServer):
    daemon_threads = False

    def server_close(self):
        if hasattr(self, "chat"):
            self.chat.interrupt()
        super().server_close()
        if hasattr(self, "chat"):
            self.chat.close()
            del self.chat


def make_server(*, state_dir=STATE, provider=native_provider, port=PORT, usage_provider=None, capability=None, extension_route=None):
    if provider is native_provider and not capability:
        raise ValueError("Start the signed KESTIR application to access native providers.")
    server = Server(("127.0.0.1", port), Handler)
    try:
        if extension_route is None and INDEX.with_name("extensions.py").is_file():
            from extensions import route as extension_route
        server.extension_route = extension_route
        server.state_dir = Path(state_dir)
        server.usage_provider = usage_provider or dict
        server.capability = capability
        server.chat = Chat(Path(state_dir), provider, server.usage_provider)
    except BaseException:
        server.server_close()
        raise
    return server


if __name__ == "__main__":
    raise SystemExit("Open KESTIR CODE to run this backend with private local authentication.")
