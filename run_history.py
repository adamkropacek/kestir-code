"""Read-only, scope-bound conversation context for a fresh provider session."""
import json
import re

LIMIT = 64_000
MAX_TURNS = 96
_FIELDS = {"mac": "workspace_id", "pc": "pc_workspace", "server": "server_workspace"}


class LatestTooLarge(ValueError):
    """The most recent exchange must never be replaced by an older instruction."""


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


def delivery(db, job):
    """Only stateless transports or an explicitly selected plan need stored messages."""
    source = job.options.get("plan_from")
    stats = dict(included=0, characters=0, missing_images=0, plans=0, omitted=0, truncated=0)
    if not source and (job.provider != "custom" or not job.context_scope
                       or job.context_scope == "private" or job.options.get("without_memory")):
        return [], stats
    rows = db.execute("""SELECT request_id,text,reply,status,options,coalesce(image_count,has_image),
                       run_record,context_scope,turn_provider,started_at,steered_to FROM turns WHERE chat_id=? AND seq <
                       (SELECT seq FROM turns WHERE request_id=? AND chat_id=?) ORDER BY seq DESC""",
                      (job.cid, job.rid, job.cid))
    pairs, total = [], 0
    for rid, user, reply, status, raw, images, receipt, client, provider, started, steered in rows:
        old, record = settings(raw) or {}, settings(receipt) or {}
        same = (provider == job.provider and scope(old) == scope(job.options)
                and old.get("model") == job.options.get("model")
                and old.get("account_id") == job.options.get("account_id"))
        if source:
            if (not same or rid != source or old.get("workflow") != "plan" or status != "done"
                    or not isinstance(user, str) or not isinstance(reply, str) or not reply
                    or len(user) + len(reply) > LIMIT):
                raise ValueError("Invalid plan")
            stats.update(included=1, plans=1, characters=len(user)+len(reply))
            return [(user, reply)], stats
        same = (same and not old.get("without_memory") and not record.get("without_memory")
                and old.get("permission") == job.options.get("permission") and not old.get("workflow"))
        # A queued cancellation has no receipt or scope. A stop during preparation
        # may already have a receipt, but must show no provider activity.
        if (same and status == "stopped" and started is None and steered is None
                and client is None and reply is None and (receipt is None or (
                    record.get("ui_only") is True and record.get("attempts") == 0 and record.get("events") == 0))):
            continue
        if (not same or client != job.context_scope or record.get("ui_only") is not True
                or status in ("stopped", "interrupted")):
            if not pairs:
                job.record["continuity"] = "legacy" if not record.get("ui_only") else "boundary"
            break
        if status != "done":
            continue
        if not isinstance(user, str) or not isinstance(reply, str) or type(images) is not int or not 0 <= images <= 100:
            raise ValueError("Invalid exchange")
        stats["characters"] += len(user) + len(reply)
        if len(pairs) >= MAX_TURNS or stats["characters"] > LIMIT:
            raise LatestTooLarge()
        parts = []
        if images:
            for i, data in db.execute("""SELECT i.ordinal,i.content FROM prompt_images i JOIN turns t
                 ON t.request_id=i.request_id WHERE t.chat_id=? AND i.request_id=? ORDER BY i.ordinal""",
                                       (job.cid, rid)):
                if (i != len(parts) or i >= images or not isinstance(data, bytes)
                        or not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 5 * 1024**2):
                    raise ValueError("Invalid attachment")
                total += len(data)
                if total > 20 * 1024**2:
                    raise LatestTooLarge()
                parts.append(data)
            if len(parts) != images:
                # The sender did not retain the attachment. Never replace it with a caption.
                stats["missing_images"] += images - len(parts)
                if parts:
                    raise ValueError("Incomplete attachments")
        if user or parts:
            pairs.append((user, reply, tuple(parts)) if parts else (user, reply))
    if source:
        raise ValueError("Missing plan")
    stats["included"] = len(pairs)
    return list(reversed(pairs)), stats


