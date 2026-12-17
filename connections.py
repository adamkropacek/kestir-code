"""Add one verified SSH destination. Running transports keep their startup snapshot."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

import server_host

CONFIG = Path.home() / ".config/kestir-code/remotes.json"
_LOCK = threading.Lock()


class SetupError(RuntimeError):
    """Fixed messages only. The client never sees SSH output or config contents."""


def _read(path):
    if path.is_symlink():
        raise SetupError("Check the permissions on remotes.json before continuing.")
    if not path.exists():
        return {}, None
    before = path.stat()
    config = server_host._load_remotes(path)
    if not config:
        # Distinguish an intentionally empty object from an unreadable or unsafe file.
        if (not path.is_file() or before.st_uid != os.getuid() or before.st_mode & 0o077
                or before.st_size > 8192 or path.read_bytes().strip() != b"{}"):
            raise SetupError("Review the existing remotes.json file. Nothing was changed.")
    return config, (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)


def add(request):
    if not isinstance(request, dict) or set(request) != {"target", "host", "user", "port"}:
        raise SetupError("Enter a host, username and port.")
    target = request["target"]
    entry = {key: request[key] for key in ("host", "user", "port")}
    if target not in ("server", "pc") or not server_host.valid_config({target: entry}):
        raise SetupError("Use a full hostname or IPv4 address, a non-admin login and a port from 1 to 65535.")
    if not _LOCK.acquire(blocking=False):
        raise SetupError("Another connection check is in progress. Try again shortly.")
    try:
        path = CONFIG
        if path.parent.resolve() != path.parent:
            raise SetupError("Use a local settings folder without symbolic links.")
        config, version = _read(path)
        if target in config or target in server_host.REMOTES:
            raise SetupError("This destination is already set up. Reopen the app to use saved connections.")
        # No password prompts, no host enrollment, no user-controlled remote command.
        try:
            result = subprocess.run([*server_host.ssh_for(entry), "exit 0"], env=server_host._ENV,
                                    cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=9)
            if result.returncode:
                raise SetupError("Couldn’t sign in. Check the address and SSH key, and verify the host key on this Mac.")
        except (OSError, subprocess.SubprocessError):
            raise SetupError("Couldn’t reach the computer. Check the network and SSH port.") from None
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        meta = path.parent.stat()
        if path.parent.resolve() != path.parent or meta.st_uid != os.getuid() or meta.st_mode & 0o022:
            raise SetupError("Check the permissions on the settings folder.")
        with tempfile.TemporaryDirectory(dir=path.parent) as temp:
            draft = Path(temp) / "settings"
            with os.fdopen(os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
                json.dump({**config, target: entry}, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            if _read(path) != (config, version):
                raise SetupError("The settings changed during the check. Review them and try again.")
            if version is None:
                os.link(draft, path)
            else:
                os.replace(draft, path)
        return {"saved": True, "restart": True}
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, SetupError):
            raise
        raise SetupError("Couldn’t save this connection. Check your settings folder.") from None
    finally:
        _LOCK.release()
