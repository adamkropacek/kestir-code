"""One-off Mac transfer. Only public, read-only CLI requests, no raw messages or loose exports."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from hashlib import sha256
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

import core
import legacy_export as exp

ACTION = "session.transcript.get"


class Incomplete(Exception):
    pass


def check(value, code):
    if not value:
        raise Incomplete(code)


def digest(value):
    return sha256(value.encode()).hexdigest()


def key(row):
    return "import-" + row["agentId"] + "-" + digest("happier-" + digest(row["id"]))[:32]


def inventory():
    table = {}
    for page in exp.live_pages(True):
        for row in page["sessions"]:
            if row.get("share") is not None or row.get("isSystem"):
                continue
            check(row.get("agentId") in core.PROVIDERS and exp.ID.fullmatch(row["id"]), "unsupported")
            table[row["id"]] = row
    return list(table.values())


def page(sid, cursor):
    params = {"sessionId": sid, "direction": "before", "scope": "all", "limit": 100}
    if cursor:
        params["cursor"] = cursor
    env = {"HOME": str(Path.home()), "PATH": f"{exp.CLI.parent}:/usr/bin:/bin:/usr/sbin:/sbin",
           "LANG": "en_US.UTF-8", "NO_COLOR": "1", "DO_NOT_TRACK": "1"}
    for attempt in range(3):
        try:
            res = subprocess.run([str(exp.CLI), "session", "actions", "execute", sid, ACTION, "--input-json",
                                  json.dumps(params), "--json"], env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=100)
            check(not res.returncode and len(res.stdout) < 80_000_000, "read")
            data = exp.parse(res.stdout, "session_actions_execute")
            p = data["result"]
            check(data["actionId"] == ACTION and data["sessionId"] == sid and p.get("ok") is True
                  and p["sessionId"] == sid and type(p["hasMore"]) is bool and isinstance(p["items"], list), "response")
            return p
        except (OSError, subprocess.SubprocessError, exp.ExportError, Incomplete):
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def read(row, get=page):
    cursor, seen, pages, ids = None, set(), [], set()
    while True:
        p = get(row["id"], cursor)
        check(not p.get("diagnostics", {}).get("payloadTruncations"), "shortened")
        part = []
        for m in p["items"]:
            check(m.get("role") in ("user", "assistant") and not m.get("truncated"), "message")
            check(isinstance(m.get("text"), str) and m["text"] and type(m.get("createdAt")) is int, "content")
            check(isinstance(m.get("id"), str) and m["id"] and m["id"] not in ids, "repeated")
            ids.add(m["id"])
            part.append(m)
        pages.append(part)
        if not p["hasMore"]:
            break
        cursor = p["nextCursor"]
        check(isinstance(cursor, str) and 0 < len(cursor) <= 4096 and cursor not in seen and len(seen) < 10000, "cursor")
        seen.add(cursor)
    messages = [m for part in reversed(pages) for m in part]
    if all(type(m.get("seq")) is int for m in messages):
        messages.sort(key=lambda m: m["seq"])
    return messages, len(pages)


def database(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    file = root / "chat.sqlite3"
    check(not root.is_symlink() and root.stat().st_uid == os.getuid() and not file.is_symlink(), "owner")
    if not file.exists():
        core.Chat(root, None).close()
    check(file.is_file() and file.stat().st_uid == os.getuid()
          and not (file.stat().st_mode & 0o077) and not (root.stat().st_mode & 0o077), "private")
    db = sqlite3.connect(file.as_uri() + "?mode=rw", uri=True, timeout=15)
    db.execute("PRAGMA foreign_keys=ON")
    if "archived" not in {r[1] for r in db.execute("PRAGMA table_info(chats)")}:
        db.execute("ALTER TABLE chats ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
    db.execute("""CREATE TABLE IF NOT EXISTS transferred(
        chat_id TEXT PRIMARY KEY REFERENCES chats(id), source_updated INTEGER NOT NULL, pages INTEGER NOT NULL,
        messages INTEGER NOT NULL, fingerprint TEXT NOT NULL, stored TEXT NOT NULL)""")
    return db


def fingerprint(rows):
    h = sha256()
    for r in rows:
        h.update(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode())
        h.update(b"\n")
    return h.hexdigest()


def source_hash(items):
    return fingerprint((m["id"], m["role"], m["text"], m["createdAt"]) for m in items)


def stored(db, cid):
    return list(db.execute("""SELECT request_id,text,reply,created_at,status FROM turns
        WHERE chat_id=? AND request_id GLOB ? ORDER BY seq""", (cid, cid + "-*")))


def flatten(turns):
    for _, prompt, response, _, _ in turns:
        if prompt:
            yield ("user", prompt)
        if response:
            yield ("assistant", response)


def save(db, row, messages, pages):
    cid = key(row)
    title = row.get("title") or ""
    title = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", title).split())[:140]
    if not title:
        text = next((m["text"] for m in messages if m["role"] == "user"), "")
        title = core.initial_title(text) if text else "Conversation - " + row["agentId"]
    updated = row["updatedAt"]
    archive = int(row.get("archivedAt") is not None)
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT messages,fingerprint,stored FROM transferred WHERE chat_id=?", (cid,)).fetchone()
        base = 0
        if old:
            base = old[0]
            check(len(messages) >= base and source_hash(messages[:base]) == old[1], "source_changed")
            check(fingerprint(stored(db, cid)) == old[2], "local_changed")
            if len(messages) > base:
                check(not db.execute("SELECT 1 FROM turns WHERE chat_id=? AND request_id NOT GLOB ? LIMIT 1",
                                     (cid, cid + "-*")).fetchone(), "local_continuation")
                db.execute("UPDATE chats SET updated_at=max(updated_at,?) WHERE id=?", (updated, cid))
        else:
            db.execute("INSERT INTO chats(id,title,provider,updated_at,archived) VALUES(?,?,?,?,?)",
                       (cid, title, row["agentId"], updated, archive))
        turns = []
        for m in messages[base:]:
            if m["role"] == "assistant" and turns and turns[-1][2] is None:
                turns[-1][2] = m["text"]
                turns[-1][4] = "done"
                continue
            user = m["role"] == "user"
            turns.append([cid + "-" + digest(m["id"])[:24], m["text"] if user else "",
                          None if user else m["text"], m["createdAt"], "imported" if user else "done"])
        db.executemany("""INSERT INTO turns(request_id,text,reply,created_at,status,chat_id,digest,has_image)
                         VALUES(?,?,?,?,?,?,?,0)""",
                       [(*t, cid, bytes.fromhex(fingerprint([t]))) for t in turns])
        actual = stored(db, cid)
        check(list(flatten(actual)) == [(m["role"], m["text"]) for m in messages], "mismatch")
        db.execute("""INSERT INTO transferred VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET
            source_updated=excluded.source_updated,pages=excluded.pages,messages=excluded.messages,
            fingerprint=excluded.fingerprint,stored=excluded.stored""",
                   (cid, updated, pages, len(messages), source_hash(messages), fingerprint(actual)))


def audit(db, rows):
    counts = Counter()
    for r in rows:
        cid = key(r)
        record = db.execute("""SELECT t.messages,t.pages,t.stored,c.archived,c.provider,t.source_updated
            FROM transferred t JOIN chats c ON c.id=t.chat_id WHERE t.chat_id=?""", (cid,)).fetchone()
        if not record:
            counts["missing"] += 1
            continue
        n, pages, signature, archive, provider, updated = record
        turns = stored(db, cid)
        check(fingerprint(turns) == signature and sum(1 for _ in flatten(turns)) == n, "verify")
        check(provider == r["agentId"], "provider")
        counts["checked"] += 1
        counts["archived"] += archive
        counts["messages"] += n
        counts["pages"] += pages
        counts["empty"] += int(n == 0)
        counts["over250"] += int(n > 250)
        counts["max_messages"] = max(n, counts["max_messages"])
        counts["changed_since_snapshot"] += int(r["updatedAt"] != updated)
    check(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "sqlite")
    check(not db.execute("PRAGMA foreign_key_check").fetchone(), "references")
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    rows = sorted(inventory(), key=lambda r: r["updatedAt"])
    print("inventory", len(rows), sum(r.get("archivedAt") is not None for r in rows), flush=True)
    if not args.apply:
        with closing(sqlite3.connect((core.STATE / "chat.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            print(dict(audit(db, rows)))
        return
    with closing(database(core.STATE)) as db:
        prior = dict(db.execute("SELECT chat_id,source_updated FROM transferred"))
        todo = [r for r in rows if key(r) not in prior or (args.refresh and prior[key(r)] != r["updatedAt"])]
        counts = Counter()
        print("selected", len(todo), flush=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {pool.submit(read, row): row for row in todo}
            for i, job in enumerate(as_completed(tuple(jobs)), 1):
                row = jobs.pop(job)
                try:
                    items, pages = job.result()
                    save(db, row, items, pages)
                    counts["saved"] += 1
                    counts["messages"] += len(items)
                    counts["pages"] += pages
                except Exception as e:
                    code = str(e) if isinstance(e, Incomplete) else type(e).__name__
                    counts["error_" + code] += 1
                if i < 4 or i % 10 == 0 or i == len(todo):
                    print(i, dict(counts), flush=True)
        result = audit(db, rows)
        print("verified", dict(result), flush=True)
        return int(bool(result["missing"] or result["changed_since_snapshot"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print("Transfer failed", str(exc) if isinstance(exc, Incomplete) else type(exc).__name__)
        raise SystemExit(1)