def build(db, job, *, sent_together=None):
    """Send complete exchanges in order, never synthetic replies or status text."""
    target = scope(job.options)
    if target is None:
        raise ValueError("Invalid history scope")
    source = job.options.get("plan_from")
    client = getattr(job, "context_scope", None)
    private = (client == "private" or job.options.get("without_memory")
               or getattr(job, "record", {}).get("without_memory"))
    excluded = {job.rid}
    stats = dict(included=0, omitted=0, out_of_scope=0, truncated=0,
                 characters=0, missing_images=0, unfinished=0, plans=0, merged=0)
    pairs = []
    if private and not source:
        return pairs, stats
    # Standalone import readers can supply a pre-migration table. A live job
    # always supplies a scope, including a positive result for general work.
    column = "context_scope" if client is not None else "NULL"
    rows = db.execute(f"""SELECT request_id,text,coalesce(reply,''),status,options,
                               coalesce(image_count,has_image),run_record,{column}
                        FROM turns WHERE chat_id=? AND seq < coalesce(
                            (SELECT seq FROM turns WHERE request_id=?),9223372036854775807) AND
                        (status IN ('done','imported','waiting','incomplete')
                         OR (status IN ('stopped','error','interrupted') AND started_at IS NOT NULL)) ORDER BY seq DESC""",
                      (job.cid, job.rid))
    opening = None
    for rid, user, reply, status, raw, images, receipt, prior_client in rows:
        if rid in excluded or re.fullmatch(r"resume_[0-9a-f]{32}", rid or ""):
            continue
        if source and not pairs and rid != source:
            raise ValueError("The accepted plan is no longer current")
        options = settings(raw)
        if scope(options) != target:
            stats["out_of_scope"] += 1
            continue
        if not isinstance(user, str) or not isinstance(reply, str) or type(images) is not int or images < 0:
            if source == rid:
                raise ValueError("Invalid plan record")
            continue
        record = settings(receipt) or {}
        audit = record.get("ecosystem")
        if client is not None and not private:
            # Only installations without a managed policy may reuse unlabelled
            # general imports. Never jump across a client or privacy boundary.
            if ((prior_client != client and not (prior_client is None and client == "local"))
                    or memory_off(user) or options.get("without_memory") or record.get("without_memory")
                    or isinstance(audit, dict) and (audit.get("private") or audit.get("ambiguous"))):
                stats["scope_boundary"] = 1
                break
        if isinstance(audit, dict) and audit.get("ambiguous") and source != rid:
            stats["out_of_scope"] += 1
            continue
        preview = status == "done" and options.get("workflow") == "plan"
        if source and not pairs and (rid != source or not preview or not reply):
            raise ValueError("The accepted plan is no longer current")
        if status in ("interrupted", "stopped", "error"):
            reply = ""
        if sent_together and reply == sent_together and not preview:
            stats["merged"] += 1
            reply = ""
        size = len(user) + len(reply)
        if len(pairs) == MAX_TURNS or stats["characters"] + size > LIMIT:
            if rid == source:
                raise ValueError("The accepted plan cannot be passed intact")
            if not pairs:
                raise LatestTooLarge()
            # Keep the original request when a long conversation overflows. Do not
            # displace the newest exchange or split an accepted plan.
            opening = (user, reply, images, status, preview)
            stats["omitted"] += 1
            continue
        if memory_off(user) or options.get("without_memory") or (settings(receipt) or {}).get("without_memory"):
            stats["temporary_only"] = True
        opening = None
        oldest = (images, int(status not in ("done", "imported")), int(preview))
        pairs.append((user, reply))
        stats["characters"] += size
        stats["missing_images"] += images
        stats["unfinished"] += int(status not in ("done", "imported"))
        stats["plans"] += int(preview)
        if private:
            break  # Only the verified request and answer of the accepted plan.
    if source and not pairs:
        raise ValueError("Missing accepted plan")
    stats["included"] = len(pairs)
    if opening and len(pairs) > 1:
        user, reply, images, status, preview = opening
        delta = len(user) + len(reply) - sum(map(len, pairs[-1]))
        if stats["characters"] + delta <= LIMIT:
            pairs[-1] = (user, reply)
            stats["characters"] += delta
            stats["missing_images"] += images - oldest[0]
            stats["unfinished"] += int(status not in ("done", "imported")) - oldest[1]
            stats["plans"] += int(preview) - oldest[2]
    pairs.reverse()
    return pairs, stats


