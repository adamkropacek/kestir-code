"""Desktop Ollama. Only this computer or the paired PC's loopback over SSH."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

import model_api
import pc
import providers

_ADDRESS = ("127.0.0.1", 11434)
_MAX_BODY = 8 * 1024 * 1024
_UNAVAILABLE = "Cannot reach Ollama on the selected computer. Open Ollama in Accounts and refresh."
_CHANGED = "This Ollama model has changed or is no longer installed. Refresh and choose a model again."
_INVALID = "Ollama returned an invalid response. Check the service and refresh."


class OllamaError(Exception):
    """Fixed messages only. The server may echo prompts or system paths."""


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@contextlib.contextmanager
def _connect(target):
    if target == "mac":
        with socket.create_connection(_ADDRESS, timeout=4) as connection:
            yield connection
        return
    if target != "pc" or providers.WINDOWS:
        raise OllamaError(_UNAVAILABLE)
    # ssh -W binds no port. Only the authenticated, configured host can be selected.
    left, right = socket.socketpair()
    with left:
        with right:
            tunnel = subprocess.Popen(pc.ollama_command(), stdin=right, stdout=right,
                                      stderr=subprocess.DEVNULL, env=pc._ENV, cwd="/")
        try:
            yield left
        finally:
            _stop(tunnel)


def _watch(sock, cancel, done):
    while not done.wait(.1):
        if cancel.is_set():
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            return


def _request(target, path, body=None, cancel=None):
    if cancel is not None and cancel.is_set():
        raise InterruptedError()
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    done = threading.Event()
    try:
        with _connect(target) as sock:
            # Never reconnect implicitly, follow redirects, or consult HTTP proxy settings.
            conn = http.client.HTTPConnection(*_ADDRESS)
            sock.settimeout(providers.LOCAL_IDLE_TIMEOUT if path == "/api/chat" else 8)
            conn.sock = sock.dup()
            conn.auto_open = False
            try:
                if cancel is not None:
                    threading.Thread(target=_watch, args=(sock, cancel, done), daemon=True).start()
                    if cancel.is_set():
                        raise InterruptedError()
                conn.request("GET" if data is None else "POST", path, data,
                             {"Content-Type": "application/json", "Connection": "close"})
                with conn.getresponse() as response:
                    if response.status != 200:
                        if path == "/api/chat":
                            raise OllamaError("Ollama could not run this model. Check memory and model compatibility.")
                        raise OllamaError(_INVALID)
                    raw = response.read(_MAX_BODY + 1)
            finally:
                done.set()
                conn.close()
    except (OSError, http.client.HTTPException, pc.PCError):
        raise ConnectionError(_UNAVAILABLE) from None
    finally:
        if cancel is not None and cancel.is_set():
            raise InterruptedError()
    if len(raw) > _MAX_BODY:
        raise OllamaError(_INVALID)
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError):
        raise OllamaError(_INVALID) from None
    if not isinstance(record, dict) or record.get("error"):
        raise OllamaError(_INVALID)
    return record


def _identity(target):
    if target == "mac":
        return "windows" if providers.WINDOWS else "macos"
    if target == "pc" and not providers.WINDOWS:
        try:
            return hashlib.sha256(json.dumps(pc.ollama_command()).encode()).hexdigest()
        except pc.PCError:
            pass
    return None


def targets():
    return [key for key in ("mac", "pc") if _identity(key)]


def _local_chat(item):
    if item.get("remote_host") or item.get("remote_model") or item.get("cloud"):
        return False
    caps = item.get("capabilities")
    return caps is None or isinstance(caps, list) and "completion" in caps


def _catalog(target, cancel=None):
    rows = _request(target, "/api/tags", cancel=cancel).get("models")
    if not isinstance(rows, list) or len(rows) > 4096:
        raise OllamaError(_INVALID)
    identity = _identity(target)
    label = "Windows PC" if target == "pc" else "This computer"
    result = []
    for item in rows:
        if not isinstance(item, dict) or not _local_chat(item):
            continue
        name, digest, size = item.get("name"), item.get("digest"), item.get("size")
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,254}", name)
                or item.get("model", name) != name or re.search(r"(?:^|[:/-])cloud(?:$|[:/-])", name, re.I)
                or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
                or type(size) is not int or not 0 < size < 2**53):
            continue
        key = json.dumps([target, identity, name, digest]).encode()
        result.append(dict(id="ollama-" + hashlib.sha256(key).hexdigest(),
                           name=f"{name} (Ollama · {label})", model=name, size=size,
                           efforts=[], ollama=target))
    return sorted(result, key=lambda row: row["model"].lower())


def _binary():
    if providers.WINDOWS:
        for folder, suffix in (("LOCALAPPDATA", "Programs/Ollama/ollama.exe"),
                               ("PROGRAMFILES", "Ollama/ollama.exe")):
            root = os.environ.get(folder)
            if root and providers.win_provider.trusted_file(Path(root) / suffix):
                return Path(root) / suffix
        return None
    for folder in (Path.home() / ".local/bin", Path("/Applications/Ollama.app/Contents/Resources"),
                   Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        path = folder / "ollama"
        if path.is_file() and os.access(path, os.X_OK):
            return path.resolve()
    return None


# Fixed PowerShell only. No path, model name or user data from the renderer.
_FIND = r"""
$ErrorActionPreference = 'Stop'
$exe = @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe", "$env:ProgramFiles\Ollama\ollama.exe") |
  Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
