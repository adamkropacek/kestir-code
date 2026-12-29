"""New chats on an approved phone. Folder paths and SSH configuration stay on the Mac."""
from collections import defaultdict
import hashlib
import hmac
from pathlib import Path, PureWindowsPath
import re

import core
import machines
import providers

ROUTE = re.compile(r"/api/phone-targets/(mac|pc|server)")
HANDLE = re.compile(r"(mac|pc|server)-[0-9a-f]{32}")
DEFAULT_PERMISSION = "read-only"


def choices(rows):
    return [{key: row[key] for key in ("id", "name", "efforts", "speeds", "context", "shadowed")
             if key in row and (key != "context" or type(row[key]) is int and 0 < row[key] <= 10**12)}
            for row in rows]


def folder_name(chat, record):
    target = record["machine"]
    folder = record[core.REMOTE_FOLDERS.get(target, "workspace_id")]
    if folder == "default":
        return "Workspace"
    if target in core.REMOTE_FOLDERS:
        return (PureWindowsPath if target == "pc" else Path)(folder).name
    row = chat.db.execute("SELECT path FROM workspaces WHERE id=?", (folder,)).fetchone()
    return Path(row[0]).name if row else "Unavailable"


def refresh(chat, target):
    # No session or database lock during SSH. The handler authenticates again afterwards.
    if target not in machines.configured():
        raise core.Problem(404, "Set up this computer on the Mac first.")
    if target == "pc":
        chat.pc_status()
    elif target == "server":
        chat.server_status()


def _permissions(target, available, shared):
    result = {}
    for provider in available:
        allowed = {"read-only", *shared[provider]}
        if target == "server" and provider == "claude":
            allowed.discard("bypass")
        result[provider] = [p for p in core.PERMISSIONS if p in allowed]
    return result


def chat_providers(chat, record):
    """Reuse the phone's existing rights for this exact computer, folder and mode."""
    target = record["machine"]
    field = core.REMOTE_FOLDERS.get(target, "workspace_id")
    shared = defaultdict(set)
    for provider, mode in chat.db.execute(
            f"SELECT DISTINCT provider,permission FROM chats WHERE machine=? AND {field}=? AND remote_enabled=1",
            (target, record[field])):
        shared[provider].add(mode)
    allowed = _permissions(target, core.PROVIDERS, shared)
    return [p for p, modes in allowed.items() if record["permission"] in modes]


def _folders(chat, target, info):
    field = core.REMOTE_FOLDERS.get(target, "workspace_id")
    shared, hidden = defaultdict(lambda: defaultdict(set)), set()
    for folder, provider, mode, enabled in chat.db.execute(
            f"SELECT {field},provider,permission,remote_enabled FROM chats WHERE machine=? ORDER BY updated_at DESC",
            (target,)):
        if enabled:
            shared[folder][provider].add(mode)
        else:
            hidden.add(folder)
    folders = {"default": "Workspace"}
    if target == "mac":
        folders.update((row["id"], row["name"]) for row in chat.workspaces()["workspaces"] if row["id"] != "default")
    else:
        path_type = PureWindowsPath if target == "pc" else Path
        for path in [*shared, *info.get("folders", ())]:
            if path != "default" and path != info.get("default_folder"):
                folders[path] = path_type(path).name
    for folder, label in folders.items():
        if folder != "default" and folder in hidden and folder not in shared:
            continue
        yield folder, label, shared[folder]


def _snapshot(chat, remote, target):
    """Build the same allowlist for display and submit, under the access and chat locks."""
    if target not in machines.configured():
        raise core.Problem(404, "Set up this computer on the Mac first.")
    local = target == "mac"
    info = {} if local else (chat.pc_info if target == "pc" else chat.server_info) or {}
    online = local or bool(info.get("online"))
    models = chat.models if local else info.get("models", [])
    available = [p for p in core.PROVIDERS if (local or p in info.get("providers", ()))
                 and not (p == "claude" and info.get("claude_signed_in") is False)
                 and not (p == "codex" and target == "server" and not models)]
    options, mapping = [], {}
    if online:
        counts = defaultdict(int)
        for folder, label, shared in _folders(chat, target, info):
            signature = hmac.new(remote.target_key, (target + "\0" + folder).encode(), hashlib.sha256)
            handle = target + "-" + signature.hexdigest()[:32]
            counts[label] += 1
            name = label if counts[label] == 1 else f"{label} ({counts[label]})"
            permissions = _permissions(target, available, shared)
            options.append(dict(id=handle, name=name, permissions=permissions))
            mapping[handle] = (folder, permissions)
    return dict(machine=target, online=online, providers=available, environments=options,
                models=choices(models), claude=choices(chat.claude_models if local else providers.claude_aliases()),
                default_permission=DEFAULT_PERMISSION), mapping


def catalog(chat, remote, target):
    with chat.lock:
        return _snapshot(chat, remote, target)[0]


def selection(chat, remote, body):
    """Resolve an opaque choice only for a first message. Never trust a client-supplied path."""
    handle = body.get("phone_target")
    match = HANDLE.fullmatch(handle) if isinstance(handle, str) else None
    if not match or not remote or body.get("chat_id") is not None or body.keys() - {
            "phone_target", "request_id", "chat_id", "text", "image", "images", "save_previews", "provider",
            "model", "effort", "speed", "permission"}:
        raise core.Problem(403, "Choose an environment for a new chat.")
    target = match[1]
    data, mapping = _snapshot(chat, remote, target)
    if not data["online"]:
        raise core.Problem(409, "This computer is offline. Check the connection and try again.")
    if handle not in mapping:
        raise core.Problem(409, "Choose the environment again. Its availability has changed.")
    folder, permissions = mapping[handle]
    provider = body.get("provider")
    if provider not in data["providers"]:
        raise core.Problem(409, "Select the computer again to check whether Codex or Claude Code is available.")
    if body.get("permission") not in permissions[provider]:
        raise core.Problem(403, "Check the access for this environment on the Mac.")
    models = data["claude" if provider == "claude" else "models"]
    if "model" in body and body["model"] != "" and not any(m["id"] == body["model"] for m in models):
        raise core.Problem(400, "Choose a model available on this computer.")
    settings = dict(body, machine=target)
    del settings["phone_target"]
    settings[core.REMOTE_FOLDERS.get(target, "workspace_id")] = folder
    return settings
