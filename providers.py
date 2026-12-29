"""One private CLI invocation per turn. Only successful turns are passed as context."""

import base64
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import threading
from events import progress
from pathlib import Path

# "mac" stays the internal name of the local computer on both platforms.
WINDOWS = os.name == "nt"
if WINDOWS:
    import win_provider
    BIN = None  # The CLI is resolved per run by win_provider.resolve().
    WORKSPACE = Path(os.environ["LOCALAPPDATA"]) / "KESTIR Core" / "Workspace"
    _HOST = "this PC"
else:
    import pwd
    BIN = Path.home() / ".local/node/bin"
    CLI_DIRS = (BIN, Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"))
    WORKSPACE = Path.home() / "Library/Application Support/KESTIR Core/Workspace"
    _HOST = "this Mac"
PROVIDER_ROOT = WORKSPACE.parent / "Providers"
LOCAL_IDLE_TIMEOUT = 30 * 60
INITIAL_EFFORT = "default"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh")


class ProviderError(RuntimeError):
    """Only these fixed messages may cross the local CLI boundary."""
    messages = {
        "history": "The CLI did not confirm conversation history. The new request was not sent.",
        "workspace": f"The workspace is unavailable. Choose an accessible folder on {_HOST}.",
        "missing": f"The selected CLI was not found on {_HOST}. Check its installation.",
        "launch": f"The selected CLI could not start on {_HOST}. Check its installation and permissions.",
        "persistent": "Codex did not confirm Persistent mode. Check the CLI or use normal Send.",
        "idle": f"Timed out after {LOCAL_IDLE_TIMEOUT // 60} minutes without provider output. Check for file changes before retrying.",
        "output": "The provider returned an unreadable or oversized response. Check for file changes before retrying.",
        "empty": "The provider finished without a final reply. Check for file changes before retrying.",
        "failed": "The provider failed before completing the run. Check for file changes before retrying.",
        "auth": "The provider rejected the sign-in. Sign in again on the selected computer.",
        "access": "The provider denied access. Check your subscription, billing or organization permissions, or choose another account in Accounts.",
        "limit": "The provider reached a usage limit. Check the account on the selected computer before retrying.",
        "context": "The message and its history exceed the model's context window. Shorten the message or start a new chat.",
        "unavailable": "The provider is temporarily unavailable. Check for file changes before retrying.",
    }

    def __init__(self, reason, *, safe_retry=False):
        self.reason = reason
        self.safe_retry = reason == "limit" and safe_retry
        super().__init__(self.messages.get(reason, self.messages["failed"]))


def effective_effort(value):
    # Older chats use "default" to delegate the decision to the CLI.
    return value


_ERROR_CODES = {
    "authentication_failed": "auth", "authentication_error": "auth", "invalid_api_key": "auth",
    "unauthorized": "auth", "rate_limit": "limit", "rate_limit_error": "limit",
    "rate_limit_exceeded": "limit", "usage_limit_reached": "limit", "insufficient_quota": "limit",
    "usageLimitExceeded": "limit", "rateLimitExceeded": "limit",
    "contextWindowExceeded": "context", "serverOverloaded": "unavailable", "overloaded": "unavailable",
    "oauth_org_not_allowed": "access", "oauth_not_allowed_for_organization": "access",
    "cloud_credential_error": "auth",
    "context_length_exceeded": "context", "context_window_exceeded": "context",
    "overloaded_error": "unavailable", "server_error": "unavailable",
}


def _failure_reason(record):
    """Only recognize structured provider codes. Never echo diagnostics or parse user prose."""
    error = record.get("error")
    if isinstance(error, dict):
        # JSON-RPC envelopes carry a numeric transport code and optional typed details.
        data = error.get("data")
        detail = data.get("codexErrorInfo") if isinstance(data, dict) else None
        error = error.get("codexErrorInfo") or detail or error.get("code") or error.get("type")
    reason = _ERROR_CODES.get(error) if isinstance(error, str) else None
    if record.get("type") == "result":
        status = record.get("api_error_status")
        # A local login can still be valid when the subscription or organization refuses access.
        if status == 401:
            return "auth"
        if status == 403 or record.get("api_error_code") == "oauth_not_allowed_for_organization":
            return "access"
        if status in (500, 502, 503, 529):
            return "unavailable"
        if status == 429 and not error:
            return "limit"
        if status and status != 429 and reason == "limit":
            return "failed"
    return reason


def _window(windows, key, value, *, claude=False, unified=False, rejected=False):
    if not isinstance(value, dict):
        return
    used = value.get("utilization") if claude else value.get("usedPercent", value.get("used_percent"))
    if rejected:
        used = 100
    elif type(used) not in (int, float) or not 0 <= used <= 100:
        used = None
    elif claude and (unified or used <= 1):
        used = min(100, round(100 * used, 8))
    reset = value.get("resetsAt", value.get("resets_at"))
    if type(reset) not in (int, float) or not 0 < reset < 10**14:
        reset = None
    else:
        reset = int(reset * 1000 if reset < 10**11 else reset)
    if used is not None or reset is not None:
        windows[key] = {"usedPct": used, "resetAtMs": reset}


def _codex_limits(options, limits):
    if not options.get("account_limits") or not isinstance(limits, dict):
        return
    # A model-specific bucket must not overwrite the account's shared quota.
    bucket = limits.get("limitId", limits.get("limit_id"))
    if bucket is not None and not valid_model_id(bucket):
        return
    windows = {}
    for field, default in (("primary", "session"), ("secondary", "weekly")):
        item = limits.get(field)
        if isinstance(item, dict):
            minutes = item.get("windowDurationMins", item.get("window_duration_mins", item.get("window_minutes")))
            if minutes is not None and (type(minutes) not in (int, float) or not 0 < minutes < 10**8):
                continue
            key = {None: default, 300: "session", 10080: "weekly"}.get(minutes, "other")
            if bucket not in (None,"codex"):
                key = "limit:"+bucket+"-"+(str(minutes)+"min" if minutes else field)
            _window(windows, key, item)
    if windows:
        options["account_limits"](windows)


def _claude_limits(options, info):
    if options.get("on_limits"):
        options["on_limits"](info)
    if not options.get("account_limits") or not isinstance(info, dict):
        return
    windows = {}
    periods = {"five_hour": "session", "seven_day": "weekly"}
    unified = info.get("unifiedWindows")
    if isinstance(unified, dict):
        for field, item in unified.items():
            if valid_model_id(field):
                _window(windows, periods.get(field, "limit:"+field), item, claude=True, unified=True)
    period = info.get("rateLimitType", info.get("rate_limit_type"))
    key = periods.get(period, "other") if isinstance(period, str) else "other"
    rejected = info.get("status") == "rejected"
    if key not in windows or rejected:
        reset = windows.get(key, {}).get("resetAtMs")
        _window(windows, key, info, claude=True, rejected=rejected)
        if reset and not windows[key]["resetAtMs"]:
            windows[key]["resetAtMs"] = reset
    if windows:
        options["account_limits"](windows)


class TurnStatus:
    """Track one attempt. A failed transport, a warning or a percentage never proves rejection."""
    def __init__(self, options):
        self.options = options
        self.reason = None
        self.activity = False

    def failure(self, record):
        reason = _failure_reason(record)
        if not reason:
            # Do not let a previous refusal mask a different terminal error.
            error = record.get("error")
            other = error and (not isinstance(error, dict) or any(
                error.get(k) for k in ("code", "type", "codexErrorInfo")))
            reason = "failed" if other or record.get("api_error_status") else self.reason
        return ProviderError(reason or "failed", safe_retry=not self.activity)

    def observe(self, record):
        """Shared stream-json and exec events. Classify only top-level failures."""
        kind = record.get("type")
        if kind == "rate_limit_event":
            _claude_limits(self.options, record.get("rate_limit_info"))
        if record.get("parent_tool_use_id") or record.get("agent_id"):
            self.activity = True
            return
        if kind == "rate_limit_event":
            info = record.get("rate_limit_info")
            if isinstance(info, dict):
                if info.get("status") == "rejected":
                    self.reason = "limit"
                elif info.get("status") in ("allowed", "allowed_warning") and self.reason == "limit":
                    self.reason = None
        elif record.get("method") == "account/rateLimits/updated":
            _codex_limits(self.options, (record.get("params") or {}).get("rateLimits"))
        elif kind == "event_msg" and (record.get("payload") or {}).get("type") == "token_count":
            _codex_limits(self.options, record["payload"].get("rate_limits"))
            if record["payload"].get("info"):
                self.activity = True
        elif kind in ("thread.started", "turn.started"):
            return
        elif kind == "system" and record.get("subtype") in ("init", "api_retry"):
            return
        elif kind == "auth_status":
            self.reason = "auth" if record.get("error") else None
        elif kind == "error":
            self.reason = None if record.get("willRetry") else _failure_reason(record)
        elif kind == "assistant" and record.get("error"):
            # Claude emits synthetic assistant text for API errors. Never parse that text.
            self.reason = _failure_reason(record) or "failed"
            message = record.get("message") or {}
            parts = message.get("content") or []
            if ((message.get("usage") or {}).get("output_tokens") or
                    (parts and message.get("model") != "<synthetic>") or
                    any(not isinstance(p, dict) or p.get("type") != "text" for p in parts)):
                self.activity = True
        elif kind == "turn.failed":
            if record.get("items") or (record.get("usage") or {}).get("output_tokens"):
                self.activity = True
            raise self.failure(record)
        elif kind == "result":
            if record.get("is_error") or record.get("subtype") != "success":
                if (record.get("subtype") not in (None, "success", "error_during_execution")
                        or record.get("startup_failure_reason") or record.get("terminal_reason") not in
                        (None, "api_error", "blocking_limit")):
                    self.reason = None
                    self.activity = True
                if ((record.get("is_error") is not True and record.get("subtype") != "error_during_execution")
                        or record.get("num_turns", 0) not in (0, 1) or record.get("permission_denials")
                        or record.get("total_cost_usd") or (record.get("usage") or {}).get("output_tokens")
                        or record.get("result_index") or record.get("first_content_frame_ms") is not None
                        or record.get("local_command") or record.get("queued_turn_count")):
                    self.activity = True
                raise self.failure(record)
            self.reason = None
            self.activity = True
        else:
            # Includes tool calls/results, output deltas, subagents and unknown records.
            self.activity = True


def _check_timeout(last_activity, idle_timeout):
    # Runs have no total time limit. Only output silence, Stop or a lost transport ends them.
    if time.monotonic() - last_activity >= idle_timeout:
        raise ProviderError("idle")


def _stream(process, payload, options, cancel, *, idle_timeout, heartbeat=None):
    # Independent pipes prevent a large PNG from blocking progress notifications or Stop.
    done = threading.Event()
    lines = []
    failure = None
    last_activity = time.monotonic()
    def write():
        try:
            with process.stdin as target:
                target.write(payload)
                if heartbeat is not None:
                    target.flush()
                    while not done.wait(heartbeat) and not cancel.is_set():
                        target.write(b"\n")
                        target.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
    def read():
        nonlocal last_activity, failure
        status = TurnStatus(options)
        tool_loop = False
        final_received = False
        try:
            total = 0
            while line := process.stdout.readline(2_000_001):
                total += len(line)
                if len(line) > 2_000_000 or total > 64_000_000:
                    raise ValueError("Provider output limit")
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    if line.strip():
                        status.activity = True
                    continue
                if not isinstance(record, dict):
                    status.activity = True
                    continue
                if record.get("type"):
                    last_activity = time.monotonic()
                kind = record.get("type")
                item = record.get("item") if kind == "item.completed" else None
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    phase = item.get("phase")
                    if phase == "final_answer" and isinstance(item.get("text"), str) and item["text"].strip():
                        final_received = True
                    elif final_received and phase not in ("commentary", "partial_answer"):
                        # Do not let a late legacy item replace the final reply or its preview.
                        continue
                # Batch Codex reports a total over all model calls. After tools
                # that number may be several times the actual context size.
                if isinstance(item, dict) and item.get("type") not in ("agent_message", "reasoning"):
                    tool_loop = True
                if kind == "turn.completed" and tool_loop:
                    record["cumulative_only"] = True
                if options.get("on_remote_event"):
                    options["on_remote_event"](record)
                progress(options, record)
                status.observe(record)
                if kind == "result":
                    lines[:] = [line.decode()]
                elif kind == "item.completed":
                    item = record.get("item", {})
                    if (item.get("type") == "agent_message"
                            and item.get("phase") not in ("commentary", "partial_answer")):
                        lines[:] = [item["text"]]
            if status.reason and not lines:
                raise ProviderError(status.reason)
        except ProviderError as exc:
            failure = exc
        except Exception:
            failure = ProviderError("output")
        finally:
            done.set()
    threading.Thread(target=write, daemon=True).start()
    threading.Thread(target=read, daemon=True).start()
    try:
        while not cancel.is_set():
            _check_timeout(last_activity, idle_timeout)
            if done.wait(.1):
                if failure:
                    raise failure
                try:
                    code = process.wait(timeout=.1)
                except subprocess.TimeoutExpired:
                    continue
                _check_timeout(last_activity, idle_timeout)
                if code:
                    raise ProviderError("failed")
                if not lines:
                    raise ProviderError("empty")
                return lines[-1]
        raise InterruptedError()
    finally:
        # Wake the heartbeat writer immediately on Stop, timeout or protocol failure.
        done.set()


def _terminate(process, *, stop_group=True):
    if WINDOWS:
        # Always end the whole job: descendants may outlive a finished CLI.
        process.terminate_tree()
        return
    if not stop_group:
        # A completed app-server turn may have deliberately launched a service.
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
        return
    # Popen(start_new_session=True) owns this group, even after its leader
    # has exited. Never derive the group from a possibly reaped leader.
    pgid = process.pid
    if type(pgid) is not int or pgid <= 1 or pgid == os.getpgrp():
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        deadline = time.monotonic() + .75
        try:
            os.killpg(pgid, sig)
            try:
                process.wait(timeout=.75)
            except subprocess.TimeoutExpired:
                continue
            while True:
                os.killpg(pgid, 0)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(.025, remaining))
        except ProcessLookupError:
            process.poll()
            return
        except PermissionError:
            # macOS can report EPERM for an already exited, unreaped leader.
            # Only ignore it after reaping and confirming the group is gone.
            if process.poll() is None:
                raise
            # Reaping the last descendant can lag behind the leader. EPERM
            # alone never confirms that every process in the group has exited.
            for attempt in range(21):
                try:
                    os.killpg(pgid, 0)
                except ProcessLookupError:
                    return
                except PermissionError:
                    if attempt == 20:
                        raise
                    time.sleep(.025)
                else:
                    raise


