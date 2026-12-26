"""Read-only view of one user-chosen folder: list, preview and Git changes.

Paths are walked one component at a time without following links, so a request
cannot leave the root. Every failure is a ValueError with a fixed, safe message.
File contents are not scanned for secrets; only names are filtered.
"""

import base64
import os
import re
import selectors
import signal
import stat
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager, suppress
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

MAX_PATH = 1024
MAX_SCAN, MAX_ENTRIES, LIST_SECONDS = 20_000, 2_000, 5
MAX_TEXT, MAX_BINARY = 1024 * 1024, 10 * 1024 * 1024
MAX_STATUS, MAX_DIFF, MAX_CHANGES, GIT_SECONDS = 4 * 1024 * 1024, 1024 * 1024, 500, 10

INVALID = "Invalid path."
WITHHELD = "Hidden and sensitive items are not available."
UNAVAILABLE = "Path is not available."
UNSUPPORTED = "This file type cannot be previewed."
GIT_FAILED = "Git could not read this repository."
GIT_UNSUPPORTED = "This Git repository layout is not supported."

DATALESS = 0x40000000  # macOS SF_DATALESS: reading the item would download it from the cloud.
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

# Matched against whole words of a name, so "keys.json" is withheld and "keyboard.js" is not.
SECRET_WORDS = frozenset("""token tokens key keys heslo hesla klic klice kubeconfig passphrase pem p8 p12 pfx jks
                            keystore kdbx ppk keychain gpg ovpn tfstate tfvars""".split())
SECRET_PARTS = ("secret", "passw", "credential", "apikey", "privatekey", "serviceaccount")
SECRET_STARTS = ("idrsa", "iddsa", "idecdsa", "ided25519")
VISUAL = (*IMAGE_TYPES, ".css", ".scss")  # "key-visual.png", "tokens.css"

# /usr/bin/git is left out: it is a shim that can open an install dialog or demand the Xcode licence.
GIT_BINARIES = ("/Library/Developer/CommandLineTools/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git")
GIT_ENV = {
    "PATH": "/usr/bin:/bin", "HOME": "/var/empty", "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_ATTR_NOSYSTEM": "1",
    "GIT_OPTIONAL_LOCKS": "0",  # Never rewrite the index.
    "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_TERMINAL_PROMPT": "0",
    "GIT_LITERAL_PATHSPECS": "1",
}
GIT_CONFIG = {
    "core.fsmonitor": "false", "core.hooksPath": "/dev/null", "core.attributesFile": "/dev/null",
    "core.excludesFile": "/dev/null", "core.quotePath": "false", "core.bigFileThreshold": "8m",
    "diff.orderFile": os.devnull, "core.untrackedCache": "false",
}
EMPTY_TREE = {40: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
              64: "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"}


def get_workspace(root: Path, action: str, path: str = "") -> dict:
    run = {"list": _list, "preview": _preview, "git": _git}.get(action) if isinstance(action, str) else None
    if run is None:
        raise ValueError("Unknown action.")
    if not isinstance(root, Path) or not root.is_absolute() or "\0" in str(root):
        raise ValueError("Choose a workspace folder first.")
    if not isinstance(path, str) or path.startswith("/"):
        raise ValueError(INVALID)
    if action in ("list", "git"):
        path = path.removesuffix("/")  # Git reports a new folder as "name/".
    parts = path.split("/") if path else []
    if len(path) > MAX_PATH or any(part in ("", ".", "..") or "\0" in part for part in parts):
        raise ValueError(INVALID)
    if not all(map(_allowed, parts)):
        raise ValueError(WITHHELD)
    try:
        if os.name == "nt":
            from windows import files
            if any("\\" in name or ":" in name for name in parts):
                raise ValueError(INVALID)
            with files.walk(root, [], True):
                return run(root, parts)
        return run(root.resolve(strict=True), parts)
    except (OSError, RuntimeError):
        raise ValueError(UNAVAILABLE) from None


