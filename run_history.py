"""Read-only, scope-bound conversation context for a fresh provider session."""
from collections import deque
import json
import re

LIMIT = 64_000
MAX_TURNS = 96
_FIELDS = {"mac": "workspace_id", "pc": "pc_workspace", "server": "server_workspace"}
_GAP = "\n[Excerpt omitted]\n"
_LINK = re.compile(r"\]\((<[^>\n]{1,1000}>|[^)\n]{1,1000})\)|(?<!\S)(?:/|[A-Za-z]:[\\/])[^\s]{1,1000}")


def settings(raw):
    try:
        data = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def checkpoint(raw):
    data = settings(raw)
    if not data or not isinstance(data.get("plan"), list):
        return {}
    steps = [{"text": step["text"][:500], "status": step["status"]}
             for step in data["plan"][:100] if isinstance(step, dict) and isinstance(step.get("text"), str)
             and step.get("status") in ("pending", "in_progress", "completed")]
    if not steps:
        return {}
    clean = {"plan": steps}
    if isinstance(data.get("plan_description"), str):
        clean["plan_description"] = data["plan_description"][:400]
    if data.get("plan_revised") is True:
        clean["plan_revised"] = True
    return clean


def scope(options):
    # Old imports have no execution settings. They belong only to the local
    # default workspace, never to the chat's mutable current selection.
    if options == {}:
        return "mac", "default"
    if not isinstance(options, dict):
        return None
    machine = options.get("machine")
    if not isinstance(machine, str) or machine not in _FIELDS:
        return None
    folder = options.get(_FIELDS[machine])
    return (machine, folder) if isinstance(folder, str) and folder else None