def cli_command(name):
    """Use the same absolute argv for setup and chat. Prefer existing user installs."""
    if name not in ("codex", "claude"):
        return None
    private = PROVIDER_ROOT / name / "bin" / (name + (".exe" if WINDOWS else ""))
    if WINDOWS:
        command = win_provider.resolve(name)
        if command:
            return command
        if private.is_file() and win_provider.trusted_file(private):
            return [str(private)]
    else:
        for directory in CLI_DIRS:
            executable = directory / name
            if executable.is_file() and os.access(executable, os.X_OK):
                return [str(executable)]
        if private.is_file() and private.resolve() == private and os.access(private, os.X_OK):
            return [str(private)]
    return None


def _command(name):
    command = cli_command(name)
    if command:
        return command
    if not WINDOWS:
        # Keep launch errors (including missing interpreters) in the normal provider boundary.
        return [str(BIN / name)]
    raise ProviderError("missing")


def cli_environment(name, command):
    """The sign-in flow and chat must use the same local account and CLI settings."""
    if WINDOWS:
        return win_provider.environment(name, command)
    user = pwd.getpwuid(os.getuid()).pw_name
    return {"HOME": str(Path.home()), "USER": user, "LOGNAME": user,
            "PATH": os.pathsep.join(map(str, CLI_DIRS)) + ":/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "en_US.UTF-8", "TERM": "dumb", "DO_NOT_TRACK": "1"}


def _invoke(args, payload, cancel, cwd, options, *, provider=None):
    if cancel.is_set():
        raise InterruptedError()
    # Do not forward API keys, launch context, inherited proxy settings or other sessions.
    try:
        env = cli_environment(provider, args)
        profile = options.get("account_env")
        if profile:
            key = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}.get(provider)
            directory = profile.get(key) if key and isinstance(profile, dict) else None
            if not isinstance(directory, str) or "\0" in directory or not Path(directory).is_absolute():
                raise ProviderError("launch")
            env = {**env, key: directory}
        if options.get("private_turn"):
            env["PAMET_VKLADANI"] = "0"
        if WINDOWS:
            child = win_provider.spawn(args, cwd, env)
        else:
            child = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        if exc.filename in (cwd, str(cwd)) or not cwd.is_dir():
            raise ProviderError("workspace") from None
        raise ProviderError("missing" if isinstance(exc, FileNotFoundError) else "launch") from None
    with child as process:
        last_activity = time.monotonic()
        aborted = False
        try:
            if options.get("live_input"):
                import live_run
                return live_run.run(process, provider, payload, options, cancel)
            if options.get("request_id") or options.get("account_limits") or options.get("account_env"):
                return _stream(process, payload, options, cancel, idle_timeout=LOCAL_IDLE_TIMEOUT)
            received = 0
            while not cancel.is_set():
                _check_timeout(last_activity, LOCAL_IDLE_TIMEOUT)
                try:
                    output, _ = process.communicate(payload, timeout=.2)
                    if process.returncode:
                        raise ProviderError("failed")
                    return output.decode("utf-8")
                except subprocess.TimeoutExpired as exc:
                    if exc.output and len(exc.output) > received:
                        received = len(exc.output)
                        last_activity = time.monotonic()
                    payload = None  # communicate() retains unwritten bytes across timeouts.
            raise InterruptedError()
        except BaseException:
            aborted = True
            raise
        finally:
            _terminate(process, stop_group=aborted or cancel.is_set())