def _allowed(name, *, visual=True):
    # Control, invisible and undecodable characters can disguise a name or break the JSON reply.
    if not name or name.startswith(".") or any(unicodedata.category(char) in ("Cc", "Cf", "Cs") for char in name):
        return False
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    if re.search(r"\.env(\.|$)", plain.lower()):
        return False
    if visual and plain.lower().endswith(VISUAL):
        return True
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", plain).lower()
    words = re.findall(r"[a-z0-9]+", words)
    joined = "".join(words)
    return not (SECRET_WORDS.intersection(words) or SECRET_WORDS.intersection(w.rstrip("0123456789") for w in words) or
                joined.startswith(SECRET_STARTS) or any(part in joined for part in SECRET_PARTS))


def _shown(info):
    if os.name == "nt" and info.st_file_attributes & (0x400 | 0x1000 | 0x6):
        return False
    return (not getattr(info, "st_flags", 0) & stat.UF_HIDDEN and
            (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)))


@contextmanager
def _walk(root, parts, directory, *, pin_root=False, same_device=False):
    if os.name == "nt":
        from windows import files
        with files.walk(root, parts, directory) as handle:
            yield handle
        return
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    current = os.open(root.anchor if pin_root else root, flags | os.O_DIRECTORY)
    try:
        if pin_root:
            # Reopen even the registered/view root without following a swapped ancestor.
            for name in root.parts[1:]:
                if same_device and getattr(os.stat(name, dir_fd=current, follow_symlinks=False), "st_flags", 0) & DATALESS:
                    raise ValueError(UNAVAILABLE)
                child = os.open(name, flags | os.O_DIRECTORY, dir_fd=current)
                os.close(current)
                current = child
        device = os.fstat(current).st_dev if same_device else None
        for index, name in enumerate(parts):
            folder = directory or index < len(parts) - 1
            expected = stat.S_ISDIR if folder else stat.S_ISREG
            info = os.stat(name, dir_fd=current, follow_symlinks=False)
            if not _shown(info) or not expected(info.st_mode) or (same_device and info.st_dev != device):
                raise ValueError(UNAVAILABLE)
            if getattr(info, "st_flags", 0) & DATALESS:
                raise ValueError("This item is not downloaded to this computer.")
            child = os.open(name, flags | (os.O_DIRECTORY if folder else 0), dir_fd=current)
            os.close(current)
            current = child
            opened = os.fstat(current)
            if not expected(opened.st_mode) or (same_device and (
                    not os.path.samestat(info, opened) or not _shown(opened) or getattr(opened, "st_flags", 0) & DATALESS)):
                raise ValueError(UNAVAILABLE)
        yield current
    finally:
        os.close(current)


def _image_target(source):
    # One complete Markdown image, with the same bounded look-ahead as markdown.js.
    match = re.fullmatch(r"!\[[^\[\]\r\n]{0,400}\]\(([^\r\n]{1,2048})\)", source)
    if not match:
        raise ValueError(INVALID)
    target = match[1].strip()
    depth = 0
    for char in target:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(INVALID)
    if depth:
        raise ValueError(INVALID)
    target = re.sub(r'\s+"[^"]*"$', "", target)
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    target = unquote(re.sub(r"^file://(?=/)", "", target, flags=re.I), errors="strict")
    if (not target or len(target) > MAX_PATH or target.startswith("//") or target.endswith("/")
            or any(c in target for c in "\\:<>?#") or (target.startswith("~") and not target.startswith("~/"))):
        raise ValueError(INVALID)
    return target


