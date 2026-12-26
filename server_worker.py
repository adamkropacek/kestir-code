"""One isolated Linux worker, run from the signed app over the existing SSH session."""

import base64
from contextlib import suppress
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import socket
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
INVALID_HISTORY = 46


def valid_session(name, sid):
    return (name in TOOLS and isinstance(sid, str)
            and bool(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", sid))
            and sid[14] == ("7" if name == "codex" else "4"))


def session_digest(name, sid, cwd):
    """Only the fingerprint of one verified native transcript may leave this host."""
    if not valid_session(name, sid) or not folder(cwd):
        return None
    try:
        if name == "codex":
            stamp = datetime.fromtimestamp(int(sid.replace("-", "")[:12], 16) / 1000)
            directory = HOME / ".codex/sessions" / stamp.strftime("%Y/%m/%d")
            path, = directory.glob("rollout-*-" + sid + ".jsonl")
        else:
            project = re.sub(r"[^a-zA-Z0-9]", "-", cwd)
            path = HOME / ".claude/projects" / project / (sid + ".jsonl")
        if path.resolve(strict=True) != path or not path.is_file():
            return None
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if stat.st_uid != os.getuid() or stat.st_size > 128 * 1024 * 1024:
                return None
            digest = hashlib.sha256()
            valid = False
            for index, line in enumerate(stream):
                if not line.endswith(b"\n"):
                    return None
                digest.update(line)
                if name == "codex":
                    if not index:
                        meta = json.loads(line)
                        payload = meta["payload"]
                        valid = (meta.get("type") == "session_meta" and payload.get("id") == sid
                                 and payload.get("cwd") == cwd)
                else:
                    row = json.loads(line)
                    if row.get("type") in ("user", "assistant") and not row.get("isSidechain"):
                        valid = (row["type"] == "assistant" and row.get("sessionId") == sid
                                 and row.get("cwd") == cwd)
            after = os.fstat(stream.fileno())
        if valid and (stat.st_size, stat.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            return digest.hexdigest()
    except (OSError, ValueError, RuntimeError, OverflowError, TypeError, KeyError, AttributeError):
        return None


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
                                       max_context_window=row.get("max_context_window"), context_window=row.get("context_window"),
                                       additional_speed_tiers=tiers or row.get("additional_speed_tiers", [])))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return dict(providers=names, default_folder=str(DEFAULT), folders=[str(p) for p in choices if folder(str(p))], models=models)


def _cpu_times():
    # Guest ticks are included in user/nice. I/O waits are idle time.
    with Path("/proc/stat").open() as stream:
        fields = stream.readline().split()
    if len(fields) < 9 or fields[0] != "cpu":
        raise ValueError
    ticks = [int(value) for value in fields[1:9]]
    return sum(ticks), ticks[3] + ticks[4]


def _network_bytes():
    counters = {}
    for line in Path("/proc/net/dev").read_text().splitlines():
        name, sep, values = line.rpartition(":")
        name = name.strip()
        if sep and name and name != "lo":
            fields = values.split()
            counters[name] = int(fields[0]), int(fields[8])
    # Count hardware (including VM devices) once, outside bridges, VLANs
    # and tunnels. Containers may only have a virtual default interface.
    selected = {name for name in counters if (Path("/sys/class/net") / name / "device").exists()}
    if not selected:
        for line in Path("/proc/net/route").read_text().splitlines():
            route = line.split()
            if len(route) >= 8 and route[1] == route[7] == "00000000" and route[0] in counters:
                selected.add(route[0])
    if selected:
        return {key: sum(counters[name][i] for name in selected)
                for i, key in enumerate(("rx_bytes", "tx_bytes"))}
    return {}


def metrics():
    """Read host counters independently so unavailable measurements stay absent."""
    data = {}
    with suppress(OSError):
        name = socket.gethostname().split(".")[0]
        if re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", name):
            data["name"] = name
    with suppress(OSError):
        cores = os.cpu_count()
        if cores:
            data["cores"] = cores
    with suppress(OSError, ValueError):
        before, idle_before = _cpu_times()
        time.sleep(0.25)
        after, idle_after = _cpu_times()
        total, idle = after - before, idle_after - idle_before
        if total > 0 and 0 <= idle <= total:
            data["cpu"] = round(100 * (total - idle) / total, 1)
    with suppress(OSError, ValueError, IndexError, KeyError):
        memory = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                memory[key] = int(value.split()[0]) * 1024
        if memory["MemTotal"] > 0:
            data["memory_total"] = memory["MemTotal"]
            if 0 <= memory["MemAvailable"] <= memory["MemTotal"]:
                data["memory_used"] = memory["MemTotal"] - memory["MemAvailable"]
    with suppress(OSError):
        disk = shutil.disk_usage("/")
        data.update(disk_total=disk.total, disk_used=disk.used)
    with suppress(OSError, ValueError, IndexError, OverflowError):
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        if uptime >= 0:
            data["uptime"] = int(uptime)
    with suppress(OSError, ValueError, IndexError):
        data.update(_network_bytes())
    return data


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
    if "resume" in request:
        actual = session_digest(name, request["resume"], str(Path.cwd()))
        if not actual or actual != request.get("expected"):
            return INVALID_HISTORY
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
    elif request["action"] == "metrics":
        print(json.dumps(metrics()))
    elif request["action"] == "folder":
        print(json.dumps(folder(request["path"])))
    elif request["action"] == "digest":
        cwd = request["workspace"]
        print(json.dumps(session_digest(request["provider"], request["sid"],
                                        str(DEFAULT) if cwd == "default" else cwd)))
    elif request["action"] == "run":
        return run(request)
    else:
        return FAILED
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