CODEX_EFFORTS = (*EFFORT_LEVELS, "max", "ultra")
CLAUDE_EFFORTS = (*EFFORT_LEVELS, "max")
SPEED_TIERS = {"fast": "priority", "ultrafast": "ultrafast"}


def valid_model_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", value))


def speed_options(row):
    """Reduce both Codex catalog formats to local picker values. No automatic upgrades."""
    tiers = row.get("service_tiers")
    if isinstance(tiers, list) and tiers:
        ids = [t.get("id") for t in tiers if isinstance(t, dict)]
    else:
        ids = row.get("additional_speed_tiers")
    ids = ids if isinstance(ids, list) else []
    extra = [key for key, tier in SPEED_TIERS.items() if key in ids or tier in ids]
    return {"speeds": ["standard", *extra]} if extra else {}


def model_details(data):
    details = {}
    # The per-turn budget can be smaller than the model's full window.
    context = next((v for v in (data.get("max_context_window"), data.get("context_window"),
                                data.get("max_input_tokens")) if type(v) is int and v > 0), None)
    if type(context) is int and context>0:
        details["context"] = context
    features = data.get("capabilities") or data.get("input_modalities")
    if isinstance(features,list):
        details["features"] = [s for s in features if valid_model_id(s)][:30]
    return details