def reply_image(root, source, default):
    """Preview just the authorized local image without granting access to its directory."""
    home = Path.home()
    target = _image_target(source)
    path = home / target[2:] if target.startswith("~/") else root / target
    parts = path.relative_to(home).parts
    mime = IMAGE_TYPES.get(path.suffix.lower())
    if not mime or not parts or not all(_allowed(name, visual=False) for name in parts):
        raise ValueError(WITHHELD)
    # The OS hides Library/AppData. Allow that one ancestor only for the app's
    # own workspace, still pinning every component without following links.
    if parts[0] == ("AppData" if os.name == "nt" else "Library") and path.is_relative_to(default):
        home, parts = home / parts[0], parts[1:]
    with _walk(home, parts, False, pin_root=True, same_device=True) as fd, open(fd, "rb", buffering=0, closefd=False) as file:
        info = os.fstat(fd)
        if info.st_nlink != 1 or info.st_size > MAX_BINARY or getattr(info, "st_flags", 0) & DATALESS:
            raise ValueError(UNAVAILABLE)
        header = file.read(12)
        if _signature(header) != ("image", mime):
            raise ValueError(UNSUPPORTED)
        data = header + file.read(max(0, info.st_size - len(header)) + 1)
        if len(data) != info.st_size:
            raise ValueError(UNAVAILABLE)
    return {"path": str(path), "kind": "image", "content": base64.b64encode(data).decode(), "mime": mime}


@contextmanager
def open_video(root, path):
    """Keep the validated descriptor open for one response, never between requests."""
    if (os.name == "nt" or not root.is_absolute() or ".." in root.parts or not root.name
            or not isinstance(path, str) or not path or len(path) > MAX_PATH or "\\" in path or ":" in path):
        raise ValueError(INVALID)
    parts = path.split("/")
    if not all(map(_allowed, parts)):
        raise ValueError(WITHHELD)
    mime = VIDEO_TYPES.get(Path(path).suffix.lower())
    if not mime:
        raise ValueError(UNSUPPORTED)
    if sys.platform == "darwin" and root.parts[1] in ("tmp", "var"):
        root = Path("/private", *root.parts[1:])
    with _walk(root, parts, False, pin_root=True) as fd:
        info = os.fstat(fd)
        if info.st_nlink != 1 or not _shown(info) or getattr(info, "st_flags", 0) & DATALESS:
            raise ValueError(UNAVAILABLE)
        # ISO BMFF file type box. Exclude still images, audio-only brands and arbitrary files.
        header = os.pread(fd, 16, 0)
        length = int.from_bytes(header[:4], "big")
        if (len(header) != 16 or header[4:8] != b"ftyp" or not 16 <= length <= info.st_size
                or length % 4 or not re.fullmatch(rb"isom|iso[2-9]|mp4[12]|avc1|M4V |M4VH|M4VP|qt  |dash|MSNV", header[8:12])):
            raise ValueError(UNSUPPORTED)
        identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        yield fd, mime, identity


def working_files(root, activity):
    """Verify tool paths against the currently displayed root without reading file contents."""
    rows, seen = [], set()
    for cwd, path, operation, running in sorted(activity, key=lambda a: not a[3]):
        try:
            target = Path.home() / path[2:] if path.startswith("~/") else cwd / path
            parts = target.relative_to(root).parts
            relative = "/".join(parts)
            if not parts or relative in seen or ".." in parts or not _permitted(relative):
                continue
            seen.add(relative)
            if len(seen) > 96:
                break
            with _walk(root, parts, False, pin_root=True) as file:
                if os.fstat(file).st_nlink != 1:
                    continue
            rows.append(dict(path=relative, operation=operation, running=running))
            if len(rows) == 24:
                break
        except (ValueError, OSError, RuntimeError):
            continue  # Disappeared, hidden, a link, off-device or outside the view.
    return rows


