"""Application endpoints. Workspace authority comes from the native folder picker."""
import base64
import os
import re
import json
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import events
import import_history
import loops
import providers
import workspace
from core import Problem


def start(server):
    if getattr(server, "maintenance", None) is not None:
        return
    server.phone_lock = threading.Lock()
    server.phone = None
    server.phone_saved = server.chat.root / "remote-phone.json"
    server.phone_stop = threading.Event()
    server.maintenance = loops.install(server)
    with server.chat.lock, server.chat.db:
        server.chat.db.execute("CREATE TABLE IF NOT EXISTS loop_settings(id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
        server.chat.db.execute("CREATE TABLE IF NOT EXISTS preferences(id INTEGER PRIMARY KEY CHECK(id=1), settings TEXT NOT NULL)")
        saved = list(server.chat.db.execute("SELECT id,enabled FROM loop_settings"))
    for name, enabled in saved:
        if name in loops.CHECKS:
            server.maintenance.configure(name, bool(enabled))
    if server.capability and os.name != "nt":
        threading.Thread(target=_restore_phone, args=(server, server.phone_stop), daemon=True).start()


def _restore_phone(server, stop):
    # Retry after app updates, wake and network changes. Never publish a new pairing code.
    while not stop.is_set():
        with server.phone_lock:
            if stop.is_set() or server.chat.closed:
                return
            if server.phone_saved.is_file() and (not server.phone or not server.phone.status()["enabled"]):
                if server.phone:
                    server.phone.close()
                    server.phone = None
                try:
                    from funnel import RemotePhone
                    server.phone = RemotePhone(server, resume=True)
                except Exception:
                    pass  # Keep Disable access available even with Tailscale offline.
        stop.wait(10)


def enable_server_loops(server, **options):
    """Opt in to the read-only server timers. Needs the app's private capability."""
    if not server.capability:
        raise ValueError("Server loops are available only inside the KESTIR application.")
    server.server_loops = loops.ServerLoops(**options)


def loop_status(server, local):
    """Local checks, plus a separate "server" part if the app opted in."""
    remote = getattr(server, "server_loops", None)
    if getattr(server, "schedules", None) is not None:
        local = dict(local, schedules=True)
    return local if remote is None else dict(local, server=remote.status())


def stop(server):
    server.server_loops = None
    controller = getattr(server, "maintenance", None)
    if controller is not None:
        controller.close()
        server.maintenance = None
    if hasattr(server, "phone_lock"):
        server.phone_stop.set()
        with server.phone_lock:
            if server.phone:
                server.phone.close()
                server.phone = None


# A branch starts with an exact copy of the parent's completed prefix. Never
# count that prefix as newly sent messages, including branches of branches.
# Identify copies by their position, not identical content or timestamps.
_ORIGINALS = """
    WITH inherited AS (
        SELECT child.id AS cid, count(h.seq) AS copied
        FROM chats child JOIN turns fork ON fork.request_id=child.parent_request_id
            AND fork.chat_id=child.parent_id
        JOIN turns h ON h.chat_id=fork.chat_id AND h.seq<=fork.seq
            AND h.status IN ('done','imported')
        GROUP BY child.id
        UNION ALL
        SELECT id,detached_prefix FROM chats WHERE parent_id IS NULL AND detached_prefix>0
    ), branch_rows AS (
        SELECT seq,copied,row_number() OVER (PARTITION BY chat_id ORDER BY seq) AS position
        FROM inherited JOIN turns ON chat_id=cid
    ), originals AS (
        SELECT t.seq,t.chat_id,t.request_id,t.created_at,t.status,
               coalesce(t.turn_provider,c.provider) AS provider
        FROM turns t JOIN chats c ON c.id=t.chat_id
        WHERE t.seq NOT IN (SELECT seq FROM branch_rows WHERE position<=copied)
    )
"""


def analytics(chat):
    """Local calendar days, with enough detail to drill down without fetching prompts."""
    with chat.lock:
        days = [dict(row) for row in chat.db.execute(_ORIGINALS + """
            SELECT date(o.created_at/1000,'unixepoch','localtime') AS day,
                   o.chat_id,o.provider,count(*) AS total,
                   sum(o.status='done') AS completed,
                   sum(o.status IN ('error','interrupted')) AS errors,
                   sum(o.status='stopped') AS stopped,
                   coalesce(nullif(u.model,''), json_extract(t.options,'$.model'), '') AS model,
                   sum(length(t.text)) AS characters, count(u.request_id) AS measured,
                   sum(u.input_tokens) AS input_tokens, sum(u.output_tokens) AS output_tokens
            FROM originals o JOIN turns t ON t.seq=o.seq
            LEFT JOIN turn_usage u ON u.request_id=o.request_id
            GROUP BY day,o.chat_id,o.provider,8 ORDER BY day
        """)]
        titles = dict(chat.db.execute("SELECT id,title FROM chats"))
    return {"days": days, "titles": titles}


def subagents(chat, cid, agent_id=None):
    """Only the requested conversation, separate from the cross-chat activity log."""
    with chat.lock:
        if not chat.db.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
            raise Problem(404, "Conversation not found.")
        # Never restore prompts or provider transcripts. Join by turn so deleted
        # chats and inherited history from a branch cannot leak other agents.
        saved = chat.db.execute("""SELECT a.* FROM turns t JOIN agent_results a ON a.request_id=t.request_id
                                   WHERE t.chat_id=? ORDER BY t.seq DESC,a.created_at LIMIT 64""", (cid,))
        by_id = {r["id"]:dict(r) for r in saved}
        active = {r[0] for r in chat.db.execute(
            "SELECT request_id FROM turns WHERE chat_id=? AND status='running'", (cid,))}
        for row in events.subagents(cid, previews=True):
            if row["status"] == "running" and row["request_id"] not in active:
                if row["id"] in by_id:
                    continue
                row["status"] = "unknown"
            by_id[row["id"]] = row
        rows = list(by_id.values())
        # Preserve spawn order within a run and put the latest run first.
        first = {}
        for row in rows:
            rid = row["request_id"]
            first[rid] = min(first.get(rid, row["created_at"]), row["created_at"])
        rows.sort(key=lambda r: (-first[r["request_id"]], r["created_at"]))
        rows = rows[:64]
        # A user-created sub-session is a regular, durable chat, never a copy of the
        # parent's transcript. Its own active request takes priority over queued work.
        sessions = chat.db.execute("""
            SELECT c.id,c.title,t.status,t.request_id,t.created_at,t.started_at,t.finished_at,
                   CASE WHEN t.status IN ('done','waiting','incomplete') THEN substr(t.reply,1,400) END AS summary
            FROM chats c JOIN turns t ON t.seq=coalesce(
                (SELECT seq FROM turns WHERE chat_id=c.id AND status IN ('queued','running') ORDER BY seq LIMIT 1),
                (SELECT seq FROM turns WHERE chat_id=c.id ORDER BY seq DESC LIMIT 1))
            WHERE c.is_subsession=1 AND c.parent_id=? ORDER BY t.seq""", (cid,))
        for s in sessions:
            status = {"interrupted": "error", "sending": "running", "steered": "running"}.get(s["status"], s["status"])
            rows.append(dict(id="session-"+s["id"], chat_id=s["id"], request_id=s["request_id"],
                             name=s["title"], status=status, created_at=s["started_at"] or s["created_at"],
                             finished_at=s["finished_at"], summary=events._agent_text(s["summary"], 300)))
        result = {"agents": rows}
        if not agent_id:
            return result
        selected = next((r for r in rows if r["id"] == agent_id and "chat_id" not in r), None)
        if not selected:
            return result
        # The original user message may be outside the loaded history page.
        # Never substitute a private delegation prompt or another chat's turn.
        parent = chat.db.execute("SELECT substr(text,1,12000) FROM turns WHERE chat_id=? AND request_id=?",
                                 (cid, selected["request_id"])).fetchone()
        if not parent:
            return result
        result["parent_text"] = parent[0]
        trace = events.agent_activity(cid, agent_id, selected["status"])
        if trace is None:
            saved = chat.db.execute("SELECT snapshot FROM agent_activity WHERE agent_id=?", (agent_id,)).fetchone()
            if saved:
                try:
                    trace = json.loads(saved[0])
                except ValueError:
                    pass
        result["activity"] = trace or {}
        return result


def processes(chat, cid):
    """Only show commands from this conversation. Stop or a lost CLI can skip the final event."""
    with chat.lock:
        if not chat.db.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
            raise Problem(404, "Conversation not found.")
        rows = events.processes(cid)
        if not rows:
            return {"processes": []}
        ids = {row["request_id"] for row in rows}
        turns = {row["request_id"]: row for row in chat.db.execute(
            """SELECT request_id,status,json_extract(options,'$.machine') AS machine FROM turns
               WHERE chat_id=? AND request_id IN (""" + ",".join("?" for _ in ids) + ")", (cid, *ids))}
        result = []
        for row in rows:
            turn = turns.get(row["request_id"])
            if not turn:
                continue
            row["machine"] = turn["machine"] or "mac"
            if row["status"] == "running" and turn["status"] != "running":
                row["status"] = "stopped" if turn["status"] == "stopped" else "unknown"
            result.append(row)
    return {"processes": sorted(result, key=lambda row: row["status"] != "running")}


def working_files(chat, cid, root):
    """Resolve relative paths in the saved execution folder, never in the current selection."""
    with chat.lock:
        if not chat.db.execute("SELECT 1 FROM chats WHERE id=? AND archived=0", (cid,)).fetchone():
            raise Problem(404, "Conversation not found.")
        rows = events.file_activity(cid)
        if not rows:
            return []
        ids = {row[0] for row in rows}
        turns = {row["request_id"]: row for row in chat.db.execute("""
            SELECT t.request_id,t.status,w.path,json_extract(t.options,'$.workspace_id') AS wid
            FROM turns t LEFT JOIN workspaces w ON w.id=json_extract(t.options,'$.workspace_id')
            WHERE t.chat_id=? AND json_extract(t.options,'$.machine')='mac' AND t.request_id IN ("""
            + ",".join("?" for _ in ids) + ")", (cid, *ids))}
    activity = []
    for rid, path, operation, status in rows:
        turn = turns.get(rid)
        if not turn or status not in ("running", "done"):
            continue
        if status == "running" and turn["status"] != "running":
            continue
        folder = providers.WORKSPACE if turn["wid"] == "default" else turn["path"]
        if folder:
            activity.append((Path(folder), path, operation, status == "running"))
    return workspace.working_files(root, activity)


def activity(chat):
    with chat.lock:
        stats = dict(chat.db.execute(_ORIGINALS + """SELECT count(*) AS total,
            coalesce(sum(t.status='done'),0) AS completed,
            coalesce(sum(t.status IN ('error','interrupted')),0) AS errors,
            coalesce(sum(t.provider='codex'),0) AS codex,
            coalesce(sum(t.provider='claude'),0) AS claude
            FROM originals t""").fetchone())
        timeline = [dict(row) for row in chat.db.execute(_ORIGINALS + """
            SELECT chat_id, request_id, status AS kind, created_at FROM originals ORDER BY created_at DESC, seq DESC LIMIT 100""")]
        tools = events.activity()
        ids = {e["chat_id"] for e in timeline + tools}
        # At most 100 turns and 150 actions. The panel only needs their titles.
        slots = ",".join("?" for _ in ids)
        titles = [dict(row) for row in chat.db.execute(
            f"SELECT id,title FROM chats WHERE id IN ({slots})", tuple(ids))] if ids else []
    labels = {"done":"Reply complete", "stopped":"Stopped", "running":"Running", "queued":"Queued",
              "error":"Error", "interrupted":"Interrupted", "incomplete":"Reply received", "waiting":"Reply received"}
    for row in timeline:
        row["label"] = labels.get(row["kind"], "Message")
    ids = {c["id"] for c in titles}
    timeline.extend(row for row in tools if row["chat_id"] in ids)
    timeline.sort(key=lambda row: row["created_at"], reverse=True)
    return dict(chats=titles, events=timeline[:150], stats=stats)


def phone_settings(server, method, body):
    """The native Mac capability is checked by core.Handler before this route."""
    if server.phone and not server.phone.status()["enabled"]:
        server.phone.close()
        server.phone = None
    if method == "POST" and body in ({"action": "check"}, {"action": "open-tailscale"}):
        if not server.capability or server.chat.closed:
            raise Problem(403, "Use Connect phone in the Mac app.")
        import mobile
        if body["action"] == "open-tailscale":
            mobile.open_tailscale()
            return {"opened": True}
        if not server.phone and not server.phone_saved.is_file():
            try:
                mobile.identity()
                state = "ready"
            except mobile.TailscaleIssue as issue:
                state = issue.state
            return dict(enabled=False, paired=False, setup=state)
    elif method == "POST":
        action = body.get("action")
        if not server.phone and server.phone_saved.is_file() and body != {"enabled": False}:
            raise Problem(409, "Reconnecting to your phone. Disable access first to pair again.")
        if body == {"action": "renew"}:
            if not server.phone:
                raise Problem(409, "Enable phone access first.")
            server.phone.renew()
        elif body == {"enabled": False} and body["enabled"] is False:
            if server.phone:
                if server.phone.status().get("mode") == "remote":
                    server.phone.local.http.access.revoke()
                server.phone.close()
                server.phone = None
            server.phone_saved.unlink(missing_ok=True)
        elif body == {"enabled": True} and body["enabled"] is True:
            if server.phone:
                raise Problem(409, "Disable phone access before changing modes.")
            from bridge import PrivatePhone
            try:
                server.phone = PrivatePhone(server)
            except Exception:
                raise Problem(503, "Cannot start private access. Check Tailscale on this Mac and port 9443.") from None
        elif body == {"action": "start-remote"}:
            if not server.capability or server.chat.closed:
                raise Problem(403, "Use Remote Sessions in the Mac app.")
            if server.phone:
                raise Problem(409, "Disable phone access before changing modes.")
            from funnel import FunnelPermission, RemotePhone
            try:
                server.phone = RemotePhone(server)
            except FunnelPermission as issue:
                return dict(enabled=False, paired=False, setup="permission", permission_url=issue.url)
            except Exception:
                raise Problem(503, "Cannot start Remote Sessions. Check Tailscale on this Mac, Funnel access and port 10000.") from None
        elif action == "approve" and set(body) == {"action", "verify"}:
            if not server.capability or not server.phone or server.phone.status().get("mode") != "remote":
                raise Problem(409, "Start Remote Sessions on the Mac first.")
            server.phone.local.http.access.approve(body["verify"])
        else:
            raise Problem(400, "Invalid phone access request.")
    if not server.phone:
        if server.phone_saved.is_file():
            return dict(enabled=True, paired=True, mode="remote", reconnecting=True, remember=True)
        return {"enabled": False, "paired": False}
    return server.phone.status()


MAX_MEDIA = 64


def _reply_image(server, body):
    """Authorize one literal reference in a completed local answer, never a folder."""
    if not getattr(server, "capability", None):
        raise Problem(403, "Open the desktop app.")
    if (not isinstance(body, dict) or set(body) != {"request_id", "source"}
            or not isinstance(body["request_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", body["request_id"])
            or not isinstance(body["source"], str) or len(body["source"]) > 2500):
        raise Problem(400, "Invalid image request.")
    chat = server.chat
    try:
        # A branch copies options. History imports can also be 'done', but have no
        # run options. Never infer the machine or folder from current chat settings.
        with chat.lock:
            row = chat.db.execute("""
                SELECT json_extract(t.options,'$.workspace_id') AS wid, w.path
                FROM turns t LEFT JOIN workspaces w ON w.id=json_extract(t.options,'$.workspace_id')
                WHERE t.request_id=? AND t.status IN ('done','waiting','incomplete') AND t.error IS NULL
                  AND json_extract(t.options,'$.machine')='mac'
                  AND instr(t.reply,?)>0""", (body["request_id"], body["source"])).fetchone()
        if row and (row["wid"] == "default" or row["path"]):
            root = providers.WORKSPACE if row["wid"] == "default" else Path(row["path"])
            return workspace.reply_image(root, body["source"], providers.WORKSPACE)
    except (OSError, ValueError):
        pass
    raise Problem(404, workspace.UNAVAILABLE)


_pdf_slots = threading.BoundedSemaphore(2)


def _pdf_page(root, path, number):
    # Reuse the same bounded, no-symlink read as every Files preview. The
    # renderer receives only bytes on stdin and never opens a user-supplied path.
    if (type(number) is not int or not 1 <= number <= 2**31 - 1
            or not isinstance(path, str) or not path.lower().endswith(".pdf")):
        raise ValueError("Invalid PDF page.")
    if not _pdf_slots.acquire(timeout=2):
        raise ValueError("The PDF reader is busy. Try again.")
    try:
        doc = workspace.get_workspace(root, "preview", path)
        if doc["kind"] != "pdf":
            raise ValueError("Invalid PDF.")
        try:
            result = subprocess.run([Path(__file__).with_name("pdf-page"), str(number)],
                                    input=base64.b64decode(doc["content"]), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}, timeout=10, check=True)
            count, _, png = result.stdout.partition(b"\n")
            if not count.isdigit() or not number <= int(count) <= 2**31 - 1 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("Could not display this PDF page. The file may be locked or damaged.") from None
        return dict(path=doc["path"], kind="pdf-page", page=number, pages=int(count),
                    mime="image/png", content=base64.b64encode(png).decode("ascii"))
    finally:
        _pdf_slots.release()


def _video_preview(server, record, path):
    try:
        with workspace.open_video(Path(record["path"]), path) as (_, mime, identity):
            token = secrets.token_hex(24)
    except OSError:
        raise Problem(404, workspace.UNAVAILABLE) from None
    with server.chat.lock:
        refs = vars(server).setdefault("media_refs", {})
        refs[token] = (record["id"], record["path"], path, identity)
        while len(refs) > MAX_MEDIA:
            refs.pop(next(iter(refs)))
    return dict(kind="video", path=path, url="/api/media/" + token, mime=mime, size=identity[2])


@contextmanager
def open_media(server, token):
    if os.name == "nt" or not getattr(server, "capability", None):
        raise Problem(403, "Open the desktop app.")
    chat = server.chat
    with chat.lock:
        ref = getattr(server, "media_refs", {}).get(token)
        if not ref or chat.closed:
            raise Problem(404, workspace.UNAVAILABLE)
        wid, root, path, identity = ref
    record = chat.workspace(wid, views=True)
    if record["path"] != root:
        raise Problem(404, workspace.UNAVAILABLE)
    try:
        with workspace.open_video(Path(root), path) as (fd, mime, current):
            if identity != current:
                raise Problem(404, workspace.UNAVAILABLE)
            yield fd, mime, current[2]
    except (ValueError, OSError):
        raise Problem(404, workspace.UNAVAILABLE) from None


def route(server, method, path, body):
    chat = server.chat
    if path == "/api/phone" and os.name == "nt":
        raise Problem(404, "Pairing is available in the Mac app.")
    if path == "/api/phone" and hasattr(server, "phone_lock"):
        with server.phone_lock:
            return phone_settings(server, method, body)
    if path == "/api/preferences" and getattr(server, "maintenance", None):
        with chat.lock, chat.db:
            row = chat.db.execute("SELECT settings FROM preferences WHERE id=1").fetchone()
            preferences = json.loads(row[0]) if row else {}
            if method == "POST":
                for key, value in body.items():
                    allowed = ((key == "welcomeSeen" and value is True) or
                               (key == "newChatProvider" and value in ("codex", "claude")) or
                               (key == "theme" and value in ("light","dark")) or
                               (key == "font" and value in ("14","15","17","20")) or
                               (key == "width" and type(value) is int and 240 <= value <= 480) or
                               (key in ("agentsWidth","toolWidth","previewWidth") and type(value) is int and
                                (value == 0 or 314 <= value <= 16384)) or
                               (key == "hiddenSidebar" and isinstance(value, list) and len(value) <= 2048 and
                                all(isinstance(item, str) and 0 < len(item) <= 4096 for item in value) and
                                len(json.dumps(value)) <= 262144) or
                               (key == "accent" and value in ("green","slate","indigo","sand")))
                    if not allowed:
                        raise Problem(400, "Invalid appearance.")
                preferences.update(body)
                chat.db.execute("INSERT OR REPLACE INTO preferences VALUES (1,?)", (json.dumps(preferences),))
        return preferences
    if method == "GET":
        if match := re.fullmatch(r"/api/processes/([a-zA-Z0-9_-]{1,100})", path):
            if not getattr(server, "capability", None):
                raise Problem(403, "Open the desktop app.")
            return processes(chat, match[1])
        if path == "/api/machines" or path.startswith("/api/machines/"):
            from core import native_provider
            if not getattr(server, "capability", None) or chat.provider is not native_provider:
                raise Problem(403, "Open the desktop app.")
            import machines
            with chat.lock:
                if not hasattr(server, "machines"):
                    server.machines = machines.Monitor(chat)
            return server.machines.read(path)
        if path == "/api/analytics":
            return analytics(chat)
        if match := re.fullmatch(r"/api/subagents/([a-zA-Z0-9_-]{1,100})(?:/(agent-[0-9a-f]{16}))?", path):
            if not getattr(server, "capability", None):
                raise Problem(403, "Open the desktop app.")
            return subagents(chat, match[1], match[2])
        if path == "/api/activity":
            return activity(chat)
        if path == "/api/loops" and getattr(server, "maintenance", None):
            return loop_status(server, server.maintenance.status())
        if match := re.fullmatch(r"/api/progress/([a-zA-Z0-9_-]{1,100})(?:/since/([0-9]{1,6})(?:/actions/([0-9]{1,20}))?)?", path):
            rid = match[1]
            with chat.lock:
                row = chat.db.execute("SELECT status, chat_id FROM turns WHERE request_id=?", (rid,)).fetchone()
                job = chat.executing.get(row["chat_id"]) if row and row["status"] == "running" else None
                started = job.started if job and job.rid == rid else None
            if not row:
                raise Problem(404, "Message not found.")
            data = events.read(rid, started=started, chat_id=row["chat_id"])
            if row["status"] not in ("running", "queued") and not data.get("tokens"):
                if tokens := chat.saved_context(rid):
                    data["tokens"] = tokens
            if job and job.rid == rid and (commands := events.command_output(row["chat_id"], rid)):
                data["commands"] = commands
            if job and job.rid == rid and job.live and data.get("plan"):
                data["can_edit_plan"] = True
            if data.get("label"):
                revision, snapshot = events.activity_snapshot(
                    row["chat_id"], include_details=True, include_facts=True, since=match[3] or "")
                if match[2] is not None:
                    data["actions_revision"] = revision
                if snapshot is None:
                    data["actions_unchanged"] = True
                    if row["status"] != "running":
                        data.pop("text", None)
                    return events.slice_text(dict(data, status=row["status"]), match[2])
                labels, timings, details, by_request = snapshot
                data["tools"] = labels.get(rid, [])
                facts = by_request.get(rid)
                if facts and len(facts) == len(data["tools"]):
                    data["tool_facts"] = facts
                if any(details.get(rid, ())):
                    data["tool_details"] = details[rid]
                if any(timings.get(rid, [])):
                    data["tool_timings"] = timings[rid]
            if row["status"] != "running":
                data.pop("text", None)
            return events.slice_text(dict(data, status=row["status"]), match[2])
    if method != "POST":
        return None
    if path == "/api/reply-image":
        return _reply_image(server, body)
    if path == "/api/outputs":
        if not getattr(server, "capability", None):
            raise Problem(403, "Open the desktop app.")
        import outputs
        return outputs.handle(chat, body)
    if path == "/api/import":
        with chat.lock:
            try:
                return import_history.import_history(chat.db, body)
            except import_history.HistoryConflict:
                raise Problem(409, "History changed since the previous import. No changes were made.") from None
            except import_history.HistoryError:
                raise Problem(400, "Invalid KESTIR history file. Use a version 1 JSON export.") from None
    if path in ("/api/working-files", "/api/explorer-status"):
        if not getattr(server, "capability", None):
            raise Problem(403, "Open the desktop app.")
        if body.keys() - {"workspace_id", "chat_id"} or not isinstance(body.get("workspace_id"), str):
            raise Problem(400, "Invalid file request.")
        root = Path(chat.workspace(body["workspace_id"], views=True)["path"])
        if path == "/api/explorer-status":
            return {"changes": workspace.explorer_status(root)}
        if not isinstance(body.get("chat_id"), str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", body["chat_id"]):
            raise Problem(400, "Invalid conversation.")
        return {"files": working_files(chat, body["chat_id"], root)}
    if path == "/api/workspace":
        if body.get("action") == "pdf-page":
            if sys.platform != "darwin" or not getattr(server, "capability", None):
                raise Problem(403, "Open the Mac app to read this PDF.")
            if set(body) != {"action", "path", "workspace_id", "page"} or not isinstance(body["workspace_id"], str):
                raise Problem(400, "Invalid PDF request.")
            root = Path(chat.workspace(body["workspace_id"], views=True)["path"])
            try:
                return _pdf_page(root, body["path"], body["page"])
            except ValueError as exc:
                raise Problem(400, str(exc)) from None
        if body.keys() - {"action","path","workspace_id"}:
            raise Problem(400, "Invalid file request.")
        record = chat.workspace(body.get("workspace_id"), views=True)
        root = Path(record["path"])
        if record["id"] == "default" and not root.exists():
            if body.get("action") == "list" and not body.get("path"):
                return {"entries": [], "path": "", "truncated": False}
            raise Problem(404, "Choose a project folder first.")
        try:
            relative = body.get("path")
            if (body.get("action") == "preview" and os.name != "nt" and isinstance(relative, str)
                    and Path(relative).suffix.lower() in workspace.VIDEO_TYPES and getattr(server, "capability", None)):
                return _video_preview(server, record, relative)
            if (body.get("action") == "preview" and not record["id"].startswith("view_")
                    and getattr(server, "capability", None)):
                from output_preview import generated_preview
                preview = generated_preview(chat, record, body.get("path"))
                if preview is not None:
                    return preview
            return workspace.get_workspace(root, body.get("action"), body.get("path",""))
        except ValueError as exc:
            raise Problem(400, str(exc)) from None
    if path == "/api/loops" and getattr(server, "maintenance", None):
        name = body.get("id")
        if not isinstance(name, str) or name not in loops.CHECKS:
            raise Problem(400, "Unknown loop.")
        if set(body) == {"id","enabled"} and isinstance(body["enabled"], bool):
            with chat.lock, chat.db:
                chat.db.execute("INSERT OR REPLACE INTO loop_settings VALUES (?,?)", (name, body["enabled"]))
            return loop_status(server, server.maintenance.configure(name, body["enabled"]))
        if set(body) == {"id","run"} and body["run"] is True:
            return loop_status(server, server.maintenance.run(name))
        raise Problem(400, "Choose Run or an on/off state.")
    return None
