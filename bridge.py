"""Opt-in phone service. A foreground Tailscale Serve process owns this mapping."""
import base64
import json
import os
import subprocess
import threading
import time
from pathlib import Path
import mobile

ENV = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "TAILSCALE_BE_CLI":"1"}
TARGET = "http://127.0.0.1:19091"


def url_qr(url):
    """Encode the address, never the code. The text URL also works without Core Image."""
    helper = Path(__file__).with_name("phone-qr")
    if not helper.is_file() or helper.is_symlink():
        return None
    try:
        image = subprocess.run([str(helper)], input=url.encode("ascii"), env=ENV,
                               capture_output=True, timeout=3, check=True).stdout
        if image.startswith(b"\x89PNG\r\n\x1a\n") and len(image) < 100_000:
            return "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def mapping():
    result = subprocess.run([mobile.TS, "serve", "status", "--json"], env=ENV,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=4, check=True)
    data = json.loads(result.stdout or b"{}")
    if not isinstance(data, dict):
        raise ValueError()
    return data


def matches(data, host):
    configs = [data] + list((data.get("Foreground") or {}).values())
    for item in configs:
        routes = ((item.get("Web") or {}).get(host) or {}).get("Handlers") or {}
        if routes.get("/",{}).get("Proxy") == TARGET:
            return True
    return False


class PrivatePhone:
    def __init__(self, server):
        self.child = None
        self.local = None
        # Do not replace a listener, or a Funnel, owned by some other tool.
        if "9443" in json.dumps(mapping()):
            raise RuntimeError("The private phone port is already in use.")
        self.local = mobile.enable(server)
        url = self.local.status()["url"]
        host = url.removeprefix("https://").rstrip("/")
        try:
            self.child = subprocess.Popen([mobile.TS, "serve", "--yes", "--https=9443", TARGET],
                                          env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, start_new_session=True)
            until = time.monotonic()+7
            while self.child.poll() is None and time.monotonic()<until:
                if matches(mapping(),host):
                    self.qr = url_qr(url)
                    threading.Thread(target=self._watch, daemon=True).start()
                    return
                time.sleep(.2)
            raise RuntimeError("Tailscale did not start a private listener.")
        except BaseException:
            self.close()
            raise

    def _watch(self):
        self.child.wait()
        with self.local.http.access.lock:
            self.local.http.access.enabled = False
            self.local.http.access.digest = self.local.http.access.code = None

    def status(self):
        result = self.local.status()
        if self.qr and result.get("code"):
            result["qr"] = self.qr
        return result

    def renew(self):
        self.local.http.access.renew()

    def close(self):
        if self.local is not None:
            self.local.close()
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=2)
