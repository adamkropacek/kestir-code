"""Private child of the Windows desktop. No URL, CLI argument or log contains the cookie."""
from pathlib import Path
import json
import secrets
import sys
import tempfile
import threading
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import extensions
import schedules
from windows import documents, update, usage

OUT = threading.Lock()


def say(*words):
    """One whole stdout line per call, also from update threads."""
    with OUT:
        print(*words, flush=True)


def synthetic(name, text, history, image, cancel, *, options=None):
    return "KESTIR-WINDOWS-OK"


def main(smoke=False):
    with ExitStack() as stack:
        state = core.STATE
        if smoke:
            state = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "Local"
        key = secrets.token_hex(32)
        server = stack.enter_context(core.make_server(
            state_dir=state, port=0, capability=key,
            provider=synthetic if smoke else core.native_provider,
            usage_provider=dict if smoke else usage.snapshot))
        if server.server_address != ("127.0.0.1", server.server_port):
            raise RuntimeError("Invalid address")
        extensions.start(server)
        stack.callback(extensions.stop, server)
        schedules.start(server)
        stack.callback(schedules.stop, server)
        t = threading.Thread(target=server.serve_forever, args=(.2,))
        t.start()
        stack.callback(t.join)
        stack.callback(server.shutdown)
        say("ready", server.server_port, key)
        updates = None
        if not smoke:
            # Only the native host writes prepare-update after confirmation. A check never runs code from the checkout.
            updates = update.Updates(Path(__file__).resolve().parents[2], say)
            stack.callback(updates.stop)
            updates.start()
        for raw in sys.stdin.buffer:
            if raw.strip() == b"quit":
                with server.chat.lock:
                    if not server.chat.busy():
                        server.chat.interrupt()
                        break
                say("busy")
                continue
            if raw.strip() == b"prepare-update":
                if updates:
                    updates.request()
                continue
            if not smoke and raw.startswith(b"document "):
                result = None
                try:
                    result = documents.perform(server.chat, json.loads(raw[9:]))
                except (ValueError, TypeError, OSError, RuntimeError, core.Problem):
                    pass
                say("document", json.dumps(result, ensure_ascii=True))
                continue
            # Only the native folder picker writes to this pipe. No HTTP path registration.
            chosen = None
            try:
                request = json.loads(raw)
                if set(request) == {"folder"} and isinstance(request["folder"], str):
                    chosen = server.chat.register_workspace(request["folder"])
            except (ValueError, TypeError, OSError, core.Problem):
                pass
            say("folder", json.dumps(chosen, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main(sys.argv[1:] == ["--self-test"])
    except BlockingIOError:
        raise SystemExit(73)
    except (KeyboardInterrupt, BrokenPipeError):
        pass