def codex_models():
    """Only public picker fields from the installed CLI's local catalog."""
    path = Path.home() / ".codex/models_cache.json"
    try:
        if path.is_symlink() or path.stat().st_size > 8_000_000:
            return []
        rows = json.loads(path.read_bytes())["models"]
        result = []
        for row in rows:
            slug = row.get("slug")
            if row.get("visibility") != "list" or not valid_model_id(slug):
                continue
            levels = [v.get("effort") for v in row.get("supported_reasoning_levels", [])]
            efforts = [level for level in CODEX_EFFORTS if level in levels]
            if efforts:
                result.append(dict(id=slug, name=str(row.get("display_name") or slug)[:80],
                                   efforts=efforts, **speed_options(row), **model_details(row)))
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


# Claude Code resolves these aliases to the newest version on the host that runs the turn.
CLAUDE_ALIASES = ("fable", "opus", "sonnet", "haiku")
_ALIAS_TTL = 10 * 60
_alias_cache = {}
_alias_lock = threading.Lock()


def _static_aliases():
    return [dict(id=alias, name=alias.capitalize() + " · latest", efforts=list(EFFORT_LEVELS))
            for alias in CLAUDE_ALIASES]


def _version_name(model):
    """claude-opus-5-6 -> Opus 5.6, the public name of a pinned model id."""
    match = re.fullmatch(r"claude-([a-z]+)-(\d{1,2})(?:-(\d{1,2}))?(?:-\d{8})?", model)
    return match and match[1].capitalize() + " " + match[2] + ("." + match[3] if match[3] else "")


