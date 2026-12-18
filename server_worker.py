"""One isolated Linux worker, run from the signed app over the existing SSH session."""

import base64
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time

HOME = Path.home()
TOOLS = ("codex", "claude")
BIN_DIRS = (HOME / ".local/bin", Path("/usr/local/bin"), Path("/usr/bin"))
DEFAULT = HOME / ".local/share/kestir-core/workspace"
# Reserved worker exits, independent of provider exit codes.
INVALID_FOLDER, MISSING, TIMEOUT, FAILED, UNSUPPORTED = 41, 42, 43, 44, 45


def valid_path(value):
    return (isinstance(value, str) and 1 < len(value) <= 1024 and value.startswith("/")
            and "~" not in value and all(part not in ("", ".", "..") for part in value[1:].split("/"))
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            and value.split("/")[1] not in ("dev", "proc", "sys"))


def folder(path):
    if not valid_path(path):
        return False
    try:
        p = Path(path)
        return p.resolve(strict=True) == p and p.is_dir() and os.access(p, os.X_OK)
    except (OSError, RuntimeError, ValueError):
        return False


def installed(name):
    return next((str(directory / name) for directory in BIN_DIRS
                 if (directory / name).is_file() and os.access(directory / name, os.X_OK)), None)


def status():
    names = [name for name in TOOLS if installed(name)]
    choices = (HOME / "Projects", HOME / "projects")
    models = []
    cache = HOME / ".codex/models_cache.json"
    try:
        if "codex" in names and not cache.is_symlink() and cache.is_file() and cache.stat().st_size <= 8_000_000:
            for row in json.loads(cache.read_bytes())["models"][:100]:
                if row.get("visibility") == "list":
                    levels = [v.get("effort") for v in row.get("supported_reasoning_levels", [])]
                    tiers = [tier.get("id") for tier in row.get("service_tiers") or [] if isinstance(tier, dict)]
                    models.append(dict(id=row.get("slug"), name=row.get("display_name"), efforts=levels,
                                       additional_speed_tiers=tiers or row.get("additional_speed_tiers", [])))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return dict(providers=names, default_folder=str(DEFAULT), folders=[str(p) for p in choices if folder(str(p))], models=models)


def workspace(value):
    if value == "default":
        # Never create a directory during discovery or for a user-entered path.
        for parent in (DEFAULT.parent, DEFAULT):
            if parent.resolve() != parent:
                raise SystemExit(INVALID_FOLDER)
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077:
                raise SystemExit(INVALID_FOLDER)
        value = str(DEFAULT)
    if not folder(value):
        raise SystemExit(INVALID_FOLDER)
    os.chdir(value)
    if Path.cwd() != Path(value):
        raise SystemExit(INVALID_FOLDER)


def stop_group(process):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            time.sleep(.25)
    process.wait()


def run(request):
    name = request["provider"]
    exe = installed(name) if name in TOOLS else None
    if not exe:
        return MISSING
    if name == "claude" and "bypassPermissions" in request["args"]:
        return UNSUPPORTED
    try:
        workspace(request["workspace"])
    except OSError:
        return INVALID_FOLDER
    import pwd
    account = pwd.getpwuid(os.geteuid()).pw_name
    args = [exe, *request["args"]]
    env = dict(HOME=str(HOME), USER=account, LOGNAME=account, LANG="C.UTF-8", TERM="dumb",
               PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", DO_NOT_TRACK="1")
    with tempfile.TemporaryFile() as prompt, tempfile.TemporaryDirectory() as tmp:
        prompt.write(base64.b64decode(request["body"], validate=True))
        prompt.seek(0)
        if name == "codex":
            if request["png"]:
                for index, part in enumerate(request["png"].split(",")):
                    image = Path(tmp) / f"screenshot-{index}.png"
                    image.write_bytes(base64.b64decode(part, validate=True))
                    args += ["--image", str(image)]
                args.append("--")
            args.append("-")
        # No model starts if Stop or EOF arrived during preflight.
        if select.select([0], [], [], 0)[0] and not os.read(0, 1):
            return FAILED
        process = subprocess.Popen(args, stdin=prompt, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            # No total time limit: only a missing heartbeat, EOF or a signal ends the run.
            last = time.monotonic()
            while process.poll() is None:
                if select.select([0], [], [], .2)[0]:
                    if not os.read(0, 4096):
                        return FAILED
                    last = time.monotonic()
                if time.monotonic() - last > 30:
                    return TIMEOUT
            return FAILED if process.returncode else 0
        finally:
            if process.poll() is None:
                stop_group(process)


def main():
    os.umask(0o077)
    def disconnect(*_):
        raise SystemExit(FAILED)
    signal.signal(signal.SIGHUP, disconnect)
    signal.signal(signal.SIGTERM, disconnect)
    if os.geteuid() == 0 or os.getuid() != os.geteuid():
        return FAILED
    signal.alarm(90)
    # Claude's request wraps up to 20 MiB in base64 twice, plus text and history.
    line = sys.stdin.buffer.readline(40 * 1024 * 1024)
    if not line.endswith(b"\n"):
        return FAILED
    request = json.loads(line)
    signal.alarm(0)
    if request["action"] == "status":
        print(json.dumps(status()))
    elif request["action"] == "folder":
        print(json.dumps(folder(request["path"])))
    elif request["action"] == "run":
        return run(request)
    else:
        return FAILED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
