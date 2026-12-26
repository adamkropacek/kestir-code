"""Bounded local observations for final answers. Never read files or send HTTP."""
import errno
import os
import re
import socket
import stat
import time
from urllib.parse import unquote

_LINK = re.compile(r"(?<![!\\])\[([^\[\]\n]{1,256})\]\((?:<([^<>\n]{1,2048})>|([^()<>\n]{1,2048}))\)")
_LOCAL = re.compile(r"https?://(127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})(?:[/?#][^\s<>\\]*)?", re.ASCII)
_EXAMPLE = re.compile(r"\b(?:example\w*|e\.g|for instance|quote)\b", re.I)
_MAX_FILES, _MAX_SERVERS = 12, 3


def _links(reply):
    fence = None
    for raw in reply[:65536].splitlines():
        line = raw.strip()
        if fence:
            if line.startswith(fence):
                fence = None
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            continue
        if raw.startswith(("    ", "\t")) or len(raw) > 4096:
            continue
        if line.startswith((">", "„", "“", '"', "'")):
            continue
        # A domain or folder called "example" is not a prose instruction to
        # ignore another file. Keep the conservative rule for port probes.
        target_example = _EXAMPLE.search(line)
        if target_example and _EXAMPLE.search(_LINK.sub(lambda m: m[1], line)):
            continue
        line = re.sub(r'`[^`]*`|„[^“”]*[“”]|“[^”]*”|"[^"]*"', " ", line)
        if "`" in line:
            continue
        if not target_example and _LOCAL.fullmatch(line):
            yield line
        for match in _LINK.finditer(line):
            target = match[2] or match[3]
            if not target_example or target.startswith("/"):
                yield target


def _path(target, roots):
    if not target.startswith("/") or target.startswith("//"):
        return None
    target = re.sub(r"(?:#L\d+(?:-L\d+)?|:\d+(?::\d+)?)$", "", target)
    try:
        path = unquote(target, errors="strict")
    except UnicodeError:
        return None
    if any(c in path for c in ("\\", "#", "?", "%")) or any(ord(c) < 32 for c in path):
        return None
    parts = path.split("/")[1:]
    if len(parts) > 64 or any(not part or part.startswith(".") for part in parts):
        return None
    if any(path.startswith(root + "/") for root in roots):
        return parts
    return None


def _exists(parts):
    # Anchor every lookup to an open directory, including the approved root's
    # ancestors. A path component cannot be swapped for a link between checks.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    fd = os.open("/", flags)
    try:
        for component in parts[:-1]:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        mode = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False).st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError("unsupported target")
        return True if stat.S_ISREG(mode) else None
    except FileNotFoundError:
        return False
    finally:
        os.close(fd)


def _listening(host, port, deadline, cancel):
    addresses = {"127.0.0.1": ("127.0.0.1",), "[::1]": ("::1",),
                 "localhost": ("127.0.0.1", "::1")}[host]
    for attempt in range(2):
        if attempt:
            if cancel is None:
                time.sleep(.06)
            else:
                cancel.wait(.06)
        uncertain = False
        for address in addresses:
            left = deadline - time.monotonic()
            if left <= 0 or (cancel is not None and cancel.is_set()):
                return None
            family = socket.AF_INET6 if address == "::1" else socket.AF_INET
            try:
                with socket.socket(family, socket.SOCK_STREAM) as conn:
                    conn.settimeout(min(.08, left))
                    conn.connect((address, port))
                # Even a successful first connection may race CLI teardown.
                if attempt:
                    return True
                break
            except OSError as exc:
                if exc.errno == errno.EAFNOSUPPORT and host == "localhost" and address == "::1":
                    continue
                if exc.errno != errno.ECONNREFUSED:
                    uncertain = True
    return None if uncertain else False


def check(reply, *, roots, cancel=None, requested=None):
    """Only explicit observations set booleans. A listening port proves no content."""
    result = dict(checked_files=0, checked_servers=0, check_errors=0)
    if requested and os.name == "posix":
        result["requested_file_found"] = False
    deadline = time.monotonic() + .75
    allowed = {os.fspath(root).rstrip("/") for root in roots if os.path.isabs(root)} - {""}
    files, servers = set(), set()
    for target in _links(reply or ""):
        if time.monotonic() >= deadline or (cancel is not None and cancel.is_set()):
            break
        local = _LOCAL.fullmatch(target)
        if local:
            endpoint = (local[1], int(local[2]))
            if not 0 < endpoint[1] <= 65535 or endpoint in servers or len(servers) >= _MAX_SERVERS:
                continue
            servers.add(endpoint)
            available = _listening(*endpoint, deadline, cancel)
            if available is None:
                result["check_errors"] += 1
                continue
            result["checked_servers"] += 1
            result["server_unavailable"] = result.get("server_unavailable", False) or not available
        elif os.name == "posix" and len(files) < _MAX_FILES:
            parts = _path(target, allowed)
            if not parts or tuple(parts) in files:
                continue
            files.add(tuple(parts))
            try:
                regular = _exists(parts)
            except (OSError, ValueError):
                result["check_errors"] += 1
                continue
            if regular is None:
                continue
            if regular and requested and parts[-1].casefold().endswith("." + requested):
                result["requested_file_found"] = True
            result["checked_files"] += 1
            result["missing_file"] = result.get("missing_file", False) or not regular
    return result
