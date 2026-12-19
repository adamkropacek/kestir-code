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
INITIAL_EFFORT = "medium"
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
        "limit": "The provider reached a usage limit. Check the account on the selected computer before retrying.",
        "context": "The message and its history exceed the model's context window. Shorten the message or start a new chat.",
        "unavailable": "The provider is temporarily unavailable. Check for file changes before retrying.",
    }

    def __init__(self, reason):
        self.reason = reason
        super().__init__(self.messages.get(reason, self.messages["failed"]))


def effective_effort(value):
    # Older chats use "default" to delegate the decision to the CLI.
    return INITIAL_EFFORT if value == "default" else value


_ERROR_CODES = {
    "authentication_failed": "auth", "authentication_error": "auth", "invalid_api_key": "auth",
    "unauthorized": "auth", "rate_limit": "limit", "rate_limit_error": "limit",
    "rate_limit_exceeded": "limit", "usage_limit_reached": "limit", "insufficient_quota": "limit",
    "context_length_exceeded": "context", "context_window_exceeded": "context",
    "overloaded_error": "unavailable", "server_error": "unavailable",
}


def _failure_reason(record):
    """Only recognize structured provider codes. Never echo diagnostics or parse user prose."""
    error = record.get("error")
    if isinstance(error, dict):
        error = error.get("code") or error.get("type")
    return _ERROR_CODES.get(error) if isinstance(error, str) else None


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
        reason = None
        try:
            total = 0
            while line := process.stdout.readline(2_000_001):
                total += len(line)
                if len(line) > 2_000_000 or total > 64_000_000:
                    raise ValueError("Provider output limit")
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(record, dict):
                    continue
                if record.get("type"):
                    last_activity = time.monotonic()
                if record.get("type") == "rate_limit_event" and options.get("on_limits"):
                    options["on_limits"](record.get("rate_limit_info"))
                progress(options, record)
                kind = record.get("type")
                if kind in ("assistant", "error", "turn.failed", "result"):
                    reason = _failure_reason(record) or reason
                if kind == "turn.failed":
                    raise ProviderError(reason or "failed")
                if kind == "result":
                    if record.get("is_error") or record.get("subtype") != "success":
                        raise ProviderError(reason or "failed")
                    lines[:] = [line.decode()]
                elif kind == "item.completed":
                    item = record.get("item", {})
                    if item.get("type") == "agent_message":
                        lines[:] = [item["text"]]
            if reason and not lines:
                raise ProviderError(reason)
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


def _terminate(process):
    if WINDOWS:
        # Always end the whole job: descendants may outlive a finished CLI.
        process.terminate_tree()
        return
    if process.poll() is None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
                process.wait(timeout=1)
                break
            except ProcessLookupError:
                break
            except subprocess.TimeoutExpired:
                continue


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
        try:
            if options.get("live_input"):
                import live_run
                return live_run.run(process, provider, payload, options, cancel)
            if options.get("request_id"):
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
        finally:
            _terminate(process)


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
                                   efforts=efforts, **speed_options(row)))
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def claude_aliases():
    # Stable CLI aliases if the selected host has no account-specific catalog.
    return [dict(id=alias, name=alias.capitalize(), efforts=list(EFFORT_LEVELS))
            for alias in ("opus", "sonnet", "haiku")]


def claude_models():
    """Only take public model fields from the active Claude Code organization's cache."""
    home = Path.home()
    profile = home / ".claude.json"
    folder = home / ".claude/cache/model-catalog"
    try:
        if profile.is_symlink() or profile.stat().st_size > 8_000_000 or folder.is_symlink():
            return claude_aliases()
        org = json.loads(profile.read_bytes())["oauthAccount"]["organizationUuid"]
        if not isinstance(org, str) or not re.fullmatch(r"[a-fA-F0-9-]{36}", org):
            return claude_aliases()
        paths = (p for p in folder.glob(org + "-*-cc.json") if not p.is_symlink() and p.is_file())
        path = max(paths, key=lambda p: p.stat().st_mtime)
        if path.stat().st_size > 2_000_000:
            return claude_aliases()
        catalog = json.loads(path.read_bytes())["catalog"]
        if catalog["surface"] != "cc":
            return claude_aliases()
        result = []
        for item in catalog["config"]["models"][:100]:
            slug = item.get("id")
            if not valid_model_id(slug) or not slug.startswith("claude-") or item.get("section") not in ("main", "overflow"):
                continue
            levels = item.get("runtime", {}).get("effort_levels") or []
            efforts = [level for level in CLAUDE_EFFORTS if level in levels]
            result.append(dict(id=slug, name=str(item.get("name") or slug)[:80], efforts=efforts))
        return result or claude_aliases()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return claude_aliases()


def image_parts(image):
    if not image:
        return ()
    return (image,) if isinstance(image, bytes) else tuple(image)