"""
_STATUS = _FIND + r"""
if (Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue) { '"offline"' }
elseif ($exe) { '"stopped"' } else { '"missing"' }
"""
_START = _FIND + r"""
if (!$exe) { exit 1 }
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
& $exe serve
"""


def _stopped(target):
    if target == "mac":
        return "stopped" if _binary() else "missing"
    try:
        state = pc._query(_STATUS)
        if state in ("stopped", "missing"):
            return state
    except pc.PCError:
        pass
    return "offline"


def _launch(target):
    if target == "pc":
        command, env, cwd = pc._command(_START), pc._ENV, "/"
    else:
        binary = _binary()
        if not binary:
            raise OllamaError("Install Ollama on this computer first.")
        command, cwd = [str(binary), "serve"], str(binary.parent)
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "HOME", "USER", "TMPDIR", "TMP", "TEMP", "LOCALAPPDATA", "APPDATA",
            "PROGRAMFILES", "SYSTEMROOT", "USERPROFILE", "OLLAMA_MODELS", "WINDIR"}}
        env.update(OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NO_CLOUD="1")
        if not providers.WINDOWS:
            env["PATH"] = "/usr/bin:/bin"
    return subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if providers.WINDOWS else 0)


class Ollama:
    def __init__(self, chat):
        self.chat = chat
        self.services = {}
        self.locks = {key: threading.Lock() for key in ("mac", "pc")}

    def close(self):
        for process in self.services.values():
            _stop(process)

    def models(self):
        # The model picker and run validation can execute under the chat lock.
        # Read only the last scans here. Never probe a machine on page load.
        with self.chat.lock:
            rows = self.chat.db.execute("SELECT target, identity, catalog FROM ollama_models").fetchall()
        return [model for key, identity, data in rows if identity == _identity(key) for model in json.loads(data)]

    def _discover(self, target, action):
        try:
            return "ready", _catalog(target)
        except ConnectionError:
            state = _stopped(target)
        if action != "start" or state != "stopped":
            return state, []
        child = self.services.get(target)
        if child is None or child.poll() is not None:
            try:
                child = self.services[target] = _launch(target)
            except (OSError, pc.PCError):
                return "failed", []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            time.sleep(.25)
            try:
                return "ready", _catalog(target)
            except ConnectionError:
                if child.poll() is not None:
                    break
        return "failed", []

    def scan(self, target, action):
        identity = _identity(target)
        if not identity or action not in ("list", "start"):
            raise OllamaError("Choose this computer or a paired Windows PC.")
        with self.locks[target]:
            try:
                state, catalog = self._discover(target, action)
            except OllamaError:
                state, catalog = "failed", []
            # An unreachable host must not remain in the enabled model list.
            # A later scan recovers the same IDs without changing chat or draft settings.
            with self.chat.lock, self.chat.db:
                self.chat.db.execute("INSERT OR REPLACE INTO ollama_models VALUES (?,?,?)",
                                     (target, identity, json.dumps(catalog)))
            return state, catalog

    def run(self, model_id, text, history, image, cancel, options):
        selected = next((model for model in self.models() if model["id"] == model_id), None)
        if not selected:
            raise OllamaError(_CHANGED)
        try:
            messages = model_api.chat_messages("ollama", text, history, image)
        except (ValueError, TypeError):
            raise OllamaError("Invalid chat message or attachment.") from None
        target, model = selected["ollama"], selected["model"]
        try:
            if selected not in _catalog(target, cancel):
                raise OllamaError(_CHANGED)
            info = _request(target, "/api/show", {"model": model}, cancel)
            if not _local_chat(info) or not info.get("details"):
                raise OllamaError(_CHANGED)
            # Leave the selected model's own Modelfile defaults to Ollama.
            body = dict(model=model, messages=messages, stream=False)
            reply = _request(target, "/api/chat", body, cancel)
        except ConnectionError:
            raise OllamaError(_UNAVAILABLE) from None
        message = reply.get("message")
        if (reply.get("done") is not True or reply.get("done_reason") == "length"
                or not isinstance(message, dict) or message.get("role") != "assistant"
                or not isinstance(message.get("content"), str) or not message["content"].strip()):
            raise OllamaError("Ollama did not finish its reply. Try a shorter prompt or another model.")
        answer = message["content"]
        try:
            answer.encode("utf-8")
        except UnicodeError:
            raise OllamaError(_INVALID) from None
        total = dict(input_tokens=reply.get("prompt_eval_count"), output_tokens=reply.get("eval_count"))
        if all(type(n) is int and 0 <= n <= 10**12 for n in total.values()):
            providers.progress(options, {"type": "usage", "model": model, "total": total, "usage": total})
        return answer
