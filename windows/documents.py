"""Private desktop pipe only. No registration, shell commands or paths outside the chosen project."""
from contextlib import ExitStack
import ctypes
import os
import re
from pathlib import Path, PureWindowsPath

import win_provider
import workspace

DOCUMENTS = frozenset("txt md log csv tsv json docx xlsx pptx pdf png jpg jpeg gif webp wav mp3 mp4 mov m4v".split())


def parts_for(root, target):
    value = target.replace("/", "\\")
    if value.startswith(".\\"):
        value = value[2:]
    if value == ".":
        return []
    if not value or value.startswith("\\") or len(value) > workspace.MAX_PATH:
        raise ValueError(workspace.INVALID)
    if PureWindowsPath(value).drive:
        if not win_provider.valid_path(value):
            raise ValueError(workspace.INVALID)
        # Reconstruct from the actual registered root, even for differently cased input.
        parts = list(PureWindowsPath(value).relative_to(root).parts)
    else:
        parts = value.split("\\")
    if (any(not workspace._allowed(p) or ":" in p or "~" in p for p in parts)
            or not win_provider.valid_path(str(root.joinpath(*parts)))):
        raise ValueError(workspace.INVALID)
    return parts


def reveal(path):
    # Pass a filesystem item ID to Explorer, never a command line or shell namespace.
    shell, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    if ole.CoInitializeEx(None, 2) < 0:
        raise OSError("COM unavailable")
    try:
        shell.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
        shell.ILCreateFromPathW.restype = ctypes.c_void_p
        shell.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        pidl = shell.ILCreateFromPathW(str(path))
        if not pidl:
            raise OSError("No Explorer item")
        try:
            if shell.SHOpenFolderAndSelectItems(pidl, 0, None, 0) < 0:
                raise OSError("Explorer unavailable")
        finally:
            ole.CoTaskMemFree(pidl)
    finally:
        ole.CoUninitialize()


def perform(chat, request):
    from windows import files
    if (not isinstance(request, dict) or set(request) != {"action", "target", "workspace_id"}
            or not all(isinstance(s, str) for s in request.values())):
        raise ValueError(workspace.INVALID)
    key, target, action = request["workspace_id"], request["target"], request["action"]
    if not re.fullmatch(r"default|[0-9a-f]{32}", key) or action not in ("preview", "native", "reveal"):
        raise ValueError(workspace.INVALID)
    if not target or len(target) > 2048 or any(ord(c) < 32 for c in target):
        raise ValueError(workspace.INVALID)
    # A fragment can select a static section. It never becomes an OS path.
    fragment = ""
    if action != "native":
        section = re.fullmatch(r"(.+?\.html?)#([^#/\\]{1,512})", target, re.I)
        if section:
            target, fragment = section.groups()
    selected = chat.workspace(key)
    if selected["id"] != key:
        raise ValueError(workspace.INVALID)
    root = Path(selected["path"])
    if target.endswith(("/", "\\")) and action != "native":
        target = target[:-1]
    parts = parts_for(root, target)
    path = root.joinpath(*parts)
    if action == "native" and (not parts or path.suffix[1:].lower() not in DOCUMENTS):
        raise ValueError(workspace.INVALID)
    # No stat() on an untrusted path before walk. Keep the existing reparse, hardlink
    # and hidden-file checks, and pin the parents through the native operation.
    if action == "reveal" and path.suffix.lower() in (".lnk", ".scf", ".url", ".library-ms", ".search-ms"):
        raise ValueError(workspace.INVALID)
    with ExitStack() as stack:
        directory = not parts
        try:
            stack.enter_context(files.walk(root, parts, directory))
        except ValueError:
            if directory or action == "native" or fragment:
                raise
            # A folder also needs the same pinned, project-relative walk.
            stack.enter_context(files.walk(root, parts, True))
            directory = True
        if action == "native":
            os.startfile(str(path), "open")
        elif action == "reveal":
            reveal(path)
        else:
            relative = "/".join(parts)
            return {"workspace_id": key, "root": str(root), "name": selected["name"],
                    "path": "" if directory else relative, "directory": relative if directory else "",
                    "fragment": fragment}
    return True
