"""Desktop-created files. Only relative names, metadata and checksums live in SQLite."""
from contextlib import contextmanager, suppress
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import sys
import unicodedata

import core
import workspace


FOLDER = "Outputs"
MAX_TITLE, MAX_CONTENT, MAX_LIST = 120, 200_000, 200
_FIELDS = "id,kind,title,path,workspace_id,created_at"
_SCOPE = {"action", "chat_id", "draft_id", "workspace_id"}
_CREATE = {"kind", "title", "content", "request_id"}
# A deleted name may be reused by another chat. Never show that file as the old one.
_CURRENT = """NOT EXISTS (SELECT 1 FROM outputs n WHERE n.workspace_id=o.workspace_id
                          AND n.path=o.path AND n.rowid>o.rowid)"""


def initialize(db):
    # A draft has no row in chats. Its slot is promoted in the first message transaction.
    db.execute("""CREATE TABLE IF NOT EXISTS outputs(
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
        kind TEXT NOT NULL, title TEXT NOT NULL, path TEXT NOT NULL, created_at INTEGER NOT NULL,
        content_hash BLOB NOT NULL, file_hash BLOB NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS outputs_by_chat ON outputs(chat_id,workspace_id,created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS outputs_by_file ON outputs(workspace_id,path)")


def promote(db, did, cid):
    if not did or did.startswith("~new:"):
        db.execute("UPDATE outputs SET chat_id=? WHERE chat_id=?", (cid, did))


def forget_chat(db, cid):
    # A replacement at a reused path must never become the earlier chat's file.
    # Keep only a non-addressable marker for that path if a previous owner exists.
    db.execute(f"""UPDATE outputs AS o SET chat_id='~removed',id=hex(randomblob(16)),kind='',title='',
                   created_at=0,content_hash=X'',file_hash=X'' WHERE chat_id=? AND {_CURRENT}
                   AND EXISTS (SELECT 1 FROM outputs old WHERE old.workspace_id=o.workspace_id
                     AND old.path=o.path AND old.chat_id<>? AND old.rowid<o.rowid)""", (cid, cid))
    db.execute("DELETE FROM outputs WHERE chat_id=?", (cid,))


def matches(chat, workspace_id, path, data):
    """Authorize a generated-file preview only for the exact bytes that were read."""
    if (not isinstance(workspace_id, str) or not isinstance(path, str) or not isinstance(data, bytes)
            or not path.startswith(FOLDER + "/") or len(data) > workspace.MAX_BINARY):
        return False
    with chat.lock:
        row = chat.db.execute("""SELECT file_hash FROM outputs WHERE workspace_id=? AND path=?
                                 ORDER BY rowid DESC LIMIT 1""", (workspace_id, path)).fetchone()
    return row is not None and row[0] == hashlib.sha256(data).digest()


def _validate(body):
    from output_formats import EXTENSIONS
    from pc import valid_path  # Pure lexical check for Windows device names and streams.
    kind, title, content = body.get("kind"), body.get("title"), body.get("content")
    if not isinstance(kind, str) or kind not in EXTENSIONS:
        raise core.Problem(400, "Choose an output type.")
    if not isinstance(title, str) or not 1 <= len(title) <= MAX_TITLE or not workspace._allowed(title):
        raise core.Problem(400, "Choose a non-sensitive title of 1 to 120 characters.")
    title = unicodedata.normalize("NFC", title.strip())
    suffix = EXTENSIONS[kind]
    stem = title[:-len(suffix)] if title.lower().endswith(suffix) else title
    if (not stem or stem.endswith((".", " ")) or "/" in stem or "\\" in stem
            or not workspace._allowed(stem + suffix) or not valid_path("C:\\Outputs\\" + stem + suffix)):
        raise core.Problem(400, "Choose a file name without reserved words or path characters.")
    if len(stem.encode()) > 240:  # Leave room for a numbered suffix and extension.
        raise core.Problem(400, "Choose a shorter file name.")
    if not isinstance(content, str) or len(content) > MAX_CONTENT or "\0" in content:
        raise core.Problem(400, "Enter up to 200,000 characters.")
    try:
        digest = hashlib.sha256(content.encode()).digest()
    except UnicodeError:
        raise core.Problem(400, "Invalid text.") from None
    return core.identifier(body.get("request_id")), kind, title, stem, suffix, digest


@contextmanager
def _folder(root, default, create):
    """Pin each directory. Never resolve a replaced parent or Outputs link on a write."""
    if not root.is_absolute() or not root.name or ".." in root.parts:
        raise ValueError(workspace.INVALID)
    if os.name == "nt":
        import win_provider
        from windows import files
        if default and create:
            with files.walk(root.parent, [], True):
                win_provider.secure_workspace(root, root.parent)
        with files.walk(root, [], True):
            if create:
                with suppress(FileExistsError):
                    os.mkdir(root / FOLDER)
            else:
                os.lstat(root / FOLDER)
            with files.walk(root, [FOLDER], True) as folder:
                yield folder
        return

    # Darwin's system aliases may occur in temporary default workspaces.
    if sys.platform == "darwin" and root.parts[1] in ("tmp", "var"):
        root = Path("/private", *root.parts[1:])
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(root.anchor, flags)
    try:
        for index, name in enumerate((*root.parts[1:], FOLDER), 1):
            try:
                child = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create or not (default or index == len(root.parts)):
                    raise
                with suppress(FileExistsError):
                    os.mkdir(name, 0o700, dir_fd=fd)
                child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if (getattr(info, "st_flags", 0) & workspace.DATALESS
                    or default and index == len(root.parts) - 1 and info.st_uid != os.getuid()
                    or index == len(root.parts) and not workspace._shown(info)):
                raise ValueError(workspace.UNAVAILABLE)
        yield fd
    finally:
        os.close(fd)


def _target(folder, name):
    if os.name == "nt":
        import win_provider
        target = folder / name
        if not win_provider.valid_path(target):
            raise ValueError(workspace.INVALID)
        return target, None
    return name, folder


def _present(folder, path):
    prefix, _, name = path.partition("/")
    if prefix != FOLDER or "/" in name or "\\" in name or not workspace._allowed(name):
        return False
    try:
        target, directory = _target(folder, name)
        info = os.stat(target, dir_fd=directory, follow_symlinks=False)
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and workspace._shown(info)
                and not getattr(info, "st_flags", 0) & workspace.DATALESS)
    except (OSError, ValueError):
        return False


@contextmanager
def _save(folder, stem, suffix, data):
    # O_EXCL is the authority on collisions, including existing links and case variants.
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    for number in range(1, 1001):
        name = stem + ("" if number == 1 else f" ({number})") + suffix
        target, directory = _target(folder, name)
        try:
            fd = os.open(target, flags, 0o600, dir_fd=directory)
        except FileExistsError:
            continue
        break
    else:
        raise core.Problem(409, "Choose a different file name.")
    original = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if not os.path.samestat(original, os.stat(target, dir_fd=directory, follow_symlinks=False)):
            raise ValueError(workspace.UNAVAILABLE)
        yield FOLDER + "/" + name
    except BaseException:
        # A failed write or failed SQLite commit must not leave a partial output.
        with suppress(OSError):
            if os.path.samestat(original, os.stat(target, dir_fd=directory, follow_symlinks=False)):
                os.unlink(target, dir_fd=directory)
        raise


def _handle(chat, body, slot, wid, create):
    db = chat.db
    if chat.closed:
        raise core.Problem(503, "The local server is shutting down.")
    if body["chat_id"] is not None:
        row = db.execute("SELECT workspace_id FROM chats WHERE id=?", (slot,)).fetchone()
        if not row:
            raise core.Problem(404, "Conversation not found.")
        if row[0] != wid:
            raise core.Problem(409, "The conversation's workspace has changed. Reopen Outputs.")
    root = Path(chat.workspace(wid)["path"])
    if not create:
        rows = db.execute(f"""SELECT {_FIELDS} FROM outputs o WHERE chat_id=? AND workspace_id=? AND {_CURRENT}
            ORDER BY created_at DESC,rowid DESC LIMIT ?""", (slot, wid, MAX_LIST)).fetchall()
        if not rows:
            return {"outputs": []}
        with _folder(root, wid == "default", False) as folder:
            return {"outputs": [dict(row) for row in rows if _present(folder, row["path"])]}

    rid, kind, title, stem, suffix, digest = _validate(body)
    prior = db.execute(f"""SELECT {_FIELDS},chat_id,content_hash,{_CURRENT} AS current
                           FROM outputs o WHERE id=?""", (rid,)).fetchone()
    if prior:
        if ((prior["chat_id"], prior["workspace_id"], prior["kind"], prior["title"], prior["content_hash"])
                != (slot, wid, kind, title, digest)):
            raise core.Problem(409, "This request ID already belongs to a different output.")
        with _folder(root, wid == "default", False) as folder:
            if not prior["current"] or not _present(folder, prior["path"]):
                raise core.Problem(409, "This output is no longer available.")
        return {"output": {key: prior[key] for key in _FIELDS.split(",")}}

    from output_formats import render
    try:
        data = render(kind, title, body["content"])
    except ValueError as exc:
        raise core.Problem(400, str(exc)) from None
    if len(data) > workspace.MAX_BINARY:
        raise core.Problem(413, "This output is too large. Shorten its contents.")
    with _folder(root, wid == "default", True) as folder, _save(folder, stem, suffix, data) as path:
        result = dict(id=rid, kind=kind, title=title, path=path, workspace_id=wid, created_at=core.now())
        with db:
            db.execute(f"""INSERT INTO outputs({_FIELDS},chat_id,content_hash,file_hash)
                        VALUES (:id,:kind,:title,:path,:workspace_id,:created_at,:slot,:digest,:file_hash)""",
                       dict(result, slot=slot, digest=digest, file_hash=hashlib.sha256(data).digest()))
    return {"output": result}


def handle(chat, body):
    if not isinstance(body, dict) or body.get("action") not in ("list", "create") or "chat_id" not in body:
        raise core.Problem(400, "Invalid output request.")
    create = body["action"] == "create"
    if body.keys() - _SCOPE - (_CREATE if create else set()):
        raise core.Problem(400, "Unknown output field.")
    slot = core.draft_key(body)
    wid = core.identifier(body.get("workspace_id"))
    if wid.startswith("view_"):
        raise core.Problem(403, "Choose a workspace in the native folder picker.")
    try:
        with chat.lock:
            return _handle(chat, body, slot, wid, create)
    except FileNotFoundError:
        if not create:
            return {"outputs": []}
        raise core.Problem(409, "The output folder is unavailable.") from None
    except (ValueError, OSError, sqlite3.Error):
        raise core.Problem(409, "Check access to the workspace and its Outputs folder.") from None