def memory_off(text):
    import ecosystem
    return ecosystem.memory_off(text)


def codex_conversation(options):
    # Plan & run is a single user message. A proposal and its approval are
    # separate operations: always validate and deliver the exact accepted plan.
    return (options.get("workflow") in (None, "run") and "plan_from" not in options
            and options.get("persistent") is not False and not options.get("without_memory"))


def thread_for(db, job, workspace):
    """Only the immediately preceding exchange of this chat can own a continuation."""
    state = {"persist": True}
    import providers
    account = job.options.get("account_id") or "codex"
    row = db.execute("SELECT changed FROM provider_accounts WHERE id=? AND provider='codex' AND enabled=1",
                     (account,)).fetchone()
    if not row:
        raise providers.ProviderError("auth")
    job.record["account_generation"] = row[0]
    observed = db.execute("SELECT identity_hash FROM account_readings WHERE account=?", (account,)).fetchone()
    if observed and observed[0]:
        state["expected_account"] = observed[0]
    rows = db.execute("""SELECT t.options,t.status,t.turn_provider,c.workspace,c.thread_id,c.turn_id,
                     c.input_count,c.output_count,t.run_record,t.context_scope,t.started_at,t.steered_to FROM turns t
                     LEFT JOIN codex_threads c ON c.chat_id=t.chat_id AND c.request_id=t.request_id
                     WHERE t.chat_id=? AND t.seq < (SELECT seq FROM turns WHERE request_id=?)
                     ORDER BY t.seq DESC""", (job.cid, job.rid))
    for raw, status, provider, folder, thread, turn, inputs, outputs, receipt, client, started, steered in rows:
        record, old = settings(receipt) or {}, settings(raw)
        if (status == "stopped" and started is None and not steered and not thread
                and not record.get("attempts") and not record.get("events")):
            continue
        if record.get("ui_only") is not True:
            job.record["continuity"] = "legacy"
            break
        if (provider != "codex" or not old or client != job.context_scope or client in (None, "private")
                or record.get("without_memory") or not record.get("native_delivery")
                or scope(old) != scope(job.options) or old.get("permission") != job.options["permission"]
                or (old.get("account_id") or "codex") != account or record.get("account_generation") != row[0]
                or not codex_conversation(old) or (old.get("model") and not job.options.get("model"))):
            job.record["continuity"] = "boundary"
            break
        if status == "error" and record.get("reason") == "history":
            continue
        if (status == "stopped" and not thread and not steered and not record.get("attempts")
                and not record.get("history_mode") and not record.get("events")):
            continue
        interrupted = status in ("stopped", "waiting") and record.get("native_interrupted") is True
        # A recorded start can outlive a lost response. Only the exact bound
        # request is eligible, never an older exchange or a transcript copy.
        manual = thread is not None and (status in ("error", "interrupted")
                  or (status == "waiting" and (record.get("checks") or {}).get("input_question") is True))
        if status not in ("done", "waiting", "incomplete") and not (interrupted or manual):
            job.record["continuity"] = "boundary"
            break
        if (folder != workspace or not valid_ids(thread, turn)
                or not all(type(n) is int and 0 <= n <= 10**12 for n in (inputs, outputs))):
            raise providers.ProviderError("history")
        state.update(resume=thread, previous=turn, base=(inputs, outputs))
        if interrupted:
            state["previous_status"] = "interrupted"
        elif manual:
            state["manual_followup"] = True
        if record.get("actual_model") and not job.options.get("model"):
            state["previous_model"] = record["actual_model"]
        break
    return state