def _list(root, parts):
    entries, truncated, deadline = [], False, time.monotonic() + LIST_SECONDS
    with _walk(root, parts, True) as folder, os.scandir(folder) as scan:
        for count, entry in enumerate(scan):
            if count >= MAX_SCAN or time.monotonic() > deadline:
                truncated = True
                break
            if not _allowed(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue  # Removed while listing.
            if _shown(info):
                is_dir = stat.S_ISDIR(info.st_mode)
                entries.append({"name": entry.name, "path": "/".join([*parts, entry.name]),
                                "dir": is_dir, "size": 0 if is_dir else info.st_size})
    entries.sort(key=lambda item: (not item["dir"], item["name"].casefold(), item["name"]))
    return {"entries": entries[:MAX_ENTRIES], "path": "/".join(parts),
            "truncated": truncated or len(entries) > MAX_ENTRIES}


class _PageAssets(HTMLParser):
    """Collect a bounded set of local presentation files, never executable code.

    Asset keys are literal HTML/CSS references. The client never needs file
    system paths or a general file-serving URL in the sandboxed document.
    """
    css_url = re.compile(r"""url\(\s*["']?([^"'()\r\n]{1,1024}?)["']?\s*\)""", re.I)
    fonts = {".woff2": b"wOF2", ".woff": b"wOFF"}

    def __init__(self, root, folder):
        super().__init__()
        self.root, self.folder = root, folder
        self.remaining, self.tries = MAX_BINARY, 96
        self.sheets, self.images = {}, {}
        self.in_style = False

    def load(self, ref, base, sheet=False):
        if not ref or len(ref) > MAX_PATH or not self.tries or not self.remaining:
            return
        self.tries -= 1
        path = unquote(re.split("[?#]", ref.strip(), 1)[0])
        if not path or path.startswith("/") or ":" in path or "\\" in path:
            return
        # A stylesheet in css/ can use ../img/, but never leave the HTML folder.
        parts = list(base)
        for name in path.split("/"):
            if name == ".":
                continue
            if name == ".." and parts:
                parts.pop()
            elif _allowed(name):
                parts.append(name)
            else:
                return
        if not parts or len("/".join(self.folder + parts)) > MAX_PATH:
            return
        suffix = os.path.splitext(parts[-1])[1].lower()
        if sheet and suffix != ".css":
            return
        if not sheet and suffix not in (*IMAGE_TYPES, *self.fonts, ".svg", ".gif"):
            return
        limit = min(self.remaining, MAX_TEXT if sheet else MAX_BINARY)
        try:
            with _walk(self.root, self.folder + parts, False, pin_root=True, same_device=True) as fd:
                info = os.fstat(fd)
                if info.st_nlink != 1 or info.st_size > limit:
                    return
                with open(fd, "rb", closefd=False) as f:
                    data = f.read(limit + 1)
            if not data or len(data) > limit:
                return
            self.remaining -= len(data)
            if sheet:
                css = data.decode("utf-8-sig")
                urls = {}
                self.scan(css, parts[:-1], urls)
                return {"css": css, "urls": urls}
            if suffix in self.fonts and data.startswith(self.fonts[suffix]):
                mime = "font/" + suffix[1:]
            elif suffix == ".svg" and b"<svg" in data[:1024]:
                mime = "image/svg+xml"
            elif suffix == ".gif" and data.startswith((b"GIF87a", b"GIF89a")):
                mime = "image/gif"
            else:
                kind, mime = _signature(data)
                if kind != "image":
                    return
            return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")
        except (OSError, ValueError, RuntimeError):
            return

    def scan(self, css, base, urls):
        for match in self.css_url.finditer(css):
            if not self.tries:
                break
            ref = match[1].strip()
            if ref not in urls and (asset := self.load(ref, base)):
                urls[ref] = asset

    def handle_starttag(self, tag, attrs):
        if not self.tries:
            return
        attrs = dict(attrs)
        if tag == "link" and "stylesheet" in (attrs.get("rel") or "").lower().split():
            ref = attrs.get("href")
            if ref not in self.sheets and (sheet := self.load(ref, [], True)):
                self.sheets[ref] = sheet
        if tag == "img":
            ref = attrs.get("src")
            if ref not in self.images and (asset := self.load(ref, [])):
                self.images[ref] = asset
        if attrs.get("style"):
            self.scan(attrs["style"], [], self.images)
        self.in_style = tag == "style"

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            self.scan(data, [], self.images)


def _preview(root, parts):
    if not parts:
        raise ValueError(INVALID)
    suffix = os.path.splitext(parts[-1])[1].lower()
    binary = suffix in IMAGE_TYPES or suffix == ".pdf"
    word = suffix == ".docx"
    limit = MAX_BINARY if binary or word else MAX_TEXT
    with _walk(root, parts, False, pin_root=word) as handle, open(handle, "rb", closefd=False) as file:
        info = os.fstat(handle)
        if word and info.st_nlink != 1:
            raise ValueError(UNAVAILABLE)
        data = file.read(limit + 1) if info.st_size <= limit else None
    if data is None or len(data) > limit:
        raise ValueError("File is too large to preview.")
    if word:
        from output_preview import docx_preview
        kind, mime, content = "html", "text/html", docx_preview(data)
    elif binary:
        kind, mime = _signature(data)
        if (kind == "pdf") != (suffix == ".pdf"):
            raise ValueError(UNSUPPORTED)
        content = base64.b64encode(data).decode()
    else:
        kind, mime = ("html", "text/html") if suffix in (".html", ".htm") else ("text", "text/plain")
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError(UNSUPPORTED) from None
        if "\0" in content:
            raise ValueError(UNSUPPORTED)
    result = {"path": "/".join(parts), "kind": kind, "content": content, "mime": mime}
    if kind == "html" and not word:
        assets = _PageAssets(root, parts[:-1])
        with suppress(ValueError, AssertionError):
            assets.feed(content)
            assets.close()
        if assets.sheets or assets.images:
            result["assets"] = {"sheets": assets.sheets, "images": assets.images}
    return result


def _signature(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "image/webp"
    if data.startswith(b"%PDF-"):
        return "pdf", "application/pdf"
    raise ValueError(UNSUPPORTED)


def _git(root, parts):
    with _walk(root, parts, True, pin_root=True, same_device=True):
        selected = root.joinpath(*parts)
        device = selected.stat().st_dev
        deadline = time.monotonic() + GIT_SECONDS
        for repository in (selected, *selected.parents):
            if repository.stat().st_dev != device:
                break
            # Stop at the first marker, including unsupported worktrees. Never
            # fall back to a different project when a nested repository is unsafe.
            if _check_repository(repository / ".git", deadline):
                return _git_changes(root, repository, deadline)
    raise ValueError("This folder is not a Git repository.")


def explorer_status(root):
    """Return only badges, never a diff. Do not search above the folder or recurse into other repositories."""
    try:
        deadline = time.monotonic() + 3
        with _walk(root, [], True, pin_root=True):
            if _check_repository(root / ".git", deadline):
                return _git_changes(root, root, deadline, status_only=True)
    except (ValueError, OSError, RuntimeError):
        pass
    return []


def _git_changes(root, repository, deadline, *, status_only=False):
    binaries = GIT_BINARIES
    if os.name == "nt":
        from windows import files
        binaries = files.git_paths()
    binary = next((item for item in binaries if os.access(item, os.X_OK)), None)
    if binary is None:
        raise ValueError("Git is not available.")
    # Git's porcelain paths start at the repository, whereas the file browser
    # starts at root. Keep both the pathspec and the process in their intersection.
    view = repository if repository.is_relative_to(root) else root
    scope = "/".join(view.relative_to(root).parts)
    prefix = "/".join(view.relative_to(repository).parts)
    if prefix and not _permitted(prefix):
        raise ValueError(WITHHELD)
    display = scope + "/" if scope else ""
    git_dir = repository / ".git"
    config = dict(GIT_CONFIG)

    def run(limit, *args):
        return _run([binary, "--no-pager", f"--git-dir={git_dir}", f"--work-tree={repository}", *args],
                    view, config, limit, deadline)

    def relative(path):
        if not prefix:
            return path
        if not path.startswith(prefix + "/"):
            raise ValueError(GIT_FAILED)
        return path[len(prefix) + 1:]

    # Status and diff would run a repository's clean filters on changed files. Reading config runs nothing.
    names = _git_config_names(binary, git_dir, view, deadline, run)
    remote = any(name.startswith("remote.") and name.endswith((".url", ".pushurl")) for name in names)
    filters = {name.rpartition(".")[0] for name in names if name.startswith("filter.")}
    if len(filters) > 100:
        raise ValueError(GIT_FAILED)
    for name in filters:
        config |= {name + ".clean": "", name + ".smudge": "", name + ".process": "", name + ".required": "false"}

    if prefix:
        # macOS can spell the same directory with different Unicode forms or
        # letter case. Use the spelling Git will emit, after checking identity.
        raw_prefix, overflow = run(MAX_PATH * 4 + 2, "rev-parse", "--show-prefix")
        prefix = os.fsdecode(raw_prefix).removesuffix("/\n")
        if overflow or not _permitted(prefix) or not (repository / prefix).samefile(view):
            raise ValueError(GIT_FAILED)

    # With 'normal' an entirely untracked subtree appears as the view root itself.
    untracked = "all" if prefix else "normal"
    raw, overflow = run(MAX_STATUS, "status", "--porcelain=v2", "--branch", "-z", f"--untracked-files={untracked}",
                        "--ignored=no", "--ignore-submodules=all", "--no-renames", "--no-ahead-behind", "--", ".")
    if overflow:
        raise ValueError("This repository has too many changes to display.")
    branch, base, changes, tracked, folders, omitted = "", "", [], [], set(), 0
    for record in raw.decode("utf-8", "surrogateescape").split("\0"):
        kind, _, rest = record.partition(" ")
        if kind == "#":
            key, _, value = rest.partition(" ")
            branch = value if key == "branch.head" else branch
            base = value if key == "branch.oid" else base
        elif kind == "?":
            local = relative(rest)
            path = local.removesuffix("/")
            if _permitted(display + path) and _shown_path(view / path):
                changes.append({"status": "??", "path": display + local})
            else:
                omitted += 1
        elif kind in ("1", "u"):
            # XY, submodule, modes, hashes, path. An unmerged entry has one more mode and hash.
            fields = rest.split(" ", 7 if kind == "1" else 9)
            modes, path = fields[2:5 if kind == "1" else 6], relative(fields[-1])
            if base == "(initial)":
                base = EMPTY_TREE[len(fields[-2])]
            folders.update(path[:match.start()] for match in re.finditer("/", path))
            if _permitted(display + path) and not {"120000", "160000"}.intersection(modes):  # Links and submodules.
                changes.append({"status": fields[0], "path": display + path})
                tracked.append(path)
            else:
                omitted += 1
        elif record:
            raise ValueError(GIT_FAILED)
    if status_only:
        return changes[:MAX_CHANGES]
    truncated = len(changes) > MAX_CHANGES
    # When a file became a folder or back, its pathspec would also match withheld files inside that folder.
    paths = [path for path in tracked[:MAX_CHANGES] if path not in folders]
    truncated |= len(paths) < len(tracked)
    diff = b""
    if paths:
        diff, overflow = run(MAX_DIFF, "diff-index", "-p", "--no-ext-diff", "--no-textconv", "--no-renames",
                             "--no-color", "--ignore-submodules=all", "--relative",
                             f"--src-prefix=a/{display}", f"--dst-prefix=b/{display}",
                             base, "--", *paths)
        if overflow:
            diff, truncated = diff[:diff.rfind(b"\n") + 1], True
    return {"repository": repository.name, "scope": scope, "scoped": bool(prefix), "remote": remote,
            "branch": branch.encode("utf-8", "surrogateescape").decode("utf-8", "replace"),
            "changes": changes[:MAX_CHANGES], "diff": diff.decode("utf-8", "replace"),
            "truncated": truncated, "omitted": omitted}


def _permitted(path):
    return (len(path) <= MAX_PATH and (os.name != "nt" or not ("\\" in path or ":" in path))
            and all(map(_allowed, path.split("/"))))


def _shown_path(path):
    try:
        return _shown(path.lstat())
    except OSError:
        return False


def _check_repository(folder, deadline):
    try:
        info = folder.lstat()
    except FileNotFoundError:
        return False
    # Linked worktrees, shared objects and links would make Git read outside the chosen folder.
    supported = stat.S_ISDIR(info.st_mode) and (
        not info.st_file_attributes & 0x400 if os.name == "nt" else info.st_uid == os.getuid())
    if not supported or os.path.lexists(folder / "commondir"):
        raise ValueError(GIT_UNSUPPORTED)
    pending = [folder]
    while pending:
        parent = pending.pop()
        with os.scandir(parent) as scan:
            for entry in scan:
                if time.monotonic() > deadline:
                    raise ValueError("Git took too long to respond.")
                if (entry.is_symlink() or
                        os.name == "nt" and entry.stat(follow_symlinks=False).st_file_attributes & 0x400):
                    raise ValueError(GIT_UNSUPPORTED)
                # Git follows links nested inside its reference and object stores too.
                store = parent != folder or entry.name.lower() in ("objects", "refs", "info", "reftable")
                if store and entry.is_dir(follow_symlinks=False):
                    pending.append(Path(entry.path))
    if os.path.lexists(folder / "objects/info/alternates"):
        raise ValueError(GIT_UNSUPPORTED)
    return True


def _git_config_names(binary, folder, view, deadline, run):
    # Even "git config --no-includes" reads repository config during discovery.
    # Disable discovery, inspect each file separately and only accept includes
    # alongside .git/config. Never follow an arbitrary path supplied by a repo.
    pending, checked = ["config"], set()
    if os.path.lexists(folder / "config.worktree"):
        pending.append("config.worktree")
    while pending:
        filename = pending.pop()
        if filename in checked:
            continue
        if (len(checked) >= 12 or not filename or filename.startswith(("~", "%", "."))
                or any(c in filename for c in "/\\:")):
            raise ValueError(GIT_UNSUPPORTED)
        checked.add(filename)
        path = folder / filename
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 256 * 1024:
            raise ValueError(GIT_FAILED)
        command = [binary, "--no-pager", f"--git-dir={os.devnull}", "config", "--no-includes", "--file", str(path), "-z"]
        keys, overflow = _run([*command, "--list", "--name-only"], view, GIT_CONFIG, 256 * 1024, deadline)
        if overflow:
            raise ValueError(GIT_FAILED)
        keys = os.fsdecode(keys).split("\0")
        if any(name == "include.path" or name.startswith("includeif.") and name.endswith(".path") for name in keys):
            includes, overflow = _run([*command, "--get-regexp", r"^include(if\..*)?\.path$"],
                                      view, GIT_CONFIG, 256 * 1024, deadline)
            if overflow:
                raise ValueError(GIT_FAILED)
            pending.extend(item.partition("\n")[2] for item in os.fsdecode(includes).split("\0") if item)
    if len(checked) == 1:
        return keys
    # Only the active conditional includes and enabled worktree config count.
    keys, overflow = run(256 * 1024, "config", "--list", "--name-only", "-z")
    if overflow:
        raise ValueError(GIT_FAILED)
    return os.fsdecode(keys).split("\0")


def _run(command, root, config, limit, deadline):
    """Return at most limit bytes of output and whether there was more."""
    env = dict(GIT_ENV, GIT_CONFIG_COUNT=str(len(config)))
    for index, (key, value) in enumerate(config.items()):
        env |= {f"GIT_CONFIG_KEY_{index}": key, f"GIT_CONFIG_VALUE_{index}": value}
    if os.name == "nt":
        from windows import files
        return files.run(command, root, env, limit, deadline)
    data = bytearray()
    with subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while len(data) <= limit:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        raise ValueError("Git took too long to respond.")
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    data += chunk
            if len(data) > limit:
                return bytes(data[:limit]), True
            try:
                code = process.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise ValueError("Git took too long to respond.") from None
        finally:
            if process.poll() is None:
                with suppress(ProcessLookupError, PermissionError):  # macOS refuses when Git is just exiting.
                    os.killpg(process.pid, signal.SIGKILL)
    if code:
        raise ValueError(GIT_FAILED)
    return bytes(data), False
