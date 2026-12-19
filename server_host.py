"""Desktop transport for the one configured Linux host. Never retry a turn on another host."""

import base64
import json
import os
import re
import stat
from pathlib import Path
import shlex
import subprocess

import providers
import server_worker as worker


# Read once for all transports. A running session never switches destinations
# because a settings file changed between a status check and a queued turn.
def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate setting")
    return result


def _hostname(value):
    return (isinstance(value, str) and len(value) <= 253 and "." in value and
            all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
                for part in value.split(".")))


def _load_remotes(path):
    if os.name != "posix":
        return {}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(fd)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_mode & 0o077 or meta.st_size > 8192):
                return {}
            config = json.loads(stream.read(8193), object_pairs_hook=_unique)
        return config if valid_config(config) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def valid_config(config):
    if not isinstance(config, dict) or set(config) - {"pc", "server", "loops_host"}:
        return False
    for key, entry in config.items():
        if key == "loops_host":
            if not _hostname(entry):
                return False
            continue
        if not isinstance(entry, dict) or set(entry) - {"host", "user", "port"}:
            return False
        user, port = entry.get("user"), entry.get("port", 22)
        if (not _hostname(entry.get("host")) or not isinstance(user, str)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", user)
                or user.lower() in {"root", "administrator"}
                or type(port) is not int or not 1 <= port <= 65535):
            return False
    return True


REMOTES = _load_remotes(Path.home() / ".config/kestir-code/remotes.json")
_ENV = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"}


def ssh_command(target, error):
    entry = REMOTES.get(target)
    if not entry:
        raise error("Remote access is not configured. See REMOTES.md.")
    return ssh_for(entry)


def ssh_for(entry):
    # Do not let SSH aliases, proxies, or an existing multiplexed connection
    # redirect a request. Require a previously verified host key.
    return ["/usr/bin/ssh", "-F", "/dev/null", "-T", "-a", "-x", "-S", "none",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
            "-o", "ClearAllForwardings=yes", "-o", "PermitLocalCommand=no", "-o", "ConnectTimeout=4",
            "-o", "ConnectionAttempts=1", "-o", "ServerAliveInterval=8", "-o", "ServerAliveCountMax=2",
            "-p", str(entry.get("port", 22)), "-l", entry["user"], entry["host"]]


_OFFLINE = "Can't reach the server. Check the server connection, then try again."
_FOLDER = "Choose an existing absolute folder on the server without symbolic links."
_CLI = "The server returned no reply. Check the selected CLI and its sign-in on the server."
CLAUDE_ROOT = "Claude cannot use Bypass on the server. Choose Read-only or Workspace write."
_ERRORS = {255: _OFFLINE, worker.INVALID_FOLDER: _FOLDER, worker.MISSING: "The selected CLI is missing on the server.",
           worker.TIMEOUT: "The server lost its connection to this computer. Check for changes before retrying.",
           worker.UNSUPPORTED: CLAUDE_ROOT}
valid_path = worker.valid_path


class ServerError(RuntimeError):
    """Only predefined messages may enter the conversation."""


def _command():
    # The remote command is constant. Folder names, arguments, prompts and PNGs only use stdin.
    program = Path(worker.__file__).read_text(encoding="utf-8")
    return [*ssh_command("server", ServerError), "exec /usr/bin/python3 -I -B -u -c " + shlex.quote(program)]


def _packet(**values):
    return json.dumps(values, separators=(",", ":")).encode("ascii") + b"\n"


def _query(**values):
    try:
        result = subprocess.run(_command(), input=_packet(**values), cwd="/", env=_ENV, timeout=9,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        return json.loads(result.stdout)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise ServerError(_OFFLINE) from None


def check_folder(path):
    return valid_path(path) and _query(action="folder", path=path) is True


def metrics():
    data = _query(action="metrics")
    if not isinstance(data, dict):
        raise ServerError(_OFFLINE)
    return data


def status():
    empty = dict(online=False, providers=[], models=[], folders=[])
    try:
        data = _query(action="status")
    except ServerError:
        if "server" not in REMOTES:
            empty["configured"] = False
        return empty
    if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in ("providers", "models", "folders")):
        return empty
    names = [name for name in worker.TOOLS if name in data["providers"]]
    folders = [p for p in data["folders"][:20] if valid_path(p)]
    models = []
    for row in data["models"][:100] if "codex" in names else []:
        if not isinstance(row, dict) or not providers.valid_model_id(row.get("id")):
            continue
        levels = row.get("efforts")
        efforts = [s for s in providers.CODEX_EFFORTS if isinstance(levels, list) and s in levels]
        if efforts:
            name = row.get("name")
            label = name[:80] if isinstance(name, str) and name else row["id"]
            models.append(dict(id=row["id"], name=label, efforts=efforts, **providers.speed_options(row)))
    result = dict(online=True, providers=names, folders=folders, models=models)
    if "server" in REMOTES:
        result["machine_label"] = REMOTES["server"]["host"]
    if valid_path(data.get("default_folder")):
        result["default_folder"] = data["default_folder"]
    return result


def _invoke(payload, cancel, options):
    if cancel.is_set():
        raise InterruptedError()
    with subprocess.Popen(_command(), cwd="/", env=_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            return providers._stream(process, payload, options, cancel,
                                     idle_timeout=providers.LOCAL_IDLE_TIMEOUT, heartbeat=5)
        except providers.ProviderError:
            if process.poll() in _ERRORS:
                raise ServerError(_ERRORS[process.returncode]) from None
            raise
        finally:
            # Close this SSH channel only. EOF stops its worker, missed heartbeats cover network loss.
            if process.poll() is None:
                try:
                    process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def remote_request(machine, name, text, history, image, opts):
    """SSH never shares a local Codex thread, live channel or host-side guard."""
    if name == "codex":
        allowed = ("workspace", "workspace_id", "permission", "model", "effort", "speed",
                   "request_id", "chat_id", "run_receipt", "on_plan")
        plan = opts.get("plan_instructions")
        opts = {key: opts[key] for key in allowed if key in opts}
        if plan and not opts.get("review_only"):
            opts["work_instructions"] = plan
        opts["machine"] = machine
    args, body = providers.provider_request(name, text, history, image, opts)
    if name == "codex":
        if "features.hooks=false" not in args:
            args.extend(["-c", "features.hooks=false"])
        if "--json" not in args:
            args.append("--json")
    return args, body, opts


def run(name, text, history, image, cancel, *, options=None):
    opts = dict(options or {})
    path = opts.get("workspace", "default")
    if path != "default" and not valid_path(path):
        raise ServerError(_FOLDER)
    if name == "claude" and opts.get("permission") == "bypass":
        raise ServerError(CLAUDE_ROOT)
    opts["workspace_id"] = "default" if path == "default" else "server"
    args, body, opts = remote_request("server", name, text, history, image, opts)
    payload = _packet(action="run", provider=name, workspace=path, args=args,
                      body=base64.b64encode(body).decode(), png=providers.codex_pngs(name, image).decode("ascii"))
    try:
        result = _invoke(payload, cancel, opts)
        return providers.claude_result(result) if name == "claude" else result.strip()
    except (ServerError, InterruptedError, providers.ProviderError):
        raise
    except OSError:
        raise ServerError(_OFFLINE) from None
    except (ValueError, KeyError, RuntimeError):
        raise ServerError(_CLI) from None