def valid_ids(*values):
    return all(isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", s) for s in values)


def codex_context(thread, turn, inputs, outputs):
    """Recover a pre-migration reading only for a locally bound, completed Codex turn."""
    from datetime import datetime
    import os
    from pathlib import Path
    if (not valid_ids(thread, turn) or not re.fullmatch(r"[a-f0-9]{8}-[a-f0-9]{4}-7[a-f0-9]{3}-[a-f0-9]{4}-[a-f0-9]{12}", thread)
            or not all(type(v) is int and 0 <= v <= 10**12 for v in (inputs, outputs)) or not inputs):
        return None
    try:
        # UUIDv7 encodes creation time. Never search unrelated session directories.
        stamp = datetime.fromtimestamp(int(thread.replace("-", "")[:12], 16) / 1000)
        folder = Path.home() / ".codex" / "sessions" / stamp.strftime("%Y/%m/%d")
        path, = folder.glob("rollout-*-" + thread + ".jsonl")
        if path.resolve(strict=True) != path or not path.is_file():
            return None
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if stat.st_size > 128 * 1024 * 1024 or (hasattr(os, "getuid") and stat.st_uid != os.getuid()):
                return None
            meta = json.loads(stream.readline(65536))
            if meta.get("type") != "session_meta" or meta["payload"].get("id") != thread:
                return None
            active, tokens = False, None
            for line in stream:
                if not any(marker in line for marker in (b'"task_started"', b'"token_count"', b'"task_complete"', b'"turn_aborted"')):
                    continue
                row = json.loads(line)
                if row.get("type") != "event_msg":
                    continue
                event = row["payload"]
                kind = event.get("type")
                if kind == "task_started":
                    active, tokens = event.get("turn_id") == turn, None
                elif active and kind == "turn_aborted":
                    return None
                elif active and kind == "token_count" and event.get("info"):
                    info = event["info"]
                    total = info.get("total_token_usage") or {}
                    last = (info.get("last_token_usage") or {}).get("input_tokens")
                    tokens = (last if type(last) is int and 0 < last <= inputs
                              and total.get("input_tokens") == inputs and total.get("output_tokens") == outputs else None)
                elif active and kind == "task_complete":
                    return tokens if event.get("turn_id") == turn and line.endswith(b"\n") else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RuntimeError):
        return None


def commit_thread(db, job, status, final):
    # This transaction also commits the reply. A branch copies turns, never this binding.
    state = job.native_thread
    if not state or job.record["checks"].get("pending_changes"):
        return
    stopped = status == "stopped" and job.cancel.is_set() and not job.additions
    question = status == "waiting" and not job.cancel.is_set() and job.record["checks"].get("input_question")
    if ((stopped or question) and job.provider == "codex" and state.get("persist") and state.get("interrupted")):
        thread, turn = state["interrupted"]
        if not valid_ids(thread, turn):
            return
        job.record["native_interrupted"] = True
    elif (status in ("done", "waiting", "incomplete") and state.get("confirmed")
          and not job.cancel.is_set()):
        thread, turn = state["confirmed"]
    elif (job.provider == "codex" and state.get("persist") and state.get("accepted")
          and not job.cancel.is_set() and (status in ("error", "interrupted")
          or (status == "waiting" and job.record["checks"].get("input_question") is True))):
        # Store only a pointer. This never retries work or authorizes a tool.
        thread, turn = state["accepted"]
    else:
        return
    if not valid_ids(thread, turn):
        return
    if job.provider == "claude":
        if state.get("claude") == thread and state.get("digest"):
            db.execute("""INSERT INTO claude_threads VALUES(?,?,?,?,?,?)
                ON CONFLICT(chat_id) DO UPDATE SET request_id=excluded.request_id,workspace=excluded.workspace,
                    session_id=excluded.session_id,assistant_id=excluded.assistant_id,digest=excluded.digest""",
                (job.cid, final, job.work_path, thread, turn, state["digest"]))
        return
    with_counts = state.get("total", (0, 0))
    db.execute("""INSERT INTO codex_threads VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(chat_id) DO UPDATE SET request_id=excluded.request_id,workspace=excluded.workspace,
            thread_id=excluded.thread_id,turn_id=excluded.turn_id,
            input_count=excluded.input_count,output_count=excluded.output_count""",
        (job.cid, final, job.work_path, thread, turn, *with_counts))


