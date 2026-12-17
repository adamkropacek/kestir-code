"""One-shot converter from the public 0.2.27 CLI JSON into HISTORY.md v1.

This helper is isolated from the app. No provider, database or credentials are opened.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import import_history as target


CLI = Path.home() / ".local/node/bin/happier"
LIMIT = 250
UI_MAX = 8 * 1024 * 1024
UI_BATCH = UI_MAX - 128 * 1024  # reserve room for parser/reserialization differences
ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,199}")
KEEP_AGENT = {"text", "codex", "acp", "output"}


class ExportError(Exception):
    """Fixed diagnostics only. Never include a path, session ID, stdout, or user content."""


def parse(raw, kind):
    try:
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=target._unique)
        if (isinstance(envelope, dict) and type(envelope.get("v")) is int and envelope["v"] == 1
                and envelope.get("kind") == kind and envelope.get("ok") is True
                and isinstance(envelope.get("data"), dict)):
            return envelope["data"]
    except (ValueError, RecursionError):
        pass
    raise ExportError("Unsupported or unsuccessful CLI JSON response.")


def read_cli(*args):
    # Fixed binary and public list/history operations. No input, login or session configuration.
    env = {"HOME": str(Path.home()), "PATH": f"{CLI.parent}:/usr/bin:/bin:/usr/sbin:/sbin",
           "LANG": "en_US.UTF-8", "NO_COLOR": "1", "DO_NOT_TRACK": "1"}
    try:
        result = subprocess.run([str(CLI), "session", *args, "--json"], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ExportError("The installed CLI could not complete its read-only request.") from None
    if result.returncode or len(result.stdout) > target.MAX_FILE:
        raise ExportError("The installed CLI did not return a usable response.")
    return parse(result.stdout, "session_" + args[0])


def offline(path, kind):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > target.MAX_FILE:
        raise ExportError("Expected a regular JSON file within the size limit.")
    return parse(path.read_bytes(), kind)


def live_pages(include_archived):
    for flags in ([[], ["--archived"]] if include_archived else [[]]):
        seen, cursor = set(), []
        while True:
            page = read_cli("list", "--limit", "200", *flags, *cursor)
            yield page
            if page.get("hasNext") is False:
                break
            value = page.get("nextCursor")
            if (not isinstance(value, str) or not value or value.startswith("-") or "\0" in value
                    or len(value) > 4096 or value in seen or len(seen) >= 1000):
                raise ExportError("The CLI returned an invalid or repeated list cursor.")
            seen.add(value)
            cursor = ["--cursor", value]


def read_sources(args, report):
    if args.read_cli:
        pages = list(live_pages(args.include_archived))

        def get_session(sid):
            return read_cli("history", sid, "--limit", str(LIMIT), "--format", "compact")
    else:
        folder = args.offline
        if folder.is_symlink() or not folder.is_dir():
            raise ExportError("Select an offline export folder.")
        pages = [offline(path, "session_list") for path in sorted(folder.glob("list*.json"))]
        if not pages:
            raise ExportError("No list*.json CLI export found.")
        if pages[-1].get("hasNext") is not False:
            report["open_list_cursor"] += 1
        files = {}
        for path in sorted(folder.glob("history*.json")):
            data = offline(path, "session_history")
            sid = data.get("sessionId")
            if not isinstance(sid, str) or not ID.fullmatch(sid) or sid in files:
                raise ExportError("Invalid or duplicate history in the offline folder.")
            files[sid] = path

        def get_session(sid):
            if sid not in files:
                raise ExportError("Missing offline transcript.")
            return offline(files[sid], "session_history")

    sessions = {}
    for page in pages:
        if not isinstance(page.get("sessions"), list) or type(page.get("hasNext")) is not bool:
            raise ExportError("Invalid session list.")
        for row in page["sessions"]:
            if not isinstance(row, dict):
                raise ExportError("Invalid session entry.")
            sid = row.get("id")
            if not isinstance(sid, str) or not ID.fullmatch(sid):
                report["invalid_session_id"] += 1
            elif row.get("isSystem") or row.get("share") is not None:
                report["shared_or_system"] += 1
            elif row.get("agentId") not in target.PROVIDERS:
                report["unsupported_provider"] += 1
            elif sid in sessions:
                report["duplicate_sessions"] += 1
            else:
                sessions[sid] = row
    if args.offline:
        report["unmatched_history_files"] += len(files.keys() - sessions.keys())
    return sessions, get_session


def convert(row, history, report):
    sid, messages = row["id"], history.get("messages")
    if (history.get("sessionId") != sid or history.get("format") != "compact"
            or not isinstance(messages, list) or len(messages) > LIMIT):
        raise ExportError("History does not match the listed conversation or supported format.")
    if len(messages) == LIMIT:
        report["at_history_limit"] += 1

    turns, seen = [], set()
    for item in messages:
        if not isinstance(item, dict):
            raise ExportError("Invalid compact message.")
        key = item.get("id")
        if not isinstance(key, str) or not key or key in seen:
            raise ExportError("Missing or repeated compact message ID.")
        seen.add(key)
        role, kind, text = item.get("role"), item.get("kind"), item.get("text")
        if not isinstance(text, str) or not text.strip() or not isinstance(kind, str):
            report["skipped_rows"] += 1
        elif role == "user" and kind == "text":
            turns.append({"created_at": item.get("createdAt"), "text": text, "reply": None})
        elif role in ("agent", "assistant") and kind in KEEP_AGENT and turns:
            previous = turns[-1]["reply"]
            if previous and len(previous) + len(text) > target.MAX_REPLY:
                raise ExportError("A combined response exceeds the import limit.")
            turns[-1]["reply"] = previous + "\n\n" + text if previous else text
        else:
            report["skipped_rows"] += 1
    if not turns:
        report["without_user_turns"] += 1
        return None

    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        title = turns[0]["text"]
    title = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", title).split())[:140]
    chat = {"id": "happier-" + hashlib.sha256(sid.encode()).hexdigest(),
            "provider": row["agentId"], "title": title, "messages": turns}
    target._prepare({"version": target.VERSION, "chats": [chat]})
    return chat


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def export(args):
    out = args.output
    if out.exists() or out.is_symlink() or not out.parent.is_dir():
        raise ExportError("Choose a new output directory under an existing folder.")
    report = Counter()
    sessions, get_session = read_sources(args, report)
    report["selected"] = len(sessions)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".private-export-") as staging:
        overhead = len(encoded({"version": target.VERSION, "chats": []}))
        batch, size, count, json_size = [], 0, 0, overhead

        def flush():
            if not batch:
                return
            payload = {"version": target.VERSION, "chats": batch}
            target._prepare(payload)
            raw = encoded(payload)
            if len(raw) > target.MAX_FILE:
                raise ExportError("Batch exceeds the import file limit.")
            report["files"] += 1
            suffix = ""
            if len(raw) > UI_MAX:
                # Splitting one chat would break its stable identity and replay protection.
                report["offline_only_files"] += 1
                suffix = "-offline-only"
            dest = Path(staging) / f"history-{report['files']:04d}{suffix}.json"
            with dest.open("xb") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(raw)

        for sid, row in sessions.items():
            try:
                chat = convert(row, get_session(sid), report)
            except (ExportError, target.HistoryError, OSError, UnicodeError):
                report["unavailable_or_invalid"] += 1
                continue
            if chat is None:
                continue
            turns = chat["messages"]
            byte_count = sum(len(t["text"].encode()) + len((t["reply"] or "").encode()) for t in turns)
            entry_size = len(encoded(chat))
            if batch and (len(batch) >= target.MAX_CHATS or count + len(turns) > target.MAX_MESSAGES
                          or size + byte_count > target.MAX_BYTES or json_size + 1 + entry_size > UI_BATCH):
                flush()
                batch, size, count, json_size = [], 0, 0, overhead
            json_size += entry_size + int(bool(batch))
            batch.append(chat)
            size += byte_count
            count += len(turns)
            report["chats"] += 1
            report["user_turns"] += len(turns)
            report["unanswered_turns"] += sum(t["reply"] is None for t in turns)
        flush()
        if report["files"]:
            out.mkdir(mode=0o700, exist_ok=False)
            for path in sorted(Path(staging).iterdir()):
                os.link(path, out / path.name)
    warnings = set(report) - {"files", "chats", "selected", "user_turns", "unanswered_turns"}
    return report, 2 if not report["files"] or any(report[k] for k in warnings) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Convert public CLI history JSON into private, importable batches.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--offline", type=Path, help="directory with list*.json and history*.json CLI responses")
    source.add_argument("--read-cli", action="store_true", help="explicitly read conversations through the signed-in CLI")
    parser.add_argument("--include-archived", action="store_true", help="also read the archived list in CLI mode")
    parser.add_argument("--output", type=Path, required=True, help="new directory for plaintext JSON")
    args = parser.parse_args(argv)
    if args.include_archived and not args.read_cli:
        parser.error("--include-archived requires --read-cli")
    try:
        report, status = export(args)
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, RecursionError):
        print("Cannot read the source or save the private export. Check the directory and file format.", file=sys.stderr)
        return 1
    print(json.dumps(dict(report), sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
