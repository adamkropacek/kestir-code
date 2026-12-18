"""Private child of KESTIR CODE. Parent EOF ends the service."""
import json
import os
import re
from pathlib import Path
import secrets
import signal
import stat
import subprocess
import sys
import threading

RESOURCES = Path(__file__).resolve().parent
sys.path.insert(0, str(RESOURCES))  # Python -I excludes the script directory.
import core

if (RESOURCES / "extensions.py").is_file():
    import extensions
    import schedules
else:
    extensions = None

# Data and documents only. Scripts and apps are never launched, just shown in Finder.
DOCUMENTS = {"." + kind for kind in """
    csv doc docx gif heic html ics jpeg jpg json key log m4a m4v md mov mp3 mp4 numbers
    odp ods odt pages pdf png ppt pptx rtf sql tsv txt wav webp xls xlsx xml yaml yml""".split()}
# A clicked local web page needs its own styles, images and scripts, so the app opens it in a browser.
PAGES = {".html", ".htm"}


def usage():
    meter = RESOURCES / "usage-meter"
    if not meter.is_file() or meter.is_symlink():
        return {}
    try:
        result = subprocess.run([str(meter)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5, check=True)
        data = json.loads(result.stdout)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def document(chat, command, kinds=DOCUMENTS):
    """Only registered, visible document paths. The native side rechecks file identity."""
    workspace_id, relative, reveal = command["workspace_id"], command["path"], command.get("action") == "reveal"
    if (not isinstance(workspace_id, str) or not workspace_id or not isinstance(relative, str)
            or not relative or len(relative) > 4096 or "\\" in relative or ":" in relative
            or any(ord(char) < 32 for char in relative)
            or not reveal and Path(relative).suffix.lower() not in kinds):
        return None
    parts = [] if reveal and relative == "." else relative.split("/")
    if any(not part or part.startswith(".") for part in parts):
        return None
    record = chat.workspace(workspace_id, views=True)
    root = Path(record["path"])
    if record["id"] != workspace_id or not root.is_absolute() or not root.is_dir() or root.resolve(strict=True) != root:
        return None
    from workspace import _allowed, _walk
    if not all(map(_allowed, parts)):
        return None
    if reveal:
        with _walk(root, parts, root.joinpath(*parts).is_dir()):
            return {"root": str(root), "path": relative, "reveal": "1"}
    with _walk(root, parts, False) as handle:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o111:
            return None
        return {"root": str(root), "path": relative, "dev": str(info.st_dev), "inode": str(info.st_ino)}


def view(chat, command):
    """A file or folder that the user clicked in a reply. Relative names belong to the chat's folder."""
    target = command["view"]
    if not isinstance(target, str) or not 0 < len(target) <= 4096 or any(ord(char) < 32 for char in target):
        return None
    path = Path(target).expanduser()
    if not path.is_absolute():
        path = Path(chat.workspace(command["workspace_id"], views=True)["path"]) / path
    if not path.exists():  # Agents often add a line number, as in core.py:42.
        path = Path(re.sub(r"(?::\d+){1,2}$", "", str(path)))
    item = chat.view(path)
    if command.get("action") == "reveal":
        if Path(os.path.abspath(path)) != Path(item["root"]) / item["path"]:
            return None
        return document(chat, {"workspace_id": item["workspace_id"], "path": item["path"] or ".", "action": "reveal"})
    # A symlink or a file with another suffix must not silently launch an HTML target.
    if (path.suffix.lower() not in PAGES or not item["path"]
            or Path(os.path.abspath(path)) != Path(item["root"]) / item["path"]):
        return item
    checked = document(chat, {"workspace_id": item["workspace_id"], "path": item["path"]}, PAGES)
    if not checked or (checked["root"], checked["path"]) != (item["root"], item["path"]):
        return item
    return {**item, "page": "1", "dev": checked["dev"], "inode": checked["inode"]}


def handle_selection(chat, command):
    action, result = "workspace", None
    try:
        selection = json.loads(command)
        if isinstance(selection, dict) and set(selection) == {"folder"}:
            path = selection["folder"]
            if isinstance(path, str) and Path(path).is_absolute() and Path(path).is_dir():
                record = chat.register_workspace(path)
                result = {key: record[key] for key in ("id", "path", "name")}
        elif isinstance(selection, dict) and (set(selection) == {"workspace_id", "view"} or
                (set(selection) == {"workspace_id", "view", "action"} and selection["action"] == "reveal")):
            action = "view"
            result = view(chat, selection)
        elif isinstance(selection, dict) and set(selection) - {"action"} == {"workspace_id", "path"}:
            action = "document"
            result = document(chat, selection)
    except Exception:
        pass  # The app can retry. Never log selected paths or database diagnostics.
    print(action, json.dumps(result), flush=True)


def run():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    capability = secrets.token_hex(32)
    with core.make_server(port=0, capability=capability, usage_provider=usage) as server:
        if server.server_address != ("127.0.0.1", server.server_port):
            raise RuntimeError("Expected loopback")
        if extensions is not None:
            extensions.start(server)
            schedules.start(server)
            if (extensions.loops.SERVER_HOST and RESOURCES.name == "Resources"
                    and (RESOURCES.parent / "Info.plist").is_file()):
                extensions.enable_server_loops(server)
        worker = threading.Thread(target=server.serve_forever, args=(.2,))
        worker.start()
        try:
            # Port and capability only cross a private pipe, never the URL or argv.
            print(f"ready {server.server_port} {capability}", flush=True)
            from update import Updates
            updates = Updates(RESOURCES, server.chat.busy)
            updating = False
            for command in sys.stdin:
                if command == "prepare-update\n":
                    updates.requested.set()
                    continue
                if command == "apply-update\n":
                    with server.chat.lock:
                        if server.chat.busy():
                            print("update busy", flush=True)
                            continue
                        # Close admission before another phone or scheduled request can enter.
                        server.chat.interrupt()
                    updating = True
                    break
                if command == "quit\n":
                    if not server.chat.busy():
                        break
                    print("busy", flush=True)
                else:
                    handle_selection(server.chat, command)
            # EOF also closes the server after a force quit or a parent crash.
        finally:
            server.shutdown()
            worker.join()
            if extensions is not None:
                schedules.stop(server)
                extensions.stop(server)
        if updating:
            updates.commit()


if __name__ == "__main__":
    try:
        run()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    except BlockingIOError:
        raise SystemExit(73)
