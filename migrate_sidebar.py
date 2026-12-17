"""One-time sidebar transfer from the original Mac app. Reads only user organization and draft records.
Never opens provider profiles, a credentials store, browser cookies, or foreign workspaces.
Run explicitly from the source directory. No routine startup dependency on the old client.
"""
import argparse
from collections import Counter
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3

import core
from migrate_sessions import check, digest, key, Incomplete


def unpack(data):
    if isinstance(data, bytes):
        data = data.decode("utf-16-le" if data[1:2] == b"\0" else "utf-8")
    return json.loads(data)


def record_file(root, name):
    files = list(root.rglob(name))
    check(len(files) == 1, "ambiguous_store")
    path = files[0]
    check(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
          and path.stat().st_uid == os.getuid(), "source_path")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def read_source(root):
    with closing(record_file(root, "localstorage.sqlite3")) as db:
        def read(name):
            item = db.execute("SELECT value FROM ItemTable WHERE key=?", ("mmkv.default\\" + name,)).fetchone()
            check(item and len(item[0]) < 8 * 1024 * 1024, "missing_preferences")
            return unpack(item[0])
        scope = read("active-account-settings-scope")
        server, account = scope["serverId"], scope["accountId"]
        check(all(isinstance(x, str) and 0 < len(x) < 201 and x.isascii() for x in (server, account)), "scope")
        suffix = server + ":" + account
        org = read("session-organization-warm-cache-v2:" + suffix)
        catalogue = read("session-list-warm-cache-v1:" + suffix)
        check(org["schemaVersion"] == 1 and isinstance(catalogue, dict), "schema")
    scoped = f"{len(server)}:{server}{len(account)}:{account}"
    with closing(record_file(root, "IndexedDB.sqlite3")) as db:
        database = db.execute("SELECT value FROM IDBDatabaseInfo WHERE key='DatabaseName'").fetchone()
        check(database and database[0].decode("utf-16-le") == "happier-local-records", "wrong_database")
        needle = ("session-drafts-repository-v1:" + scoped).encode("utf-16-le")
        rows = db.execute("""SELECT value FROM Records WHERE objectStoreID=(SELECT id FROM ObjectStoreInfo
            WHERE name='records') AND length(cast(key as blob))=? AND instr(cast(key as blob),?)=7""",
                          (len(needle) + 6, needle)).fetchall()
        check(len(rows) == 1, "missing_draft_scope")
        b = rows[0][0]
        check(9 <= len(b) < 16*1024*1024 and b[4] == 16, "draft_string")
        size = int.from_bytes(b[5:9], "little")
        narrow = bool(size & (1 << 31))
        check((size & 0x7fffffff) * (1 if narrow else 2) == len(b)-9, "draft_size")
        draft_data = json.loads(b[9:].decode("latin-1" if narrow else "utf-16-le"))
        check(draft_data["v"] in (1, 2), "draft_schema")
        return org, catalogue, draft_data["replicas"]


def folder(path):
    if not isinstance(path, str):
        return ""
    name = re.split(r"[/\\]", path.strip().rstrip("/\\"))[-1]
    return " ".join(name.split())[:72] if name not in (".", "..", "~") else ""


def original_machine(row):
    # Store only a category for a historical badge. Never select a remote runtime from an import.
    host = row.get("host")
    host = host.strip().lower().partition(".")[0] if isinstance(host, str) else ""
    if re.search(r"\b(?:vps\d*|cloud|server\d*)\b",host):
        return "cloud"
    if re.search(r"\b(?:desktop|pc)\b",host):
        return "pc"
    if "macbook" in host or host.startswith("mac-") or str(row.get("homeDir","")).startswith("/Users/"):
        return "mac"
    return None


def migrate_hosts(db, catalogue, apply=False):
    chats = dict(db.execute("SELECT c.id,c.provider FROM chats c JOIN transferred t ON t.chat_id=c.id WHERE c.source_seen IS NOT NULL"))
    found = []
    for sid, row in catalogue.items():
        check(sid == row["sessionId"], "catalogue")
        kind = original_machine(row)
        if not kind:
            continue
        for provider in core.PROVIDERS:
            cid = key({"agentId":provider, "id":sid})
            if cid in chats:
                found.append((kind,cid))
    if apply:
        with db:
            db.execute("BEGIN IMMEDIATE")
            check(not db.execute("SELECT 1 FROM turns WHERE status IN ('queued','running')").fetchone(), "busy")
            if "source_machine" not in {r[1] for r in db.execute("PRAGMA table_info(chats)")}:
                db.execute("ALTER TABLE chats ADD COLUMN source_machine TEXT")
            db.executemany("""UPDATE chats SET source_machine=? WHERE id=? AND source_machine IS NULL
                              AND source_seen IS NOT NULL AND NOT EXISTS
                              (SELECT 1 FROM turns WHERE chat_id=chats.id AND options!='{}')""", found)
            check(db.execute("PRAGMA quick_check").fetchone()[0]=="ok","integrity")
    return dict(Counter(kind for kind,_ in found))