def _read_cli_aliases(command):
    """Ask the installed CLI where its aliases point. Starts no turn and sends no prompt."""
    env = cli_environment("claude", command)
    env.update(DISABLE_AUTOUPDATER="1")
    request = dict(type="control_request", request_id="kestir-models", request=dict(subtype="initialize"))
    with tempfile.TemporaryDirectory() as cwd:
        out = subprocess.run(command + ["-p", "--input-format", "stream-json", "--output-format", "stream-json",
                                        "--verbose"], input=(json.dumps(request) + "\n").encode(), env=env, cwd=cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                             creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0).stdout
    for line in out.splitlines()[:500]:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        response = msg.get("response") if isinstance(msg, dict) and msg.get("type") == "control_response" else None
        if isinstance(response, dict) and response.get("request_id") == "kestir-models":
            models = (response.get("response") or {}).get("models")
            break
    else:
        return {}
    result = {}
    for item in models if isinstance(models, list) else []:
        alias, model = item.get("value"), item.get("resolvedModel")
        if alias not in CLAUDE_ALIASES or not valid_model_id(model) or not model.startswith("claude-"):
            continue
        described = str(item.get("description") or "").split(" · ")[0].strip()
        name = _version_name(model) or (described if re.fullmatch(r"[A-Z][a-z]+ \d{1,2}(\.\d{1,2})?", described) else None)
        levels = item.get("supportedEffortLevels")
        result[alias] = dict(model=model, name=name or alias.capitalize(),
                             efforts=[l for l in CLAUDE_EFFORTS if isinstance(levels, list) and l in levels])
    return result


