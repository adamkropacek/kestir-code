"""Offline, additive import of exported plaintext conversations. Format: HISTORY.md."""

import argparse
import hashlib
import json
import os
if os.name == "nt":
    from windows import storage
else:
    import fcntl
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

VERSION = 1
PROVIDERS = ("codex", "claude")
MAX_CHATS = 500
MAX_MESSAGES = 10_000  # Whole payload. Larger histories go in several files.
MAX_BYTES = 32 * 1024 * 1024  # UTF-8 size of all texts and replies.
MAX_FILE = 3 * MAX_BYTES  # JSON escapes can triple the size.
MAX_TITLE = 200
MAX_TEXT = 32_000  # Same limits as a message sent through core.py.
MAX_REPLY = 1_000_000
OLDEST, NEWEST = 946_684_800_000, 4_102_444_800_000  # 2000 to 2100; catches seconds and microseconds.


class HistoryError(ValueError):
    """Refused import. The message names a position, never conversation content."""


class HistoryConflict(HistoryError):
    """The same source conversation is already stored with different content."""


def _fields(value, names, where):
    if not isinstance(value, dict) or value.keys() != names:
        raise HistoryError(f"{where}: expected an object with exactly these fields: {', '.join(sorted(names))}.")


def _items(value, limit, where):
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise HistoryError(f"{where}: expected a list with 1 to {limit} entries.")


def _size(value, where):
    try:
        if isinstance(value, str) and value.strip() and "\0" not in value:
            return len(value.encode())
    except UnicodeEncodeError:
        pass
    raise HistoryError(f"{where}: expected nonempty text.")


def _prepare(payload):
    """Validate everything and build the rows before the database is touched."""
    _fields(payload, {"version", "chats"}, "File")
    if type(payload["version"]) is not int or payload["version"] != VERSION:
        raise HistoryError(f"File: only supported version is {VERSION}.")
    _items(payload["chats"], MAX_CHATS, "File, chats")
    chats, seen, count, total = [], set(), 0, 0
    for number, chat in enumerate(payload["chats"], 1):
        where = f"Chat {number}"
        _fields(chat, {"id", "title", "provider", "messages"}, where)
        source, title, provider, messages = chat["id"], chat["title"], chat["provider"], chat["messages"]
        if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", source):
            raise HistoryError(f"{where}, id: invalid identifier.")
        if provider not in PROVIDERS:
            raise HistoryError(f"{where}, provider: expected codex or claude.")
        _size(title, f"{where}, title")
        if len(title) > MAX_TITLE or re.search(r"[\x00-\x1f\x7f]", title):
            raise HistoryError(f"{where}, title: expected one line of up to {MAX_TITLE} characters.")
        if (provider, source) in seen:
            raise HistoryError(f"{where}, id: duplicate ID in this file.")
        seen.add((provider, source))
        _items(messages, MAX_MESSAGES, f"{where}, messages")
        count += len(messages)
        if count > MAX_MESSAGES:
            raise HistoryError(f"File: more than {MAX_MESSAGES} messages. Split this file.")
        for position, message in enumerate(messages, 1):
            spot = f"{where}, message {position}"
            _fields(message, {"text", "reply", "created_at"}, spot)
            text, reply, stamp = message["text"], message["reply"], message["created_at"]
            total += _size(text, f"{spot}, text")
            if len(text) > MAX_TEXT:
                raise HistoryError(f"{spot}, text: more than {MAX_TEXT} characters.")
            if reply is not None:
                size = _size(reply, f"{spot}, reply")
                if size > MAX_REPLY:
                    raise HistoryError(f"{spot}, reply: more than {MAX_REPLY} bytes.")
                total += size
            if type(stamp) is not int or not OLDEST <= stamp < NEWEST:
                raise HistoryError(f"{spot}, created_at: expected a timestamp in milliseconds.")
            if total > MAX_BYTES:
                raise HistoryError(f"File: more than {MAX_BYTES} bytes of text. Split this file.")
        chats.append(_rows(source, title, provider, messages))
    return chats


