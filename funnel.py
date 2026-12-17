"""Public HTTPS for one opt-in Remote Sessions listener. Never forward the desktop."""
from pathlib import Path
import re
import select
import subprocess
import sys
import threading
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # Python -I

import bridge
import mobile


def configs(data):
    yield data
    yield from (data.get("Foreground") or {}).values()


def occupied(data):
    for item in configs(data):
        if "10000" in (item.get("TCP") or {}):
            return True
        for key in ("Web", "AllowFunnel"):
            if any(name.endswith(":10000") for name in (item.get(key) or {})):
                return True
    return False


def matches(data, host, target):
    for item in configs(data):
        handlers = ((item.get("Web") or {}).get(host) or {}).get("Handlers") or {}
        if ((item.get("AllowFunnel") or {}).get(host) is True and set(handlers) == {"/"}
                and handlers["/"].get("Proxy", "").rstrip("/") == target):
            return True
    return False


class FunnelPermission(RuntimeError):
    def __init__(self, url):
        super().__init__("Tailscale requires permission for Funnel.")
        self.url = url


def _read_permission(process):
    # Keep draining the CLI pipe. Only pass through a complete, known activation
    # link. Never echo the rest of the output, which can include network details.
    with process.stdout as stream:
        while line := stream.readline(4096):
            if re.fullmatch(rb"https://login[.]tailscale[.]com/f/funnel[?]node=[A-Za-z0-9_-]{1,128}", line.strip()):
                process.permission_url = line.strip().decode("ascii")


def supervise(port, parent):
    # The pipe closes even if the Python application server crashes. Foreground
    # Funnel removes its own mapping when the CLI disconnects from tailscaled.
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid local port")
    target = f"http://127.0.0.1:{port}"
    with subprocess.Popen([mobile.TS, "funnel", "--https=10000", target],
                          stdin=subprocess.DEVNULL, stdout=None,
                          stderr=subprocess.STDOUT, env=bridge.ENV) as child:
        try:
            while child.poll() is None:
                if select.select([parent], [], [], .25)[0]:
                    return
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()


def launch(port):
    child = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--supervise"],
                             env=bridge.ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        child.permission_url = None
        threading.Thread(target=_read_permission, args=(child,), daemon=True).start()
        child.stdin.write(f"{port}\n".encode("ascii"))
        child.stdin.flush()
    except BaseException:
        child.stdin.close()
        child.wait(timeout=4)
        raise
    return child


class RemotePhone:
    def __init__(self, server, *, resume=False):
        if not server.capability or occupied(bridge.mapping()):
            raise RuntimeError("Remote Sessions unavailable.")
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.child = None
        self.local = mobile.enable_remote(server, resume=resume)
        try:
            url = self.local.status()["url"]
            host = url.removeprefix("https://").rstrip("/")
            port = self.local.http.server_port
            self.child = launch(port)
            deadline = time.monotonic() + 7
            while self.child.poll() is None and time.monotonic() < deadline:
                if isinstance(self.child.permission_url, str):
                    raise FunnelPermission(self.child.permission_url)
                if matches(bridge.mapping(), host, f"http://127.0.0.1:{port}"):
                    self.qr = None
                    threading.Thread(target=self._watch, daemon=True).start()
                    return
                time.sleep(.2)
            if isinstance(self.child.permission_url, str):
                raise FunnelPermission(self.child.permission_url)
            raise RuntimeError("Funnel did not start.")
        except BaseException:
            self.close()
            raise

    def _watch(self):
        while not self.stop.wait(.5):
            if self.child.poll() is not None or not self.local.status()["enabled"]:
                self.close()
                return

    def status(self):
        result = self.local.status()
        # Only the Mac sees this image. Never put a code in the displayed address,
        # request path, command line or the private-network QR.
        if result.get("code"):
            if self.qr is None:
                self.qr = bridge.url_qr(result["url"] + "#" + result["code"]) or ""
            if self.qr:
                result["qr"] = self.qr
        else:
            self.qr = None
        return result

    def renew(self):
        self.local.http.access.renew()
        self.qr = None

    def close(self):
        with self.lock:
            if self.stop.is_set():
                return
            self.stop.set()
            # A transport interruption or app shutdown must not forget a trusted phone.
            self.local.http.access.suspend()
            if self.child is not None:
                self.child.stdin.close()
                try:
                    self.child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    # If the supervisor hung, terminate its isolated process group.
                    import os
                    import signal
                    try:
                        os.killpg(self.child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    self.child.wait()
            self.local.close()


if __name__ == "__main__":
    if sys.argv[1:] != ["--supervise"] or sys.stdin.isatty():
        raise SystemExit(2)
    request = sys.stdin.buffer.readline(7)
    if not request.endswith(b"\n") or not request[:-1].isdigit():
        raise SystemExit(2)
    supervise(int(request), sys.stdin.buffer)