def cli_aliases():
    """Alias -> resolved model, real name and efforts, as the local Claude Code reports them."""
    command = cli_command("claude")
    if not command:
        return {}
    try:
        stat = Path(command[0]).resolve().stat()
        key = (command[0], stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    with _alias_lock:
        cached = _alias_cache.get("value")
        # A CLI update can move an alias to a new version, so it invalidates the reading.
        if cached is not None and _alias_cache.get("key") == key and time.monotonic() - _alias_cache["at"] < _ALIAS_TTL:
            return cached
        try:
            value = _read_cli_aliases(command)
        except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
            value = {}
        _alias_cache.update(key=key, at=time.monotonic(), value=value)
        return value


def _latest_entries(catalog, models):
    """One row per alias, named by the version that the alias runs, in catalog order.

    The local CLI is the authority. The cached catalog can be days older than the CLI.
    """
    targets = catalog["config"].get("provider_alias_targets")
    targets = targets if isinstance(targets, dict) else {}
    rows = {row["id"]: row for row, _ in models}
    live = cli_aliases()
    entries = []
    for alias in CLAUDE_ALIASES:
        target = targets.get(alias)
        target = target.get("default") if isinstance(target, dict) else None
        reading = live.get(alias)
        if reading:
            # A new version keeps the context of its predecessor until the catalog lists it.
            base = rows.get(reading["model"]) or rows.get(target) or {}
            entries.append(dict(base, id=alias, name=reading["name"], resolved=reading["model"],
                                efforts=reading["efforts"] or base.get("efforts") or list(EFFORT_LEVELS)))
        elif target in rows:
            entries.append(dict(rows[target], id=alias, resolved=target))
    order = {row["id"]: n for n, (row, _) in enumerate(models)}
    entries.sort(key=lambda e: order.get(e["resolved"], order.get((targets.get(e["id"]) or {}).get("default"), len(order))))
    return entries


def claude_aliases():
    # Remote hosts resolve aliases with their own CLI, so they keep the version-free label.
    return [{**{k: v for k, v in row.items() if k != "resolved"}, "name": row["id"].capitalize() + " · latest"}
            for row in claude_models()
            if row["id"] in CLAUDE_ALIASES] or _static_aliases()


def claude_models():
    """Only take public model fields from the active Claude Code organization's cache."""
    home = Path.home()
    profile = home / ".claude.json"
    folder = home / ".claude/cache/model-catalog"
    try:
        if profile.is_symlink() or profile.stat().st_size > 8_000_000 or folder.is_symlink():
            return _static_aliases()
        org = json.loads(profile.read_bytes())["oauthAccount"]["organizationUuid"]
        if not isinstance(org, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", org):
            return _static_aliases()
        paths = (p for p in folder.glob(org + "-*-cc.json") if not p.is_symlink() and p.is_file())
        path = max(paths, key=lambda p: p.stat().st_mtime)
        if path.stat().st_size > 2_000_000:
            return _static_aliases()
        catalog = json.loads(path.read_bytes())["catalog"]
        if catalog["surface"] != "cc":
            return _static_aliases()
        result = []
        for item in catalog["config"]["models"][:100]:
            slug = item.get("id")
            if not valid_model_id(slug) or not slug.startswith("claude-") or item.get("section") not in ("main", "overflow"):
                continue
            levels = item.get("runtime", {}).get("effort_levels") or []
            efforts = [level for level in CLAUDE_EFFORTS if level in levels]
            row = dict(id=slug, name=str(item.get("name") or slug)[:80], efforts=efforts, **model_details(item.get("runtime",{})))
            short = item.get("short_name")
            result.append((row, str(short)[:40] if isinstance(short, str) and short else row["name"]))
        latest = _latest_entries(catalog, result)
        resolved = {row["resolved"] for row in latest}
        # A pinned row that an alias already runs would repeat the same name in the picker.
        pinned = [dict(row, shadowed=True) if row["id"] in resolved else row for row, _ in result]
        return latest + pinned or _static_aliases()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return _static_aliases()


def image_parts(image):
    if not image:
        return ()
    return (image,) if isinstance(image, bytes) else tuple(image)


def codex_pngs(name, image):
    # Both SSH transports retain the legacy one-line field. Base64 never contains commas.
    return b",".join(base64.b64encode(data) for data in image_parts(image)) if name == "codex" else b""


def history_roles(history):
    return [{"role": role, "content": value} for pair in history
            for role, value in zip(("user", "assistant"), pair) if value]


def provider_request(name, text, history, image, options):
    """All hosts get identical model options. Only the host resolves its own paths."""
    if name not in ("codex", "claude"):
        raise ValueError("Invalid provider")
    permission = options.get("permission", "read-only")
    effort = effective_effort(options.get("effort", "default"))
    speed = options.get("speed", "standard")
    model = options.get("model")
    if permission not in ("read-only", "workspace-write", "bypass") or (effort != "default" and effort not in (CODEX_EFFORTS if name == "codex" else (*CLAUDE_EFFORTS, "auto"))):
        raise ValueError("Invalid run settings")
    if speed != "standard" and (name != "codex" or not model or speed not in SPEED_TIERS):
        raise ValueError("Invalid speed")
    if model and not valid_model_id(model):
        raise ValueError("Invalid model")
    if model and name == "codex" and (model.startswith("claude-") or model in CLAUDE_ALIASES):
        raise ValueError("Invalid Codex model")
    images = image_parts(image)
    # Only an explicit Run plan action can carry an earlier exchange.
    # Native chat history belongs to the provider.
    transcript = history_roles(history) if options.get("plan_from") else []
    context = None
    if name == "codex" and options.get("live_input"):
        options["role_history"] = transcript
    elif transcript:
        context = json.dumps({"history": transcript}, ensure_ascii=False)
        if options.get("run_receipt") is not None:
            options["run_receipt"]["history_mode"] = "labelled"

    if name == "codex":
        args = ["exec", "--ephemeral", "--skip-git-repo-check",
                "--ignore-user-config", "--color", "never"]
        prompt = context + "\n\n" + text if context else text
        if model:
            args.extend(["--model", model])
        if speed != "standard":
            args.extend(["-c", 'service_tier="' + SPEED_TIERS[speed] + '"'])
        if options.get("private_turn"):
            args.extend(["-c", "features.memories=false"])
        if permission == "bypass":
            args.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            args.extend(["--sandbox", permission])
        if permission == "read-only" and options.get("workspace_id", "default") == "default":
            args.extend(["-c", "features.shell_tool=false", "-c", "features.unified_exec=false"])
        if permission != "bypass":
            args.extend(["-c", 'web_search="disabled"'])
        if effort != "default":
            args.extend(["-c", 'model_reasoning_effort="' + effort + '"'])
        if options.get("request_id") or options.get("account_limits") or options.get("account_env"):
            args.append("--json")
        return args, prompt.encode()

    args = ["-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true}']
    if options.get("private_turn"):
        args[-1] = '{"disableAllHooks":true,"autoMemoryEnabled":false}'
    if permission == "read-only":
        tools = "Read,Grep,Glob" if options.get("workspace_id", "default") != "default" else ""
        args.extend(["--permission-mode", "dontAsk", "--tools", tools])
    elif permission == "workspace-write":
        args.extend(["--permission-mode", "acceptEdits", "--tools", "Read,Grep,Glob,Edit,Write"])
    else:
        args.extend(["--permission-mode", "bypassPermissions"])
    if options.get("request_id"):
        args.append("--include-partial-messages")
    if model:
        if not model.startswith("claude-") and model not in CLAUDE_ALIASES:
            raise ValueError("Invalid Claude model")
        args.extend(["--model", model])
    if effort not in ("auto", "default"):
        args.extend(["--effort", effort])
    content = [{"type": "text", "text": part} for part in (context, text) if part]
    for data in images:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                     "data": base64.b64encode(data).decode("ascii")}})
    request = {"type": "user", "message": {"role": "user", "content": content}}
    return args, (json.dumps(request) + "\n").encode()