def _claude_file(path, info):
    """Only the account owner's local file, without aliases or reparse points."""
    import os
    import stat
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return False
    if os.name == "nt":
        import win_provider
        if not win_provider.trusted_file(path):
            return False
        win32 = win_provider._win32()
        return win32.owner_sid(path) == win32.user_sid()
    return info.st_uid == os.getuid() and path.resolve(strict=True) == path


def _claude_conversation(options, record):
    audit = record.get("ecosystem", {})
    return (scope(options) and options.get("machine") == "mac"
            and options.get("permission") in ("read-only", "workspace-write", "bypass")
            and options.get("workflow") in (None, "run") and not options.get("plan_from")
            and not options.get("without_memory") and options.get("persistent") is not False
            and not record.get("without_memory") and not record.get("source_plan")
            and isinstance(audit, dict) and not any(audit.get(k) for k in ("private", "ambiguous", "scope_unavailable")))


def claude_enabled(root, job):
    """Native Claude history is opt-in and limited to desktop messages."""
    import os
    import sys
    if (sys.platform not in ("darwin", "win32") or job.provider != "claude"
            or job.rid.startswith(("phone_", "schedule_")) or not job.context_scope or job.context_scope == "private"
            or not _claude_conversation(job.options, job.record)
            or os.environ.get("PAMET_VKLADANI") == "0"
            or os.environ.get("CLAUDE_CODE_SKIP_PROMPT_HISTORY", "").lower() in ("1", "true", "yes", "on")):
        return False
    flag = root / "claude-native-history"
    try:
        info = flag.lstat()
        return _claude_file(flag, info) and info.st_size <= 16 and flag.read_bytes().strip() == b"on"
    except (OSError, RuntimeError):
        return False


