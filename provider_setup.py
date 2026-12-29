"""Desktop-only provider setup. Never return CLI output, login URLs or account details."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request

import providers


class SetupError(RuntimeError):
    """Only fixed, user-facing messages cross the HTTP boundary."""


CHECK_UNAVAILABLE = "Could not verify this account. Open Accounts, choose Check for the same profile and try again."


# SHA-256 from the publisher's release assets and Claude Code's versioned manifest.json.
# Keep the entire Codex distribution together, including the Windows sandbox helpers.
_CODEX = "https://github.com/openai/codex/releases/download/rust-v0.179.0/codex-package-"
_CLAUDE = "https://downloads.claude.ai/claude-code-releases/2.1.345/"
_PACKAGES = {
    ("darwin", "arm64"): {
        "codex": (_CODEX + "aarch64-apple-darwin.tar.gz",
                  "f5ddaf7d46079c0129c96a7f338aaa45720dc01ff0c27354c211e7beeecc9333"),
        "claude": (_CLAUDE + "darwin-arm64/claude",
                   "5aa4a299fe6fc9d03003c1e98684b2f27ccb9ebf0f29fd0467e98eacd5ab737c"),
    },
    ("darwin", "x86_64"): {
        "codex": (_CODEX + "x86_64-apple-darwin.tar.gz",
                  "5010d99ff76640592280ef1a9af4b784ea7dd035baddca03894bc32892c03f61"),
        "claude": (_CLAUDE + "darwin-x64/claude",
                   "5e2e7f0ef52ea7de1d9e5442f23e9a2e5591ce534f29dc4aba4539629c4668f9"),
    },
    ("win32", "amd64"): {
        "codex": (_CODEX + "x86_64-pc-windows-msvc.tar.gz",
                  "8de841b1c6a3615a95f573ea20825d8b1f7f3c545a8dc6ebc5c1e0fcb0c1cf16"),
        "claude": (_CLAUDE + "win32-x64/claude.exe",
                   "80e6fb7edc7adc550fb0845e47e0b260ab1b94bd7a32c12e501966723a0da6e2"),
    },
}
_LOGIN = {"codex": ["login"], "claude": ["auth", "login"]}
_STATUS = {"codex": ["login", "status"], "claude": ["auth", "status"]}
_INSTALL_LOCK = threading.Lock()
_STATUS_LOCK = threading.Lock()


def _package(name):
    return _PACKAGES.get((sys.platform, platform.machine().lower()), {}).get(name)


def _profile_env(name, command, account_env):
    env = providers.cli_environment(name, command)
    if account_env:
        key = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}[name]
        if set(account_env) != {key} or not Path(account_env[key]).is_absolute():
            raise SetupError("Invalid sign-in profile.")
        env[key] = account_env[key]
    return env


def _state(name, *, account_env=None, details=None):
    try:
        command = providers.cli_command(name)
        if not command:
            return "missing"
        env = _profile_env(name, command, account_env)
        env.update(DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        result = subprocess.run(
            command + _STATUS[name], env=env, cwd=Path.home(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT if name == "codex" else subprocess.DEVNULL,
            timeout=4, creationflags=subprocess.CREATE_NO_WINDOW if providers.WINDOWS else 0)
        if name == "codex":
            if result.returncode == 0:
                if details is not None:
                    details["subscription"] = b"Logged in using ChatGPT" in result.stdout.splitlines()
                return "ready"
            if result.returncode == 1 and b"Not logged in" in result.stdout.splitlines():
                return "signed_out"
        else:
            data = json.loads(result.stdout)
            if isinstance(data, dict):
                if result.returncode == 0 and data.get("loggedIn") is True:
                    if details is not None:
                        details["subscription"] = data.get("authMethod")=="claude.ai" and data.get("subscriptionType") not in ("free","none")
                    return "ready"
                if result.returncode == 1 and data.get("loggedIn") is False:
                    return "signed_out"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return "unknown"


def status(profiles=None):
    def probe(name):
        if profiles is not None and name not in profiles:
            return "disabled"
        env = profiles.get(name) if profiles else None
        details = {}
        state = _state(name, account_env=env, details=details)
        if profiles is not None and state == "ready" and details.get("subscription") is False:
            try:
                access = account_probe(name, env, identity_only=True).get("state")
                return "ready" if access == "local" else access
            except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
                return "unknown"
        return state

    # Keep a slow CLI from blocking the other check or accumulating parallel probes.
    with _STATUS_LOCK, ThreadPoolExecutor(max_workers=2) as pool:
        return {name: {"state": state, "can_install": state == "missing" and bool(_package(name))}
                for name, state in zip(_STATUS, pool.map(probe, _STATUS))}


def subscription_login(name, profile):
    """Return False only for a confirmed sign-out. Other failures have distinct safe messages."""
    details = {}
    state = _state(name, account_env=profile, details=details)
    if state == "ready" and details.get("subscription"):
        return True
    # A CLI status line can change language or time out. Ask the same profile
    # for its structured account type, without sending the message or using an API key.
    if state not in ("missing", "signed_out"):
        try:
            state = account_probe(name, profile, identity_only=True).get("state")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
            state = "unknown"
    if state == "local":
        return True
    if state == "signed_out":
        return False
    if state == "missing":
        raise SetupError("The provider CLI is missing. Check its installation in Accounts.")
    if state == "api":
        raise SetupError("This profile uses API credentials. Choose a subscription profile in Accounts.")
    if state == "inactive":
        raise SetupError("This plan does not include access. Choose an active subscription in Accounts.")
    raise SetupError(CHECK_UNAVAILABLE)


def account_probe(name, profile, catalog=False, *, identity_only=False):
    """Read CLI metadata only. Never return raw provider responses."""
    import hashlib
    command = providers.cli_command(name)
    if not command:
        return dict(state="missing")
    env = _profile_env(name, command, profile)
    env.update(DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    opts = dict(env=env, cwd=Path.home(), stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if providers.WINDOWS else 0)
    def identity(email, organization=None):
        # An organization or a subscription alone cannot identify a user.
        if not isinstance(email, str) or not email.strip():
            return None
        if organization is not None and not isinstance(organization, str):
            return None
        value = [email, organization] if name == "claude" else email
        return hashlib.sha256(str(value).encode()).hexdigest()

    if name == "claude":
        response = subprocess.run(command + ["auth", "status", "--json"], **opts,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=6)
        data = json.loads(response.stdout)
        if data.get("loggedIn") is False:
            return dict(state="signed_out")
        if response.returncode or data.get("loggedIn") is not True:
            raise ValueError()
        if data.get("authMethod") != "claude.ai":
            return dict(state="api" if data.get("authMethod") in ("api_key", "apiKey", "console") else "unknown")
        plan = data.get("subscriptionType")
        return dict(state="local" if plan not in ("free", "none") else "inactive",
                    plan=plan if providers.valid_model_id(plan) else None,
                    identity=identity(data.get("email"), data.get("orgId")))
    with subprocess.Popen(command + ["app-server"], **opts, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        timer = threading.Timer(14, proc.kill)
        timer.start()
        def rpc(n, method, params):
            proc.stdin.write(json.dumps(dict(id=n, method=method, params=params)).encode()+b"\n")
            proc.stdin.flush()
            for line in proc.stdout:
                msg = json.loads(line)
                if msg.get("id") == n:
                    return msg["result"]
            raise ValueError()
        try:
            rpc(0, "initialize", {"clientInfo":{"name":"kestir","version":"1"}})
            account = rpc(1, "account/read", {"refreshToken": False})["account"]
            if account is None:
                return dict(state="signed_out")
            if account.get("type") != "chatgpt":
                return dict(state="api" if account.get("type") in ("apiKey", "api_key") else "unknown")
            info = dict(state="local", identity=identity(account.get("email")))
            if identity_only:
                return info
            try:
                usage = rpc(2, "account/rateLimits/read", {})
                base = usage.get("rateLimits") or {}
                plan = base.get("planType") or account.get("planType")
                windows = {}
                buckets = dict(usage.get("rateLimitsByLimitId") or {})
                if base:
                    buckets.setdefault(base.get("limitId") or "codex", base)
                for key, bucket in buckets.items():
                    if not providers.valid_model_id(key):
                        continue
                    for field, period in (("primary","session"),("secondary","weekly")):
                        item = bucket.get(field)
                        if not isinstance(item, dict):
                            continue
                        minutes = item.get("windowDurationMins")
                        label = {300:"session",10080:"weekly"}.get(minutes, period if minutes is None else str(minutes)+"min")
                        dest = label if key=="codex" and label in ("session","weekly") else "limit:"+key+"-"+label
                        providers._window(windows, dest, item)
                if buckets:
                    info.update(state="live", plan=plan if providers.valid_model_id(plan) else None, windows=windows)
            except (KeyError, ValueError, OSError, TypeError, AttributeError):
                pass
            if catalog:
                try:
                    models, cursor = [], None
                    for n in range(3, 23):
                        page = rpc(n, "model/list", {"cursor":cursor})
                        for item in page["data"]:
                            slug = item.get("model")
                            if item.get("hidden") or not providers.valid_model_id(slug):
                                continue
                            levels = [v["reasoningEffort"] for v in item.get("supportedReasoningEfforts",[])]
                            models.append(dict(id=slug,name=str(item.get("displayName") or slug)[:80],
                                efforts=[v for v in providers.CODEX_EFFORTS if v in levels],
                                **providers.speed_options({"service_tiers":item.get("serviceTiers"),
                                    "additional_speed_tiers":item.get("additionalSpeedTiers")})))
                        cursor = page.get("nextCursor")
                        if not cursor:
                            info["models"] = models
                            break
                except (KeyError, ValueError, OSError, TypeError, AttributeError):
                    pass
            return info
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()


def _download(url, digest, path):
    context = ssl.create_default_context()
    if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
        context.load_verify_locations("/etc/ssl/cert.pem")
    deadline = time.monotonic() + 255
    checksum = hashlib.sha256()
    with urllib.request.urlopen(url, context=context, timeout=20) as response, path.open("xb") as file:
        if not response.url.startswith("https://"):
            raise SetupError("The provider download was not secure.")
        while chunk := response.read(256 * 1024):
            if time.monotonic() > deadline or file.tell() + len(chunk) > 400_000_000:
                raise SetupError("The download exceeded its time or size limit. Try again.")
            file.write(chunk)
            checksum.update(chunk)
    if checksum.hexdigest() != digest:
        raise SetupError("The provider download failed verification. Nothing was installed.")


def _extract_codex(archive, target):
    # No extractall: reject links, traversal, special files and platform-specific paths.
    total = 0
    with tarfile.open(archive, "r:gz") as package:
        for entry in package:
            parts = entry.name.split("/")
            total += entry.size
            if (not all(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", part) for part in parts)
                    or total > 1_000_000_000 or not (entry.isdir() or entry.isfile())):
                raise SetupError("The provider package contains unexpected files.")
            if entry.isdir():
                continue
            path = target.joinpath(*parts)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with package.extractfile(entry) as source, path.open("xb") as out:
                shutil.copyfileobj(source, out, length=256 * 1024)
            path.chmod(0o700 if entry.mode & 0o111 else 0o600)


def _install(name):
    package = _package(name)
    if not package:
        raise SetupError("Automatic installation is unavailable on this computer.")
    root = providers.PROVIDER_ROOT
    if providers.WINDOWS:
        providers.win_provider.secure_workspace(root)
    else:
        root.mkdir(mode=0o700, exist_ok=True)
        if root.resolve() != root or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o022:
            raise SetupError("Check permissions on the app's Providers folder.")
    target = root / name
    if providers.cli_command(name) or target.exists() or target.is_symlink():
        raise SetupError("A provider installation already exists. Check its status again.")
    with tempfile.TemporaryDirectory(dir=root) as folder:
        download = Path(folder) / "download"
        staging = Path(folder) / "staging"
        _download(*package, download)
        executable = staging / "bin" / (name + (".exe" if providers.WINDOWS else ""))
        if name == "codex":
            _extract_codex(download, staging)
        else:
            executable.parent.mkdir(parents=True)
            download.rename(executable)
        if not executable.is_file() or not executable.stat().st_size:
            raise SetupError("The provider package is incomplete.")
        executable.chmod(0o700)
        staging.rename(target)


def _login(name, *, account_env=None):
    command = providers.cli_command(name)
    if not command:
        raise SetupError("Install the provider before signing in.")
    env = _profile_env(name, command, account_env)
    args = command + _LOGIN[name]
    if providers.WINDOWS:
        process = subprocess.Popen(args, cwd=Path.home(), env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
        threading.Thread(target=process.wait, daemon=True).start()
    elif sys.platform == "darwin":
        # LaunchServices opens a real terminal without granting Apple Events access.
        # Only the app's fixed arguments and minimal, non-secret Mac environment enter the file.
        clean = ["/usr/bin/env", "-i", *(f"{key}={value}" for key, value in env.items())]
        with tempfile.NamedTemporaryFile("w", suffix=".command", delete=False, encoding="utf-8") as file:
            file.write('#!/bin/sh\n/bin/rm -f -- "$0"\ncd "$HOME" || exit 1\nexec ' +
                       shlex.join(clean + args) + "\n")
        script = Path(file.name)
        try:
            script.chmod(0o700)
            subprocess.run(["/usr/bin/open", "-b", "com.apple.Terminal", str(script)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            script.unlink(missing_ok=True)
            raise
    else:
        raise SetupError("Open your terminal to sign in on this computer.")


def perform(name, action, *, account_env=None):
    if name not in ("codex", "claude") or action not in ("login", "install"):
        raise SetupError("Invalid provider setup request.")
    try:
        if action == "login":
            _login(name, account_env=account_env)
            return
        if not _INSTALL_LOCK.acquire(blocking=False):
            raise SetupError("Another provider installation is in progress.")
        try:
            _install(name)
        finally:
            _INSTALL_LOCK.release()
    except (OSError, ValueError, EOFError, http.client.HTTPException, tarfile.TarError, subprocess.SubprocessError):
        if action == "login":
            raise SetupError("Could not open sign-in. Try again from your terminal.") from None
        raise SetupError("Could not install the provider. Check your connection and free space, then retry.") from None