def claude_result(output):
    # JSONL uses LF. Unicode line and paragraph separators are valid inside a string.
    for line in reversed(output.split("\n")):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "result":
            if event.get("subtype") == "success" and not event.get("is_error"):
                reply = event.get("result")
                if not isinstance(reply, str) or not reply.strip():
                    raise ProviderError("empty")
                return reply
            raise ProviderError(_failure_reason(event) or "failed")
    raise ProviderError("empty")


def native_provider(name, text, history, image, cancel, *, options=None):
    if name not in ("codex", "claude"):
        raise ValueError()
    if cancel.is_set():
        raise InterruptedError()
    try:
        if WINDOWS:
            win_provider.secure_workspace(WORKSPACE)
        else:
            WORKSPACE.mkdir(mode=0o700, parents=True, exist_ok=True)
            if WORKSPACE.is_symlink() or WORKSPACE.stat().st_uid != os.getuid():
                raise PermissionError()
            WORKSPACE.chmod(0o700)
    except (OSError, ValueError):
        raise ProviderError("workspace") from None
    options = options or {}
    cwd = Path(options.get("workspace", WORKSPACE))
    if not cwd.is_absolute() or cwd == Path(cwd.anchor) or cwd.is_symlink() or not cwd.is_dir():
        raise ProviderError("workspace")
    # Python 3.11 does not report junctions as symlinks. Check every component.
    if WINDOWS and not win_provider.check_folder(cwd):
        raise ProviderError("workspace")
    if options.get("machine", "mac") != "mac":
        raise ValueError("Wrong execution host")
    if name == "claude" and options.get("live_input") and options.get("claude_thread"):
        import run_history
        history = run_history.validate_claude(options, history)
    args, payload = provider_request(name, text, history, image, options)
    if options.get("live_input"):
        if name == "codex":
            # Only the local, explicitly unrestricted desktop run uses the app server.
            if options.get("permission") != "bypass":
                raise ValueError("Invalid live permission")
            args = ["app-server", "--listen", "stdio://"]
            payload = (payload.decode(), image)
        else:
            args.append("--replay-user-messages")
        if name == "claude" and options.get("claude_thread"):
            state = options["claude_thread"]
            args.remove("--no-session-persistence")
            args.extend(["--resume" if state.get("resume") else "--session-id", state["claude"]])
            if options.get("run_receipt") is not None and (state.get("resume") or not history):
                options["run_receipt"]["history_mode"] = "resumed" if state.get("resume") else "new"
        return _invoke([*_command(name), *args], payload, cancel, cwd, options, provider=name)
    args[:0] = _command(name)
    if name == "codex":
        with tempfile.TemporaryDirectory(dir=WORKSPACE) as directory:
            for index, data in enumerate(image_parts(image)):
                attachment = Path(directory) / f"screenshot-{index}.png"
                attachment.write_bytes(data)
                args.extend(["--image", str(attachment)])
            if image:
                args.append("--")  # Stop --image consuming the stdin marker as another path.
            return _invoke([*args, "-"], payload, cancel, cwd, options, provider=name)

    return claude_result(_invoke(args, payload, cancel, cwd, options, provider=name))