def _excerpt(value, size, links=False):
    if len(value) <= size:
        return value
    if size <= len(_GAP):
        return _GAP[:size]
    middle = _GAP
    if links:
        # Keep file references even if the answer body around them is cut.
        refs = []
        for match in _LINK.finditer(value):
            if match.end() <= size // 4 or match.start() >= len(value) - size // 4:
                continue
            ref = "[link]" + match[0] if match[1] else match[0]
            if len(ref) + sum(len(r) + 1 for r in refs) <= size // 3 and ref not in refs:
                refs.append(ref)
                if len(refs) == 4:
                    break
        if refs:
            middle += "[References]\n" + "\n".join(refs) + "\n"
    head = (size - len(middle)) // 2
    if not links and size >= 160:
        # Keep a later explicit restriction from the middle of an oversized request.
        stop = len(value) - head
        hit = _REVISION.search(value, head, stop)
        if hit:
            excerpt = value[max(0, hit.start() - 12):hit.end() + min(96, size // 5)]
            if len(excerpt) + 2 * len(_GAP) <= size // 2:
                middle = _GAP + excerpt + _GAP
                head = (size - len(middle)) // 2
    return value[:head] + middle + value[len(value) - (size - head - len(middle)):]


# Retain a bounded set of explicit revisions even when they fall outside the recent window.
# They are context, not grants. No text from other hosts or folders can become an anchor.
_REVISION = re.compile(
    r"\b(?:correction|instead|do not|don't|never|only|keep private|retain|revised request)\b", re.I)


def _select(db, job, stats):
    target = scope(job.options)
    if target is None:
        raise ValueError("Invalid history scope")
    recent = deque(maxlen=MAX_TURNS)
    revisions = deque(maxlen=12)
    opening = []
    plan = pending = None
    excluded = {*job.merged, job.rid}
    rows = db.execute("""SELECT seq,request_id,status,options,plan_snapshot IS NOT NULL,
                                substr(text,1,640),substr(text,-320)
                         FROM turns WHERE chat_id=? AND
                         (status IN ('done','imported','error','interrupted','waiting','incomplete')
                          OR (status='stopped' AND started_at IS NOT NULL))
                         ORDER BY seq""", (job.cid,))
    for seq, rid, status, raw, snapshot, head, tail in rows:
        if rid in excluded:
            continue
        options = settings(raw)
        if scope(options) != target:
            stats["out_of_scope"] += 1
            continue
        stats["omitted"] += 1
        preview = status == "done" and options.get("workflow") == "plan"
        entry = (seq, rid, status, preview)
        if len(opening) < 8:
            opening.append(entry)
        if _REVISION.search(str(head)) or _REVISION.search(str(tail)):
            revisions.append(entry)
        if preview:
            plan = entry
        if snapshot and status not in ("done", "imported"):
            pending = entry
        recent.append(entry)
    # Reserve room for anchors even after a long sequence of follow-ups.
    chosen = dict.fromkeys(x for x in (*opening, plan, pending, *revisions) if x)
    for entry in reversed(recent):
        if len(chosen) >= MAX_TURNS:
            break
        chosen[entry] = None
    stats["revisions"] = len(revisions)
    return sorted(chosen)


def build(db, job, *, unfinished, sent_together):
    """Return chronological (user, assistant) pairs and content-free counters."""
    stats = dict(included=0, omitted=0, out_of_scope=0, truncated=0,
                 characters=0, missing_images=0, unfinished=0, plans=0, merged=0)
    entries = _select(db, job, stats)
    source = job.options.get("plan_from")
    if source and (not entries or entries[-1][1] != source or not entries[-1][3]):
        raise ValueError("The accepted plan is no longer available in this workspace")
    turns = []
    for seq, rid, status, preview in entries:
        user, reply, snapshot, images = db.execute("""SELECT text,coalesce(reply,''),plan_snapshot,
                coalesce(image_count,has_image) FROM turns WHERE seq=? AND chat_id=?""",
                (seq, job.cid)).fetchone()
        if not isinstance(user, str) or not isinstance(reply, str) or type(images) is not int or images < 0:
            if source == rid:
                raise ValueError("Invalid history record")
            continue
        # Do not silently import an earlier memory opt-out into Codex's on-disk history.
        if memory_off(user):
            stats["temporary_only"] = True
        partial = status not in ("done", "imported")
        if partial:
            # Never include raw provider errors, traces or private tool output.
            saved = checkpoint(snapshot)
            snapshot = json.dumps(saved, ensure_ascii=False) if saved else ""
            progress = reply if status in ("waiting", "incomplete") else ""
            reply = "\n".join(filter(None, (unfinished, snapshot, progress)))
        merged = reply == sent_together and not preview
        if rid == source:
            images = 0  # Run plan already requires reattachment at submission.
            if not reply or len(user) + len(reply) > LIMIT:
                raise ValueError("The accepted plan cannot be passed intact")
        if images:
            reply = f"[{images} historical image(s) not included.]\n" + reply
        # Bound retained memory even for very large imported conversations.
        oversized = max(len(user), len(reply)) > LIMIT
        turns.append((_excerpt(user, LIMIT), _excerpt(reply, LIMIT, links=True),
                      partial, preview or bool(partial and snapshot), images, merged, oversized))

    # Allocate the original request, revisions and progress before large answers.
    # A validated Run plan preview must be the exact final pair, even at 64k.
    remaining = LIMIT
    sizes = [[0, 0] for _ in turns]

    def grant(i, side, cap):
        nonlocal remaining
        delta = min(remaining, max(0, min(len(turns[i][side]), cap) - sizes[i][side]))
        sizes[i][side] += delta
        remaining -= delta

    newest = range(len(turns) - 1, -1, -1)
    if source:
        for side in (0, 1):
            grant(len(turns) - 1, side, LIMIT)
    for i in newest:
        grant(i, 0, 192)
        grant(i, 1, 180 if turns[i][2] else 96)
    if turns:
        grant(0, 0, 8000)
        grant(len(turns) - 1, 0, 8000)
        grant(len(turns) - 1, 1, 8000)
    for i in newest:
        if turns[i][3]:
            grant(i, 1, 4000)
    for cap in (1024, LIMIT):
        for i in newest:
            grant(i, 0, cap)
        for i in newest:
            grant(i, 1, cap)

    history = []
    for (user, reply, partial, plan, images, merged, oversized), (u, a) in zip(turns, sizes):
        if (u < min(32, len(user)) or a < min(64, len(reply))):
            continue
        history.append((_excerpt(user, u), _excerpt(reply, a, links=True)))
        stats["truncated"] += int(oversized or u < len(user) or a < len(reply))
        stats["characters"] += u + a
        stats["missing_images"] += images
        stats["unfinished"] += int(partial)
        stats["plans"] += int(plan)
        stats["merged"] += int(merged)
    stats["included"] = len(history)
    stats["omitted"] -= len(history)
    return history, stats


def memory_off(text):
    return bool(re.search(r"\bwithout\s+memory\b", text, re.I))


def thread_for(db, job, workspace):
    """Only the immediately preceding exchange of this chat can own a continuation."""
    state = {"persist": True}
    row = db.execute("""SELECT t.request_id,t.options,t.status,t.turn_provider,
                   c.workspace,c.thread_id,c.turn_id,c.input_count,c.output_count
               FROM turns t LEFT JOIN codex_threads c
                   ON c.chat_id=t.chat_id AND c.request_id=t.request_id
               WHERE t.chat_id=? AND t.seq < (SELECT seq FROM turns WHERE request_id=?)
               ORDER BY t.seq DESC LIMIT 1""", (job.cid, job.merged[0] if job.merged else job.rid)).fetchone()
    if not row:
        return state
    _, raw, status, provider, folder, thread, turn, inputs, outputs = row
    old = settings(raw)
    if (provider == "codex" and folder == workspace and status in ("done", "waiting", "incomplete")
            and old and scope(old) == scope(job.options) and old.get("permission") == "bypass"
            and not old.get("workflow") and valid_ids(thread, turn)
            and all(type(n) is int and 0 <= n <= 10**12 for n in (inputs, outputs))):
        state.update(resume=thread, previous=turn, base=(inputs, outputs))
    return state


def valid_ids(*values):
    return all(isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", s) for s in values)


def commit_thread(db, job, status, final):
    # This transaction also commits the reply. A branch copies turns, never this binding.
    state = job.native_thread
    if (status not in ("done", "waiting", "incomplete") or not state.get("confirmed")
            or job.record["checks"].get("pending_changes") or job.cancel.is_set()):
        return
    thread, turn = state["confirmed"]
    if not valid_ids(thread, turn):
        return
    with_counts = state.get("total", (0, 0))
    db.execute("""INSERT INTO codex_threads VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(chat_id) DO UPDATE SET request_id=excluded.request_id,workspace=excluded.workspace,
            thread_id=excluded.thread_id,turn_id=excluded.turn_id,
            input_count=excluded.input_count,output_count=excluded.output_count""",
        (job.cid, final, job.work_path, thread, turn, *with_counts))