def prepare(db, org, catalogue, replicas):
    local = dict(db.execute("SELECT c.id,c.provider FROM chats c JOIN transferred t ON t.chat_id=c.id"))
    def resolve(sid):
        check(isinstance(sid, str) and bool(sid), "missing_id")
        matches = [k for agent in core.PROVIDERS if (k:=key({"agentId":agent,"id":sid})) in local]
        check(len(matches) <= 1, "ambiguous_chat")
        return matches[0] if matches else None

    stats, pins, drafts, metadata = Counter(), [], [], []
    ordering = {r["itemKey"]: r["sortKey"] for r in org.get("orderEntries", ())
                if r.get("scopeKind") == "pinned" and r.get("itemKind") == "session"}
    def order(pin):
        sid = pin["sessionId"]
        return (sid not in ordering, ordering.get(sid) or "", pin.get("sortKey") is None,
                pin.get("sortKey") or "", pin["pinnedAt"], sid)
    for pin in sorted(org["pins"], key=order):
        cid = resolve(pin["sessionId"])
        if cid and cid not in pins:
            pins.append(cid)
        elif not cid:
            stats["unmatched_pins"] += 1
    stats["pins"] = len(pins)
    stamp = core.now()
    for sid, row in catalogue.items():
        check(sid == row["sessionId"], "catalogue")
        cid = resolve(sid)
        if not cid:
            stats["missing_chats"] += 1
            continue
        seen = row.get("meaningfulActivityAt") or row.get("createdAt") or row.get("updatedAt")
        if type(seen) is not int or not 0 < seen <= stamp + 60000:
            seen = None
        metadata.append((seen, stamp if row.get("active") is True else None, folder(row.get("path")), cid))
    stats["ordered_chats"] = len(metadata)
    for replica in replicas.values():
        doc, addr = replica.get("localRawDocument"), replica["address"]
        if not replica.get("materialized") or not doc:
            continue
        text = doc["composer"]["text"]["value"]
        if not isinstance(text, str) or len(text) > 32000 or replica.get("status") == "conflict":
            stats["skipped_drafts"] += 1
            continue
        if doc["composer"].get("attachments", {}).get("value"):
            stats["attachments_not_imported"] += 1
        if addr["kind"] == "newSession" and doc["target"]["kind"] == "newSession":
            author = doc["target"]["authoring"]
            model = author["agentId"]["value"]
            if model not in core.PROVIDERS:
                stats["skipped_drafts"] += 1
                continue
            slot = "~new:import-" + digest(addr["draftId"])[:32]
            label = folder(author.get("directory", {}).get("value")) or "Untitled draft"
            stats["new_drafts"] += 1
        elif addr["kind"] == "session" and text.strip():
            slot = resolve(addr["sessionId"])
            if not slot:
                stats["skipped_drafts"] += 1
                continue
            model, label = local[slot], ""
            stats["chat_drafts"] += 1
        else:
            continue
        check(type(replica["updatedAt"]) is int and replica["updatedAt"] > 0, "timestamp")
        drafts.append((slot,text,model,replica["updatedAt"],label))
    return stats, pins, metadata, drafts


def transfer(db, source, apply=False):
    stats,pins,metadata,drafts=prepare(db,*source)
    if not apply:
        return dict(stats)
    check(not any(stats[k] for k in ("skipped_drafts","unmatched_pins","missing_chats")), "incomplete_mapping")
    check(metadata and not db.execute("SELECT 1 FROM turns WHERE status IN ('queued','running')").fetchone(), "busy")
    db.execute("PRAGMA foreign_keys=ON")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS sidebar_import (version INTEGER PRIMARY KEY, applied INTEGER NOT NULL)")
        if db.execute("SELECT 1 FROM sidebar_import WHERE version=1").fetchone():
            return {"already_imported": True}
        columns={r[1] for r in db.execute("PRAGMA table_info(chats)")}
        for name in ("pin_rank","source_seen","source_active","source_project"):
            if name not in columns:
                db.execute(f"ALTER TABLE chats ADD COLUMN {name} {core.COLUMNS[name]}")
        db.execute("""CREATE TABLE IF NOT EXISTS draft_labels (
            chat_id TEXT PRIMARY KEY REFERENCES drafts(chat_id) ON DELETE CASCADE,label TEXT NOT NULL)""")
        db.executemany("""UPDATE chats SET source_seen=?,source_active=?,source_project=? WHERE id=?
            AND NOT EXISTS(SELECT 1 FROM turns WHERE chat_id=chats.id AND request_id NOT GLOB chats.id||'-*')""",metadata)
        for i,cid in enumerate(pins):
            db.execute("UPDATE chats SET pinned=1,pin_rank=? WHERE id=? AND pinned=0",(i,cid))
        for slot,text,model,at,label in drafts:
            added = db.execute("""INSERT OR IGNORE INTO drafts(chat_id,text,provider,request_id,updated_at)
                                VALUES(?,?,?,NULL,?)""",(slot,text,model,at)).rowcount
            if not added:
                stats["existing_kept"] += 1
            elif label:
                db.execute("INSERT INTO draft_labels VALUES(?,?)",(slot,label))
        db.execute("INSERT INTO sidebar_import VALUES(1,?)",(core.now(),))
        check(not db.execute("PRAGMA foreign_key_check").fetchone(), "references")
        check(db.execute("PRAGMA quick_check").fetchone()[0]=="ok","integrity")
    return dict(stats)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--hosts-only", action="store_true")
    args=parser.parse_args()
    root=core.STATE
    file=root/"chat.sqlite3"
    check(not root.is_symlink() and file.is_file() and file.stat().st_uid==os.getuid()
          and not file.is_symlink() and not (file.stat().st_mode & 0o077), "private")
    source=read_source(Path.home()/"Library/WebKit/local.agentdesk.client")
    if not args.apply:
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as db:
            print(migrate_hosts(db,source[1]) if args.hosts_only else transfer(db,source))
        return
    with (root/"instance.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(file.as_uri()+"?mode=rw",uri=True)) as db:
            print(migrate_hosts(db,source[1],True) if args.hosts_only else transfer(db,source,True))


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("Sidebar transfer stopped",str(exc) if isinstance(exc,Incomplete) else type(exc).__name__)
        raise SystemExit(1)