def _rows(source, title, provider, messages):
    cid = f"import-{provider}-{hashlib.sha256(source.encode()).hexdigest()[:32]}"
    content = [VERSION, provider, source, title, [[m["text"], m["reply"], m["created_at"]] for m in messages]]
    whole = hashlib.sha256(json.dumps(content).encode()).digest()
    turns = []
    for index, message in enumerate(messages):
        rid = f"{cid}-{index}"
        # The digest covers the whole source conversation, so a later local rename is not a conflict.
        digest = hashlib.sha256(whole + rid.encode()).digest()
        status = "interrupted" if message["reply"] is None else "done"
        turns.append((rid, cid, digest, message["text"], 0, message["created_at"], status, message["reply"]))
    return (cid, title, provider, max(m["created_at"] for m in messages)), turns


def _store(cursor, number, chat, turns):
    cid = chat[0]
    if cursor.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
        # Turns added locally after the import have other ids and are left alone.
        stored = [(rid, bytes(digest)) for rid, digest in cursor.execute(
            "SELECT request_id,digest FROM turns WHERE chat_id=? ORDER BY seq", (cid,)) if rid.startswith(cid + "-")]
        if stored != [(turn[0], turn[2]) for turn in turns]:
            raise HistoryConflict(f"Chat {number}: already saved with different content. Nothing was imported.")
        return False
    for turn in turns:
        if cursor.execute("SELECT 1 FROM turns WHERE request_id=?", turn[:1]).fetchone():
            raise HistoryConflict(f"Chat {number}: message ID belongs to another chat. Nothing was imported.")
    cursor.execute("INSERT INTO chats(id,title,provider,updated_at) VALUES (?,?,?,?)", chat)
    cursor.executemany("""INSERT INTO turns(request_id,chat_id,digest,text,has_image,created_at,status,reply)
                          VALUES (?,?,?,?,?,?,?,?)""", turns)
    return True


def import_history(db: sqlite3.Connection, payload: dict) -> dict:
    """Add conversations in one transaction: all of them, or none.

    Inside a running server, hold Chat.lock around the call.
    """
    chats = _prepare(payload)
    if db.in_transaction:
        raise HistoryError("Finish the current database transaction before importing.")
    cursor = db.cursor()
    cursor.row_factory = None
    cursor.execute("BEGIN IMMEDIATE")
    try:
        added = [_store(cursor, number, *chat) for number, chat in enumerate(chats, 1)]
        cursor.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            cursor.execute("ROLLBACK")
        raise
    return {"imported": sum(added), "skipped": len(added) - sum(added)}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise HistoryError("File: duplicate field.")
    return result


def read_payload(path):
    if not path.is_file():
        raise HistoryError("Export file not found.")
    with path.open("rb") as file:
        raw = file.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise HistoryError(f"File: more than {MAX_FILE} bytes. Split this file.")
    try:
        return json.loads(raw.decode(), object_pairs_hook=_unique)
    except HistoryError:
        raise
    except (ValueError, RecursionError):
        raise HistoryError("File: invalid UTF-8 JSON.") from None


def migrate(path, root):
    """Import a file into the database of a stopped app. Never creates a database."""
    payload = read_payload(path)
    target = root / "chat.sqlite3"
    if (root.is_symlink() or target.is_symlink() or not target.is_file()
            or (os.name != "nt" and target.stat().st_uid != os.getuid())):
        raise HistoryError("No local chat.sqlite3 found. Launch the app once before importing.")
    if os.name == "nt":
        storage.prepare(root)
    with (root / "instance.lock").open("a+b") as guard:
        try:
            if os.name == "nt":
                storage.lock(guard)
            else:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HistoryError("The app is running. Quit it and retry the import.") from None
        with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=rw", uri=True)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            return import_history(db, payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import chat history into the local KESTIR CODE database offline.")
    parser.add_argument("export", type=Path, help="JSON file as described in HISTORY.md")
    parser.add_argument("state_dir", type=Path, help="directory containing chat.sqlite3")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(migrate(args.export, args.state_dir)))
    except (HistoryError, OSError, sqlite3.Error) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