def codex_pngs(name, image):
    # Both SSH transports retain the legacy one-line field. Base64 never contains commas.
    return b",".join(base64.b64encode(data) for data in image_parts(image)) if name == "codex" else b""


def persistent_run(name, options):
    # Persistent is a per-run mode, independent of the chat's normal effort picker.
    return (name == "codex" and options.get("workflow") == "run"
            and options.get("machine") == "mac" and not WINDOWS
            and options.get("model") == "gpt-6.3-astra")


def history_roles(history):
    return [{"role": role, "content": value} for pair in history
            for role, value in zip(("user", "assistant"), pair) if value]


def history_prompt(transcript, prompt):
    return ("Previous conversation as JSON with original roles. Earlier actions may already have occurred.\n"
            + json.dumps(transcript, ensure_ascii=False) + "\n\nCurrent user message:\n" + prompt)


def provider_request(name, text, history, image, options):
    """All hosts get identical model options. Only the host resolves its own paths."""
    if name not in ("codex", "claude"):
        raise ValueError("Invalid provider")
    permission = options.get("permission", "read-only")
    effort = effective_effort(options.get("effort", "default"))
    speed = options.get("speed", "standard")
    model = options.get("model")
    if permission not in ("read-only", "workspace-write", "bypass") or effort not in (CODEX_EFFORTS if name == "codex" else (*CLAUDE_EFFORTS, "auto")):
        raise ValueError("Invalid run settings")
    if speed != "standard" and (name != "codex" or not model or speed not in SPEED_TIERS):
        raise ValueError("Invalid speed")
    if model and not valid_model_id(model):
        raise ValueError("Invalid model")
    if model and name == "codex" and (model.startswith("claude-") or model in ("opus", "sonnet", "haiku")):
        raise ValueError("Invalid Codex model")
    images = image_parts(image)
    prompt = text.strip() or ("Describe the attached screenshots." if len(images) > 1 else "Describe the attached screenshot.")
    instructions = options.get("work_instructions", "")
    if history:
        transcript = history_roles(history)
        if name == "codex" and options.get("live_input"):
            options["role_history"] = transcript
        else:
            prompt = history_prompt(transcript, prompt)
            if options.get("run_receipt") is not None:
                options["run_receipt"]["history_mode"] = "labelled"

    if name == "codex":
        args = ["exec", "--ephemeral", "--skip-git-repo-check",
                "--ignore-user-config", "--color", "never"]
        if instructions and not options.get("live_input"):
            args.extend(["-c", "developer_instructions=" + json.dumps(instructions, ensure_ascii=False)])
        if model:
            args.extend(["--model", model])
        if speed != "standard":
            args.extend(["-c", 'service_tier="' + SPEED_TIERS[speed] + '"'])
        if permission == "bypass":
            args.append("--dangerously-bypass-approvals-and-sandbox")
        else:
            args.extend(["--sandbox", permission])
        if permission == "read-only" and options.get("workspace_id", "default") == "default":
            args.extend(["-c", "features.shell_tool=false", "-c", "features.unified_exec=false"])
        if permission != "bypass":
            args.extend(["-c", 'web_search="disabled"'])
        if persistent_run(name, options):
            effort = "persistent"
        args.extend(["-c", 'model_reasoning_effort="' + effort + '"'])
        if options.get("request_id"):
            args.append("--json")
        return args, prompt.encode()

    args = ["-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true}']
    if instructions and not options.get("live_input"):
        args.extend(["--append-system-prompt", instructions])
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
        if not model.startswith("claude-") and model not in ("opus", "sonnet", "haiku"):
            raise ValueError("Invalid Claude model")
        args.extend(["--model", model])
    if effort != "auto":
        args.extend(["--effort", effort])
    content = [{"type": "text", "text": prompt}]
    for data in images:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                     "data": base64.b64encode(data).decode("ascii")}})
    request = {"type": "user", "message": {"role": "user", "content": content}}
    return args, (json.dumps(request) + "\n").encode()


def claude_result(output):
    for line in reversed(output.splitlines()):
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
    args, payload = provider_request(name, text, history, image, options)
    if options.get("live_input"):
        if name == "codex":
            # Only the local, explicitly unrestricted desktop run uses the app server.
            if options.get("permission") != "bypass":
                raise ValueError("Invalid live permission")
            args = ["app-server", "--listen", "stdio://"]
            payload = (payload.decode(), image)
        else:
            args.extend(["--replay-user-messages", "--append-system-prompt",
                         "For multi-step work, keep a short task list updated with the available task tools. "
                         "When delegating, name each subagent after its topic in one or two words."])
            args[-1] += "\n" + options.get("work_instructions", "")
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
            return _invoke([*args, "-"], payload, cancel, cwd, options, provider=name).strip()

    return claude_result(_invoke(args, payload, cancel, cwd, options, provider=name))