def claude_digest(workspace, sid, assistant, identity, profile=None):
    """Bind the owner, active profile and entire transcript to its last main reply."""
    import hashlib
    import os
    from pathlib import Path
    if not all(isinstance(s, str) and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", s)
               for s in (sid, assistant)):
        return None
    try:
        profile = Path(profile) if profile else Path.home() / ".claude"
        project = re.sub(r"[^a-zA-Z0-9]", "-", workspace)
        path = profile / "projects" / project / (sid + ".jsonl")
        before = path.lstat()
        if not _claude_file(path, before) or before.st_size > 128 * 1024 * 1024:
            return None
        digest = hashlib.sha256(identity.encode("ascii") + os.fsencode(profile) + b"\0")
        last = None
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if not os.path.samestat(before, stat) or stat.st_size != before.st_size:
                return None
            for line in stream:
                digest.update(line)
                if not line.endswith(b"\n"):
                    return None
                row = json.loads(line)
                if not isinstance(row, dict):
                    return None
                if row.get("type") in ("user", "assistant") and not row.get("isSidechain"):
                    last = row
            after = os.fstat(stream.fileno())
        if ((stat.st_size, stat.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
                and os.path.samestat(stat, path.lstat())
                and last and last.get("type") == "assistant" and last.get("sessionId") == sid
                and last.get("uuid") == assistant and last.get("cwd") == workspace
                and last.get("isSidechain") is False):
            return digest.hexdigest()
    except (OSError, ValueError, RecursionError, RuntimeError):
        return None


def claude_thread_for(db, job, workspace):
    """Authorize only the last native delivery in this chat and this scope."""
    import uuid
    import providers
    fresh = {"claude": str(uuid.uuid4())}
    account = job.options.get("account_id") or "claude"
    generation = db.execute("""SELECT changed FROM provider_accounts
                  WHERE id=? AND provider='claude' AND enabled=1""", (account,)).fetchone()
    if not generation:
        raise providers.ProviderError("auth")
    job.record["account_generation"] = generation[0]
    rows = db.execute("""SELECT t.options,t.status,t.turn_provider,c.workspace,c.session_id,
                     c.assistant_id,c.digest,t.context_scope,t.run_record,t.started_at,t.steered_to
                     FROM turns t LEFT JOIN claude_threads c
                     ON c.chat_id=t.chat_id AND c.request_id=t.request_id
                     WHERE t.chat_id=? AND t.seq < (SELECT seq FROM turns WHERE request_id=?)
                     ORDER BY t.seq DESC""", (job.cid, job.rid))
    for raw, status, provider, folder, sid, assistant, digest, client, receipt, started, steered in rows:
        record = settings(receipt) or {}
        old = settings(raw)
        # Stop in the queue or during preparation creates no Claude message.
        # In particular the queued row has neither a receipt nor a client key.
        if (status == "stopped" and started is None and not steered and not sid
                and not record.get("attempts") and not record.get("events")):
            continue
        if record.get("ui_only") is not True:
            job.record["continuity"] = "legacy"
            return fresh
        # A failed preflight did not send a message. The transaction that
        # assigned its context_scope may have rolled back. Recheck the last
        # actual delivery on each retry, including after an app restart.
        if provider == "claude" and status == "error" and record.get("reason") == "history":
            continue
        if (provider != "claude" or not client or client == "private" or client != job.context_scope
                or not old or scope(old) != scope(job.options) or old.get("permission") != job.options["permission"]
                or (old.get("account_id") or "claude") != account or not _claude_conversation(old, record)
                or record.get("account_generation") != generation[0] or (folder and folder != workspace)):
            job.record["continuity"] = "boundary"
            return fresh
        # Login and the identity check run after started_at is set. A stopped
        # attempt may already have selected --resume, even before spawning.
        # Revalidate the last confirmed file and fail if it changed at all.
        checks = record.get("checks", {})
        preflight_error = (status == "error" and (
            record.get("reason") in ("missing", "launch", "workspace")
            or (record.get("reason") == "invalid_run" and "history_mode" not in record)))
        if ((status == "stopped" or preflight_error) and not steered and not sid
                and not record.get("events") and record.get("history_mode") in (None, "resumed")
                and isinstance(checks, dict) and not checks.get("pending_changes")):
            continue
        # --model explicitly overrides the saved model on resume. Omitting
        # it would silently keep a prior override when returning to Default.
        if old.get("model") and not job.options.get("model"):
            job.record["continuity"] = "boundary"
            return fresh
        if status not in ("done", "waiting", "incomplete"):
            job.record["continuity"] = "boundary"
            return fresh
        if not folder or not sid or not assistant or not digest:
            raise providers.ProviderError("history")
        return {"claude": sid, "resume": sid, "last": assistant, "expected": digest}
    return fresh


def validate_claude(options, history):
    """Verify after login, immediately before dispatch. Never replay a UI transcript."""
    import os
    import subprocess
    from pathlib import Path
    import provider_setup
    import providers
    state = options["claude_thread"]
    env = options.get("account_env") or {}
    try:
        account = provider_setup.account_probe("claude", env)
        identity = account.get("identity") if account.get("state") == "local" else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError,
            provider_setup.SetupError):
        identity = None
    if not isinstance(identity, str) or not re.fullmatch("[0-9a-f]{64}", identity):
        if state.get("resume"):
            raise providers.ProviderError("history")
        state.clear()
        return []
    profile = env.get("CLAUDE_CONFIG_DIR")
    if not profile and not providers.WINDOWS:
        configured = os.environ.get("CLAUDE_CONFIG_DIR")
        if configured and Path(configured).is_absolute():
            profile = configured
    if state.get("resume"):
        actual = claude_digest(options["workspace"], state["resume"], state["last"], identity, profile)
        if not actual or state.get("expected") != actual or state["claude"] != state["resume"]:
            raise providers.ProviderError("history")
    state.update(identity=identity, profile=profile)
    return []
