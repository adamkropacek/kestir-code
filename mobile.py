"""Opt-in phone view. No Tailscale configuration changes or HTTP proxy to the desktop."""
import gzip
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import plistlib
import secrets
import subprocess
import sys
import threading
import time

import core
import events
import phone_parakeet
import machines
import phone_targets
import providers

TS = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
PORT = 19091
CODE_SECONDS, SESSION_SECONDS, MAX_ATTEMPTS = 300, 12 * 3600, 5
STATIC = {"/favicon.ico", "/brand.png", "/brand@2x.png", "/controls.js", "/markdown.js",
          "/queue.js", "/extras.js", "/THIRD_PARTY_NOTICES.txt"}
ID = r"([a-zA-Z0-9_-]{1,100})"
DENIED = "Access denied."
DICTATION = threading.Lock()


def phone_version():
    base = Path(__file__).resolve().parent
    for path in (base / "macos/Info.plist", base.parent / "Info.plist"):
        if path.is_file():
            info = plistlib.loads(path.read_bytes())
            return info["CFBundleShortVersionString"] + " (" + str(info["CFBundleVersion"]) + ")"
    return "dev"


PHONE_VERSION = phone_version()


def transcribe(pcm):
    """Run Parakeet separately and keep the recording out of the chat database."""
    try:
        worker = Path(__file__).with_name("phone_parakeet.py")
        result = subprocess.run([sys.executable, "-I", "-B", str(worker)], input=pcm,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=90, check=True)
        text = json.loads(result.stdout)["text"]
        if not isinstance(text, str) or len(text) > 32000:
            raise ValueError()
    except subprocess.TimeoutExpired:
        raise core.Problem(504, "Dictation timed out. Try a shorter recording.")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        raise core.Problem(503, "Parakeet is unavailable. Check its local model and Python environment on your Mac.")
    if not text.strip():
        raise core.Problem(422, "No speech detected. Try speaking closer to the microphone.")
    return {"text": text.strip()}


def open_tailscale():
    """Launch only the installed Mac application on an explicit desktop request."""
    try:
        subprocess.run(["/usr/bin/open", "/Applications/Tailscale.app"], check=True, timeout=5,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise core.Problem(503, "Open Tailscale from Applications, then check again.") from None


class TailscaleIssue(RuntimeError):
    def __init__(self, state):
        super().__init__("Connect this Mac to Tailscale first.")
        self.state = state


def identity():
    """Only invoked by a local check or enable action. Never return the raw user record."""
    try:
        data = json.loads(subprocess.check_output(
            [TS, "status", "--json"], timeout=8, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"HOME": str(Path.home()), "TAILSCALE_BE_CLI": "1", "PATH": "/usr/bin:/bin"}))
        state = data.get("BackendState")
        if state in ("NeedsLogin", "NoState"):
            raise TailscaleIssue("login")
        if state == "NeedsMachineAuth":
            raise TailscaleIssue("approval")
        machine = data["Self"]
        user = data["User"][str(machine["UserID"])]["LoginName"]
        dns = machine["DNSName"].lower().rstrip(".")
        if (data["BackendState"] == "Running" and machine.get("Online", True) and user.strip()
                and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net", dns) and len(dns) < 244):
            return hashlib.sha256(user.encode()).digest(), "https://" + dns + ":9443"
    except FileNotFoundError:
        raise TailscaleIssue("missing") from None
    except (OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.SubprocessError):
        pass
    raise TailscaleIssue("offline")


class Access:
    def __init__(self):
        self.lock = threading.RLock()
        self.enabled = True
        self.code = None
        self.renew()

    def renew(self):
        # Only the Mac can start a new pairing. Revoke the old session under the same lock.
        with self.lock:
            if not self.enabled:
                raise core.Problem(409, "Enable private access first.")
            previous = int(self.code) if self.code is not None else None
            number = secrets.randbelow(100_000_000 if previous is None else 99_999_999)
            if previous is not None and number >= previous:
                number += 1
            self.code = f"{number:08d}"
            self.attempts = 0
            self.digest = None
            self.set_deadline(CODE_SECONDS)

    def set_deadline(self, seconds):
        self.until = time.monotonic() + seconds
        self.expires_at = core.now() + seconds * 1000

    def expire(self):
        if time.monotonic() >= self.until or core.now() >= self.expires_at:
            self.digest = self.code = None

    def status(self, origin):
        with self.lock:
            self.expire()
            result = {"enabled": self.enabled, "paired": self.digest is not None, "url": origin + "/"}
            if self.code:
                result["code"] = self.code
            if self.code or self.digest:
                result["expires_at"] = self.expires_at
            return result

    def pair(self, body):
        with self.lock:
            self.expire()
            if self.attempts >= MAX_ATTEMPTS:
                raise core.Problem(429, "Too many attempts. Open Connect phone on your Mac to start again.")
            if not self.enabled or self.code is None:
                raise core.Problem(403, "Open Connect phone on your Mac to get a new code.")
            value = body.get("code")
            if (set(body) != {"code"} or not isinstance(value, str) or not re.fullmatch("[0-9]{8}", value)
                    or not hmac.compare_digest(self.code, value)):
                self.attempts += 1
                if self.attempts >= MAX_ATTEMPTS:
                    self.code = None
                    raise core.Problem(429, "Too many attempts. Open Connect phone on your Mac to start again.")
                raise core.Problem(403, "Check the code on the Mac.")
            self.code = None
            key = secrets.token_urlsafe(32)
            self.digest = hashlib.sha256(key.encode()).digest()
            self.set_deadline(SESSION_SECONDS)
            return {"key": key, "expires_at": self.expires_at}

    def check(self, headers):
        with self.lock:
            self.expire()
            keys = headers.get_all("X-Kestir-Phone", [])
            if (not self.enabled or not self.digest or len(keys) != 1
                    or not hmac.compare_digest(self.digest, hashlib.sha256(keys[0].encode()).digest())):
                raise core.Problem(401, "Pair this phone again on the Mac.")


def mobile_chat(record, grant=None):
    # Allowlist fields so new desktop features cannot silently expand mobile access.
    public = ("id", "archived", "pinned", "pin_rank", "source_seen", "last_sent_at", "last_finished_at", "earlier_count", "title", "provider", "updated_at", "group", "color", "effort", "parent_id",
              "parent_request_id", "status", "active_request_id", "active_effort", "active_provider", "queued_count",
              "active_created_at", "active_started_at")
    item = {key: record[key] for key in public if key in record}
    # Share only the flag. Marking a chat read on the desktop stays a local action.
    item["unread"] = bool(record.get("unread_request_id"))
    if record.get("action_blocked") is True and record.get("status") == "waiting":
        item["action_blocked"] = True
    for key in ("machine", "active_machine", "source_machine"):
        if record.get(key) in ("mac", "pc", "server", "cloud"):
            item[key] = record[key]
    allowed = writable(record) or bool(grant)
    if allowed and providers.valid_model_id(record.get("model")):
        item["model"] = record["model"]
        item["speed"] = record.get("speed", "standard")
    item.update(permission="read-only", workspace_id="default", phone_locked=not allowed)
    if grant:
        item.update(phone_grant=grant, permission=record["permission"])
    if "messages" in record:
        fields = ("request_id", "text", "reply", "status", "error", "created_at", "started_at", "finished_at", "has_image", "image_count", "has_previews", "provider")
        if allowed:
            fields += ("model", "effort", "speed")
        item["messages"] = [{k: msg[k] for k in fields if k in msg} for msg in record["messages"]]
        for source, target in zip(record["messages"], item["messages"]):
            info = source.get("run_info") or {}
            if allowed and info.get("ui_only") is True:
                target["run_info"] = {"ui_only": True, "without_memory": info.get("without_memory") is True}
                if info.get("continuity") in ("legacy", "boundary"):
                    target["run_info"]["continuity"] = info["continuity"]
            checks = info.get("checks")
            if isinstance(checks, dict) and checks.get("input_question") is True:
                target["input_question"] = True
            if source.get("status") in ("incomplete", "waiting"):
                reason = (source.get("run_info") or {}).get("reason")
                if reason in {"pending_changes", "pending_tools", "late_tool_failed", "agent_open", "agent_failed", "agent_no_result",
                              "awaiting_review", "promised_result", "missing_delivery", "missing_file", "server_unavailable",
                              "check_error", "user_decision", "operation_denied", "tools_unavailable", "open_unverified",
                              "open_failed", "verification_failed", "verification_missing", "plan_open"}:
                    target["run_reason"] = reason
                    facts = source["run_info"].get("checks")
                    if isinstance(facts, dict) and facts.get("input_question") is True:
                        target["input_question"] = True
                    if reason == "operation_denied":
                        code = (source["run_info"].get("controls") or {}).get("last_denial")
                        if code in ("additional_permissions", "edit_scope", "edit_unknown", "duplicate", "guard_error",
                                    "unsupported", "publish", "delete", "pay", "send", "dns", "write_api"):
                            target["blocked_action"] = code
    return item


def writable(record):
    return (record.get("machine", "mac") == "mac" and record.get("workspace_id") == "default"
            and record.get("permission") == "read-only")


def eligible_turn(chat, request_id, remote=None):
    # Match the saved settings for this exact turn as well as today's chat settings.
    row = chat.db.execute("SELECT chat_id,options,status,turn_provider FROM turns WHERE request_id=?",
                          (core.identifier(request_id),)).fetchone()
    if row:
        current, saved = chat._chat(row["chat_id"]), json.loads(row["options"])
        if not current["remote_enabled"]:
            return None
        if writable(current) and writable(saved):
            return row["status"]
        if (remote and remote.grant_for(chat, current)
                and (row["turn_provider"] in (None, current["provider"])
                     or remote.retained_turn(current["id"], request_id))
                and all(saved.get(k) == current[k] for k in ("machine", "permission",
                    core.REMOTE_FOLDERS.get(current["machine"], "workspace_id")))):
            return row["status"]


def refresh_target(chat, remote, headers, body):
    # Never hold the access or database lock while asking another computer for status.
    # chat_route checks the token, visibility and folder again after this call.
    handle = body.get("phone_target")
    if isinstance(handle, str) and not body.get("chat_id"):
        if match := phone_targets.HANDLE.fullmatch(handle):
            phone_targets.refresh(chat, match[1])
        return
    if not body.get("chat_id") or not body.get("phone_grant"):
        return
    with remote.lock, chat.lock:
        remote.check(headers)
        record = chat._chat(core.identifier(body["chat_id"]))
        if remote.grant_for(chat, record) != body["phone_grant"]:
            return
        target = record["machine"]
    if target == "pc":
        chat.pc_status()
    elif target == "server":
        chat.server_status()


def chat_route(chat, path, body, remote=None):
    """No generic extension forwarding. Validate and enqueue under the same reentrant lock."""
    def visible(record):
        if not record["remote_enabled"]:
            raise core.Problem(404, "Conversation not found.")
        return record

    def view(record, visible_ids=None):
        visible(record)
        item = mobile_chat(record, remote.grant_for(chat, record) if remote else None)
        for message in item.get("messages", ()):
            if message.get("has_previews") and not eligible_turn(chat, message["request_id"], remote):
                message.pop("has_previews")
        if remote and "messages" in record:
            item["phone_folder"] = phone_targets.folder_name(chat, record)
            if item.get("phone_grant"):
                item["phone_providers"] = phone_targets.chat_providers(chat, record)

        def shared(cid):
            if visible_ids is not None:
                return cid in visible_ids
            return chat.db.execute("SELECT 1 FROM chats WHERE id=? AND remote_enabled=1", (cid,)).fetchone()

        parent = item.get("parent_id")
        if parent and not shared(parent):
            item.pop("parent_id", None)
            item.pop("parent_request_id", None)
        elif parent and record.get("is_subsession"):
            item["is_subsession"] = True
        # Keep manual placement distinct from branch history, even at the folder root.
        placement = record.get("sidebar_parent")
        if placement is not None:
            item["sidebar_parent"] = placement if placement and shared(placement) else ""
        return item

    def detail(cid, *page):
        with chat.lock:
            visible(chat._chat(cid))  # Refuse before loading history or looking up page markers.
            return view(chat.detail(cid, *page))

    if body is None:
        if path == "/api/usage":
            return {}
        if path == "/api/phone-options":
            if remote:
                return dict(phone_targets.catalog(chat, remote, "mac"), targets=list(machines.configured()))
            return {"models": phone_targets.choices(chat.models), "claude": phone_targets.choices(chat.claude_models)}
        if remote and (target := phone_targets.ROUTE.fullmatch(path)):
            return phone_targets.catalog(chat, remote, target[1])
        if path == "/api/workspaces":
            return {"workspaces": [{"id": "default", "name": "Mac"}]}
        if match := core.PAGE_ROUTE.fullmatch(path):
            return detail(match[1], int(match[2]), match[3])
        if match := re.fullmatch(r"/api/changes/([0-9]{1,10}-[0-9]{1,24}(?:-[0-9]{1,10})?)", path):
            return chat.list_changed(match[1], phone=True)
        if path == "/api/phone-version":
            return {"version": PHONE_VERSION}
        if path == "/api/phone-agents":
            # Never include private chats, prompts, tool arguments or agent transcripts.
            with chat.lock:
                rows = chat.db.execute("""SELECT t.chat_id,t.request_id,a.id,a.name,a.status,a.created_at,a.finished_at
                    FROM agent_results a JOIN turns t ON a.request_id=t.request_id
                    JOIN chats c ON c.id=t.chat_id WHERE c.remote_enabled=1 AND c.archived=0
                    ORDER BY t.seq DESC,a.created_at LIMIT 120""")
                cards, latest = {}, {}
                for row in rows:
                    latest.setdefault(row["chat_id"], row["request_id"])
                    cards[row["id"]] = dict(row)
                for cid, rid in chat.db.execute("""SELECT c.id,t.request_id FROM chats c JOIN turns t
                        ON c.id=t.chat_id WHERE c.remote_enabled=1 AND c.archived=0 AND t.status='running'"""):
                    for a in events.subagents(cid):
                        if a["request_id"] == rid:
                            latest[cid] = rid
                            cards[a["id"]] = dict(chat_id=cid, request_id=rid, **{k:a[k] for k in
                                ("id", "name", "status", "created_at", "finished_at")})
                public = []
                for card in cards.values():
                    rid = card.pop("request_id")
                    if card["status"] != "unknown" or latest[card["chat_id"]] == rid:
                        public.append(card)
                return {"agents": sorted(public, key=lambda a:a["status"] != "running")}
        if path == "/api/chats":
            with chat.lock:
                rows = chat.list_chats(phone=True)["chats"]
                ids = {c["id"] for c in rows}
                return {"chats": [view(c, ids) for c in rows]}
        if match := re.fullmatch("/api/chats/" + ID, path):
            return detail(match[1])
        if path == "/api/drafts":
            return {"drafts": []}
        if match := re.fullmatch("/api/receipt/" + ID, path):
            with chat.lock:
                receipt = chat.receipt("phone_" + hashlib.sha256(match[1].encode()).hexdigest())
                if receipt["accepted"] and not chat._chat(receipt["chat_id"])["remote_enabled"]:
                    return {"accepted": False}
                return receipt
        if match := core.PROMPT_IMAGE_ROUTE.fullmatch(path):
            with chat.lock:
                if not eligible_turn(chat, match[1], remote):
                    raise core.Problem(404, "Image not found.")
                return chat.prompt_image(match[1], int(match[2]))
        if match := re.fullmatch("/api/progress/" + ID + r"(?:/since/([0-9]{1,6}))?", path):
            with chat.lock:
                status = eligible_turn(chat, match[1], remote)
                if status == "running":
                    job = next((j for j in chat.executing.values() if j.rid == match[1]), None)
                    started = job.started if job and match[2] is not None else None
                    state = events.read(match[1], started=started, chat_id=job.cid if job else None)
                    part = events.slice_text(state, match[2])
                    return {"status": status, "text": part.get("text", ""),
                            **({"tokens": part["tokens"]} if part.get("tokens") else {}),
                            **{k: part[k] for k in ("append", "offset", "waiting_for_tools", "waiting_for_agents",
                                                "elapsed_s", "silent_s", "pending_commands") if k in part}}
            if status:
                tokens = chat.saved_context(match[1])
                with chat.lock:
                    if eligible_turn(chat, match[1], remote) == status:
                        return {"status": status, "text": "", **({"tokens": tokens} if tokens else {})}
            return {}
    elif path in ("/api/messages", "/api/drafts", "/api/stop"):
        with chat.lock:
            if path == "/api/stop":
                if not eligible_turn(chat, body.get("request_id"), remote):
                    raise core.Problem(403, "Stop this message on the Mac.")
                return chat.stop(body)
            cid = body.get("chat_id")
            record = visible(chat._chat(cid)) if cid is not None else None
            grant = remote.grant_for(chat, record) if remote and record else None
            if record and not writable(record) and not grant:
                raise core.Problem(403, "This conversation is view-only on your phone. Start a new chat to write.")
            if path == "/api/drafts":
                return {"ok": True}
            # Never infer elevated permission from a stale read-only composer.
            # A grant is scoped to the paired phone and an exact chat configuration.
            if grant:
                if body.get("phone_grant") != grant:
                    raise core.Problem(403, "Reload this conversation before sending.")
                # A switch requires an explicit model and the same rights at this destination.
                if body.get("provider") != record["provider"] and (
                        not body.get("model") or body.get("provider") not in phone_targets.chat_providers(chat, record)):
                    raise core.Problem(403, "Reload this conversation before sending.")
                body = dict(body)
                body.pop("phone_grant")
            if "phone_target" in body:
                body = phone_targets.selection(chat, remote, body)
                permission = body["permission"]
            else:
                permission = record["permission"] if grant else "read-only"
                if (body.keys() - {"request_id", "chat_id", "text", "image", "images", "save_previews", "provider", "permission", "effort", "workspace_id", "model", "speed"}
                        or body.get("permission", "read-only") != permission
                        or body.get("workspace_id", "default") != "default"
                        or (cid is not None and "workspace_id" in body)):
                    raise core.Problem(403, "Use read-only mode in the default workspace.")
                target = record["machine"] if grant else "mac"
                claude = body.get("provider") == "claude"
                if target in core.REMOTE_FOLDERS:
                    info = (chat.pc_info if target == "pc" else chat.server_info) or {}
                    catalog = providers.claude_aliases() if claude else info.get("models", [])
                else:
                    catalog = chat.claude_models if claude else chat.models
                if "model" in body and not any(row["id"] == body["model"] for row in catalog):
                    raise core.Problem(403 if grant else 400, "Choose a model available on this computer.")
            # A Mac draft is cleared on matching request ID. Use a distinct,
            # deterministic namespace so retries survive reloads without touching it.
            rid = "phone_" + hashlib.sha256(core.identifier(body.get("request_id")).encode()).hexdigest()
            if chat.db.execute("SELECT 1 FROM drafts WHERE request_id=?", (rid,)).fetchone():
                raise core.Problem(409, "Choose a new request ID.")
            switching = grant and body["provider"] != record["provider"]
            if switching:
                # Carry only previously controllable requests across this phone's own switch.
                live = chat.db.execute("SELECT request_id FROM turns WHERE chat_id=? AND status IN ('queued','running')",
                                       (cid,))
                retained = {key for (key,) in live if eligible_turn(chat, key, remote)}
            ack = chat.submit(dict(body, permission=permission, request_id=rid))
            if switching:
                remote.grant_for(chat, chat._chat(cid), retained=retained)
            if cid is None:  # A retry may resolve to a previously created, now hidden chat.
                visible(chat._chat(ack["chat_id"]))
            return ack
    raise core.Problem(404, "Not available on this phone.")


# Neither the install manifest nor the saved start URL contains a pairing code.
MANIFEST = {"id": "/", "name": "KESTIR CODE", "short_name": "KESTIR CODE",
            "start_url": "/", "scope": "/", "display": "standalone", "orientation": "portrait",
            "background_color": "#0d0d0d", "theme_color": "#0d0d0d",
            "icons": [{"src": "/brand@2x.png", "sizes": "256x256", "type": "image/png"}]}
META = """<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="KESTIR CODE">
<meta name="mobile-web-app-capable" content="yes"><link rel="manifest" href="/manifest.webmanifest">
<style>
html[data-rotate] {overflow:hidden;background:var(--bg,#111)}
html[data-rotate] body {visibility:hidden!important;pointer-events:none}
html[data-rotate]::after {
  content:"Turn your phone upright";position:fixed;inset:0;display:grid;place-items:center;
  color:var(--ink,#fff);background:var(--bg,#111);font:500 17px/1.5 system-ui;z-index:2147483647;
}
</style>
<script>
(() => {
  const orientation=screen.orientation;
  try { orientation?.lock?.('portrait')?.catch(()=>{}); } catch {}
  function fitPortrait(){
    // The soft keyboard can make a portrait viewport wider than it is tall.
    const sideways=typeof window.orientation==='number' ? Math.abs(window.orientation)===90 :
      orientation?.type ? orientation.type.startsWith('landscape') :
      screen.width>screen.height;
    document.documentElement.toggleAttribute('data-rotate',sideways);
    if(document.body)document.body.inert=sideways;
  }
  fitPortrait();
  for(const event of ['orientationchange','resize','pageshow','DOMContentLoaded'])
    window.addEventListener(event,fitPortrait);
  orientation?.addEventListener?.('change',fitPortrait);
})();
</script>"""

LOGIN = ("""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
""" + META + """<title>KESTIR CODE</title>
<link rel="icon" href="/favicon.ico" type="image/x-icon"><link rel="apple-touch-icon" href="/brand@2x.png">
<style>
:root{color-scheme:light dark;font:16px -apple-system,BlinkMacSystemFont,Arial,sans-serif;
--bg:#fff;--ink:#151515;--dim:#606060;--line:#d5d5d5;--focus:#275440;--error:#a5372b}
@media(prefers-color-scheme:dark){:root{--bg:#0d0d0d;--ink:#fafafa;--dim:#aaa;--line:#383838;--focus:#a0cdb3;--error:#f6998e}}
*{box-sizing:border-box}
body{margin:0;min-height:100dvh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
padding:max(20px,env(safe-area-inset-top)) max(22px,env(safe-area-inset-right)) max(20px,env(safe-area-inset-bottom)) max(22px,env(safe-area-inset-left))}
main{width:min(100%,348px);min-width:0}
.brand{display:flex;align-items:center;gap:10px;font-size:15px;font-weight:600;letter-spacing:-.3px}
h1{font-size:clamp(24px,7vw,29px);line-height:1.15;letter-spacing:-.8px;margin:32px 0 10px}
p{font-size:15px;line-height:1.48;color:var(--dim);margin:0}
#code,button{width:100%;height:50px;border-radius:12px;border:1px solid var(--line);font:inherit}
#code{background:var(--bg);color:var(--ink);font-size:24px;letter-spacing:.28em;padding-left:.28em;
font-variant-numeric:tabular-nums;text-align:center;margin:20px 0 0;caret-color:var(--focus)}
#code::placeholder{opacity:.55;color:var(--dim)}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
button{color:var(--bg);background:var(--ink);border:0;font-weight:600}
button:disabled{opacity:.5}
label{display:flex;align-items:center;gap:9px;min-height:54px;font-size:14px;line-height:1.35}
#remember{accent-color:var(--focus);width:18px;height:18px;margin:0;flex:none}
#result{font-size:14px;min-height:2.9em;margin:10px 0 0;color:var(--error)}
#install{font-size:14px;padding-top:16px;border-top:1px solid var(--line)}
#result:empty{min-height:0;margin-bottom:18px}
#retry{margin-top:14px}
#install strong{font-weight:550;color:var(--ink)}
#match{display:block;color:var(--ink);font:600 30px/1.5 ui-monospace,Menlo,monospace;letter-spacing:.13em;margin:16px 0}
#result:has(#match){color:var(--dim);font-size:16px}
@media(display-mode:standalone){#install{display:none}}
@media(max-height:500px){h1{margin-top:16px}#code{margin-top:12px}#install{display:none}}
</style></head><body><main>
<div class="brand"><img src="/brand@2x.png" width="32" height="32" alt="">KESTIR CODE</div>
<h1>Connect to your Mac</h1>
<p id="pair-help">Enter the 8-digit code shown in <strong>Connect phone</strong> on your Mac.</p>
<form id="pair">
<input id="code" aria-label="8-digit code" inputmode="numeric" autocomplete="one-time-code" enterkeyhint="go"
       pattern="[0-9]{8}" maxlength="8" placeholder="00000000" required>
<label><input type="checkbox" id="remember">Remember this phone for up to 12 hours</label>
<button id="connect" type="submit">Connect</button></form>
<p id="result" role="status"></p>
<button type="button" id="retry" hidden>Try again</button>
<p id="install"><strong>Want an app icon?</strong> Before you tap Connect, choose <strong>Add to Home Screen</strong> or <strong>Install</strong> in your browser’s Share or ⋮ menu. Open the new icon and type the 8 digits from your Mac.</p>
</main><script>
(() => {
  const field=document.querySelector('#code'), note=document.querySelector('#result');
  const button=document.querySelector('#connect'), key='kestir.phone.v1', savedKey='kestir.remember.v1';
  const remember=document.querySelector('#remember'), retry=document.querySelector('#retry');
  retry.onclick=()=>location.reload();
  if (location.hash) {
    const fragment=location.hash.slice(1);
    history.replaceState(null,'',location.pathname);
    if(remember.hasAttribute('data-remote') && /^[0-9]{8}$/.test(fragment)){
      field.value=fragment;
      document.querySelector('#pair-help').textContent='Tap Connect to use this browser, or add an app icon first as shown below.';
    }
  }
  if (navigator.standalone) document.querySelector('#install').hidden=true;
  const options={credentials:'omit',cache:'no-store',redirect:'error'};
  function clearSaved(token) {
    try {
      if (!token || JSON.parse(localStorage.getItem(savedKey))?.key===token) localStorage.removeItem(savedKey);
    } catch {}
  }
  async function enter(token) {
    button.disabled=true;
    try {
      const response=await fetch('/app',{...options,headers:{'X-Kestir-Phone':token}});
      if(response.status===401){
        sessionStorage.removeItem(key); clearSaved(token);
        failed(); return;
      }
      if(!response.ok) throw Error();
      const html=await response.text();
      sessionStorage.setItem(key,token);
      document.open(); document.write(html); document.close();
    } finally {button.disabled=false}
  }
  function failed(){
    if(!note.isConnected)return;
    document.querySelector('#pair').hidden=true;
    document.querySelector('#install').hidden=true;
    document.querySelector('h1').textContent='Connection interrupted';
    document.querySelector('#pair-help').textContent='Open Connect phone on your Mac. If access ended, start again and scan the new QR code.';
    note.replaceChildren();
    retry.hidden=false;
  }
  field.oninput=()=>{field.value=field.value.replace(/[^0-9]/g,''); note.textContent=''};
  document.querySelector('#pair').onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled)return;
    button.disabled=true; note.textContent='';
    if(remember.hasAttribute('data-remote'))document.querySelector('#pair-help').textContent='Enter the 8-digit code shown in Connect phone on your Mac.';
    const persistent=remember.checked && remember.hasAttribute('data-remote');
    if(persistent){
      try {localStorage.setItem(savedKey+'.test','1'); localStorage.removeItem(savedKey+'.test')}
      catch {note.textContent='Allow website storage or uncheck Remember this phone.'; button.disabled=false; return}
    }
    try {
      const sent=field.value; field.value='';
      const response=await fetch('/api/pair',{...options,method:'POST',
        headers:{'X-Kestir':'1','Content-Type':'application/json'},body:JSON.stringify({code:sent,...(persistent && {remember:true})})});
      const data=await response.json();
      if(!response.ok){note.textContent=data.error; return}
      if(data.verify){
        const form=document.querySelector('#pair');
        form.hidden=true;
        document.querySelector('#install').hidden=true;
        document.querySelector('h1').textContent='Confirm on your Mac';
        document.querySelector('#pair-help').textContent='Only approve if both devices show the same number.';
        const match=document.createElement('strong');
        match.id='match'; match.textContent=data.verify;
        note.replaceChildren(match,'Waiting for approval on your Mac…');
        const deadline=Date.now()+125000;
        for(;;){
          if(Date.now()>deadline)throw Error();
          await new Promise(resolve=>setTimeout(resolve,1100));
          const check=await fetch('/api/pair-status',{...options,headers:{'X-Kestir-Phone':data.key}});
          if(!check.ok) throw Error();
          const status=await check.json();
          if(status.paired){data.expires_at=status.expires_at; break}
        }
      }
      sessionStorage.setItem(key,data.key);
      clearSaved();
      if(remember.checked && (!data.verify || persistent)) {
        try {localStorage.setItem(savedKey, JSON.stringify({key:data.key,expires_at:data.expires_at}))} catch {}
      }
      await enter(data.key);
    } catch {failed()} finally {button.disabled=false}
  };
  let saved;
  try {
    saved=JSON.parse(localStorage.getItem(savedKey));
    if(!saved || !(saved.expires_at>Date.now() || (saved.expires_at===null && remember.hasAttribute('data-remote')))) {clearSaved(); saved=null}
  } catch {remember.checked=false;remember.disabled=true}
  const existing=saved?.key || sessionStorage.getItem(key);
  if(existing && !field.value){
    document.querySelector('#pair').hidden=true;
    document.querySelector('#install').hidden=true;
    const hint=document.querySelector('#pair-help'), previous=hint.textContent;
    hint.textContent='Opening your chats…';
    enter(existing).catch(failed).finally(()=>{
      if(hint.isConnected && retry.hidden){
        hint.textContent=previous;
        document.querySelector('#pair').hidden=false;
        document.querySelector('#install').hidden=!!navigator.standalone;
      }
    });
  }
})();
</script></body></html>""").encode()


REMOTE_LOGIN = (LOGIN.replace(b"Connect to your Mac", b"Remote Sessions")
                .replace(b'id="remember">Remember this phone for up to 12 hours',
                         b'id="remember" data-remote checked>Remember this phone until disconnected')
                .replace(b"on your Mac.</p>", b"on your Mac. Then compare the numbers on both screens.</p>"))


PHONE = META + """<style>
#panel-entry,#extra-panel,#footer-settings,#footer-machine,#footer-analytics,
#header-agents,#permission,#machine,#pc-state,#edit-chat,#branch,.branch-here,#extra-meta,#extra-tools,#extra-nav,
#dock .meta,#dock:has(#composer[hidden]) #queued,main:has(#composer[hidden]) :is(.cancel-turn,.recover-prompt),
#dock:has(#composer:not([hidden])) #mobile-note{display:none!important}
/* A fixed phone header and thumb controls surround the scrollable conversation list. */
#sidebar{
  --row-size:clamp(14px,calc((var(--text-size,15px) + 2px) * .85),19px);--row-height:max(44px,calc(var(--row-size) * 2.7));
  --side:#f5f5f2;--dim:#595955;--hover:#eaeae6;--selection:#e6e6e1;
  background:var(--side);border:0;overflow:visible;padding: max(10px,env(safe-area-inset-top)) 12px max(14px,env(safe-area-inset-bottom));
}
:root[data-theme=dark] #sidebar{--side:#171717;--dim:#b7b7b2;--hover:#242424;--selection:#30302f}
@media(min-width:761px){#sidebar{flex-basis:clamp(332px,32vw,420px)}}
#sidebar .brand{height:54px;font-size:18px;letter-spacing:-.65px;font-weight:650;gap:9px;padding:0 4px 0 7px;white-space:nowrap}
#sidebar .mark{width:32px;height:32px;border-radius:8px}
#sidebar .icon{width:44px;height:44px;color:var(--ink);border-radius:50%}
#sidebar .icon svg{width:22px;height:22px}
#sidebar #close-sidebar{margin-left:0}
#sidebar :is(#toggle-search,#close-sidebar,#phone-settings,#archive-filter),#main header :is(#open-sidebar,#quick-new){
  background:var(--phone-button);
  box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--ink) 10%,transparent),0 2px 6px #00000006;
}
#sidebar #toggle-search[aria-expanded=true]{background:var(--selection)}
#sidebar #search{flex:none;padding:0 14px;min-height:46px;font-size:17px;border-radius:14px;margin:6px 0}
#sidebar #chat-space{border:0;flex:0 1 auto;min-height:0}
#sidebar #chats{max-height:100%}
#sidebar #chats,#sidebar #draft-section{overscroll-behavior:contain;scrollbar-width:none;overflow-x:hidden}
#sidebar #draft-section{padding:0;border-top:0;max-height:28dvh}
#sidebar .list-heading,#sidebar #conversation-heading,#sidebar .group,#sidebar .day{
  height:44px;font-size:13px;line-height:1.25;color:var(--dim);font-weight:500;
}
#sidebar :is(#conversation-heading,.group,.day){padding:0 12px}
#sidebar :is(#conversation-heading,.day){height:36px;padding-top:4px}
#sidebar .group .twist{width:18px;height:18px;margin-left:auto}
#sidebar .group[aria-expanded=true] .twist{transform:rotate(180deg)}
#sidebar #active-filter{height:44px}
#sidebar #archive-filter,#sidebar .custom-group .group{font-size:var(--row-size);font-weight:400;height:var(--row-height);color:var(--ink);gap:10px;border-radius:13px}
#sidebar :is(#archive-filter,.custom-group .group) svg:not(.twist){width:18px;height:18px}
#sidebar .group-count,#sidebar #draft-section .draft-count{font-size:13px}
/* Keep folder names on the same axis as chats, with a separate trailing count and arrow. */
#sidebar .folder-heading{height:36px;display:flex;align-items:center;padding:0 12px;color:var(--dim);font-size:13px;font-weight:500}
#sidebar .folder-heading:not(:first-child){height:36px;padding-top:4px}
#sidebar #chats .custom-group{border-radius:13px}
#sidebar .custom-group .group{font-weight:500;text-align:left}
@media(hover:none){
  #sidebar #chats .custom-group,#sidebar .custom-group .group:not(:active){background:transparent}
}
#sidebar .custom-group .group .truncate{flex:1}
#sidebar .custom-group .group-count{font-weight:400;flex:none}
#sidebar .custom-group .group .twist{order:1;margin-left:-6px;color:var(--dim)}
#sidebar .custom-group .group[aria-expanded=true] .twist{transform:none}
#sidebar .custom-group .group svg:not(.twist){color:var(--dim)}
#sidebar .tree-row .chat,#sidebar .draft-open,#sidebar .draft-row{
  font-size:var(--row-size);height:var(--row-height);line-height:1.25;letter-spacing:-.2px;
  color:var(--ink);border-radius:14px;margin:0;gap:10px;
}
#sidebar .chat{padding:0 12px}
#search:not(:placeholder-shown) ~ #chat-space .tree-row .chat{height:auto;min-height:var(--row-height);padding-block:7px}
#search:not(:placeholder-shown) ~ #chat-space .chat .truncate{
  display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;white-space:normal;overflow-wrap:anywhere;
}
#sidebar .draft-open{padding:0 48px 0 12px}
#sidebar .draft-delete{width:44px;height:44px;right:0}
#sidebar :is(.draft-delete,.draft-open,.chat) svg:first-child{width:18px;height:18px}
:root #sidebar #chats .chat[aria-current=true]{background:var(--selection)}
#sidebar .chat time:not([data-since],.family-age),#sidebar .chat[data-machine=mac] .host-mark{display:none}
#sidebar .chat time,#sidebar .chat .small{font-size:13px}
#sidebar .chat .host-mark{width:18px;height:18px}
#sidebar .chat .draft-mark{width:16px;height:16px}
#sidebar .tree-row[data-child]{--indent:min(36px,var(--tree-offset))!important}
#sidebar .tree-row[data-folder-member]{--indent:min(62px,calc(var(--tree-offset) + 17px))!important}
#sidebar .tree-row[data-child]::before{display:none}
#sidebar .tree-row[data-folder-member]::before{
  content:"";display:block;position:absolute;left:22px;top:0;bottom:0;width:0;height:auto;
  border:0;border-left:1px solid color-mix(in srgb,var(--ink) 16%,transparent);pointer-events:none
}
#sidebar .tree-row[data-folder-member]:not(:has(+ .tree-row[data-folder-member]))::before{bottom:50%}
#sidebar .tree-row .toggle{height:44px;width:44px;border-radius:50%}
#sidebar .tree-row .toggle svg{width:18px;height:18px}
#sidebar .tree-row:not([data-folder-member]) .toggle+.chat{padding-left:46px}
#sidebar .tree-row:not([data-folder-member]) .toggle+.chat svg:first-child{display:none}
/* The 44px disclosure target ends where the chat icon starts. */
#sidebar .tree-row[data-folder-member] .toggle{left:calc(var(--indent) - 32px)}
#sidebar .tree-row[data-folder-member] .toggle svg{background:var(--side);box-shadow:0 0 0 3px var(--side)}
#sidebar .tree-row[data-folder-member] .toggle+.chat{padding-left:12px}
#sidebar .tree-row[data-folder-member] .chat{gap:10px}
#sidebar .tree-row[data-folder-member] .chat time[data-since]{margin-left:-4px}
/* A long timer and the computer icon must not squeeze the title down to one letter. */
@container (max-width:310px){
  #sidebar .tree-row[data-child] .chat:has(time[data-since]){
    display:grid;grid-template-columns:21px 8px max-content auto 1fr;grid-template-rows:auto auto;
    align-content:center;column-gap:7px;row-gap:2px;min-height:54px
  }
  #sidebar .tree-row[data-child] .chat:has(time[data-since]) svg:first-child{grid-row:1/3}
  #sidebar .tree-row[data-child] .chat:has(time[data-since]) .truncate{grid-column:2/-1;grid-row:1}
  #sidebar .tree-row[data-child] .chat:has(time[data-since]) .session-dot{grid-column:2;grid-row:2}
  #sidebar .tree-row[data-child] .chat time[data-since]{grid-column:3;grid-row:2;margin:0;color:var(--dim);font-size:13px}
  #sidebar .tree-row[data-child] .chat:has(time[data-since]) .host-mark{grid-column:4;grid-row:2;width:15px;height:15px}
  #sidebar .tree-row[data-child] .chat:has(time[data-since]) .draft-mark{grid-column:5;grid-row:2}
}

#sidebar #draft-section .group{background:var(--side)}
#sidebar .draft-expand,#sidebar .empty{font-size:14px;min-height:44px}
#sidebar #archive-filter{padding-inline:12px;margin:6px 0}
#sidebar #archive-filter[aria-expanded=true]{background:var(--selection)}
#sidebar .foot{border:0;padding:10px 0 0;margin-top:auto;gap:12px;justify-content:space-between}
#sidebar .foot :is(#phone-settings,#new-chat){margin:0;min-height:46px;border-radius:24px;padding:0 16px;
  font-size:15px;font-weight:500;line-height:1;gap:8px;justify-content:center}
#sidebar .foot #phone-settings{color:var(--ink)}
#sidebar .foot #new-chat{background:var(--ink);color:var(--bg);flex:1}
#sidebar .foot :is(#phone-settings,#new-chat) svg:first-child{color:inherit;width:19px;height:19px}
:root{--phone-button:#fff;--phone-sheet:#f4f4f4}
:root[data-theme=dark]{--phone-button:#292929;--phone-sheet:#191919}
button,select{touch-action:manipulation;-webkit-tap-highlight-color:transparent}
button{-webkit-user-select:none;user-select:none}
#main header :is(#open-sidebar,#quick-new),#main :is(#attach,#send){width:44px;height:44px;border-radius:50%}
#main #stop{min-height:44px}
#main header :is(#open-sidebar,#quick-new) svg{width:20px;height:20px}
#main #send:disabled{background:var(--phone-button);box-shadow:inset 0 0 0 1px var(--line)}
#main #send:enabled{background:var(--ink);color:var(--bg)}
@media(hover:none){
  #sidebar :is(.chat,.group,.toggle,.draft-open):not([aria-current=true],[id]):hover,
  #main .picker:has(select:enabled):hover{background:transparent}
  #main #send:enabled:hover{opacity:1}
}
#sidebar button:enabled:active,#main button:enabled:active,dialog button:enabled:active{opacity:.66}
#sidebar #chats :is(.chat,.group):enabled:active{background:var(--selection)}
#sidebar #usage{padding:9px 0 0;margin-top:8px;border-color:var(--line)}
#sidebar #usage:empty,body.typing #sidebar #usage{display:none}
:is(#usage,#phone-accounts) .usage-row{
  display:grid;grid-template-columns:minmax(0,1.3fr) repeat(2,minmax(60px,.85fr));
  align-items:center;gap:14px;padding:0 12px;color:var(--ink);font-size:14px;min-height:44px;
}
:is(#usage,#phone-accounts) .usage-row:first-child{
  color:var(--dim);font-size:12px;font-weight:500;min-height:24px;line-height:1.3;padding:0 12px;
}
:is(#usage,#phone-accounts) .usage-row svg{width:17px;height:17px}
:is(#usage,#phone-accounts) .usage-row .quota{display:grid;grid-template-columns:1fr;gap:4px;font-size:13px}
:is(#usage,#phone-accounts) .usage-row .quota-track{height:4px;width:100%;background-color:color-mix(in srgb,var(--ink) 13%,transparent)}
:is(#usage,#phone-accounts) .usage-row .no-reading{grid-column:2/-1;color:var(--dim);font-size:13px}
#usage .usage-row:hover{box-shadow:none}
#phone-options,#account-details{width:min(100%,480px);max-width:100%;max-height:92dvh;overflow:auto;overscroll-behavior:contain;
  margin:auto auto 0;background:var(--phone-sheet);padding:14px 18px max(18px,env(safe-area-inset-bottom));border:0;
  border-radius:24px 24px 0 0;box-shadow:0 -1px 0 var(--line);color:var(--ink)}
:is(#phone-options,#account-details)::backdrop{background:#0008}
:is(#phone-options,#account-details) h2{display:flex;align-items:center;justify-content:space-between;min-height:44px;
  font-size:21px;font-weight:600;letter-spacing:-.55px;margin:0 0 14px 3px}
#phone-options h2 button{height:44px;width:44px;background:var(--phone-button);border-radius:50%}
#phone-options h2 svg{width:20px;height:20px}
#phone-accounts,#phone-appearance{margin-bottom:16px;background:var(--phone-button);border-radius:16px;overflow:hidden}
#phone-accounts{padding:10px 2px 4px}
#phone-accounts .usage-row{font-size:15px;min-height:49px}
#phone-accounts .usage-row:first-child{font-size:13px;min-height:24px}
#phone-options #theme,#phone-options label,#phone-options #disconnect-phone{display:flex;justify-content:space-between;align-items:center;
  width:100%;height:auto;min-height:52px;color:var(--ink);margin:0;padding:0 14px;font-size:16px;font-weight:400;border-radius:0}
#phone-refresh{display:flex;width:100%;align-items:center;justify-content:space-between;padding:0 16px;
  min-height:50px;background:var(--phone-button);border-radius:16px;margin-bottom:12px;font-size:16px}
#phone-refresh small{color:var(--dim);font-size:14px}
#phone-refresh-note:not(:empty){display:block;font-size:14px;margin:0 12px 12px;color:var(--dim)}
#sidebar .sidebar-agent,#sidebar .sidebar-agent-more{min-height:44px;font-size:var(--row-size);padding-left:calc(var(--indent) + 32px)}
#sidebar .sidebar-agent{color:var(--ink)}
#sidebar .tree-row:has(.toggle[aria-expanded=true]) .child-count{display:none}
#sidebar .chat time[data-since]::before{content:"Running ";font-size:12px}
#sidebar .chat time[aria-label^="Queued"]::before{content:"Queued "}
#sidebar .sidebar-agent .agent-clock{font-size:12px}
#sidebar .sidebar-agent .agent-clock time[title^="Done"]::before{content:"Done "}
#sidebar .sidebar-agent .agent-clock time[data-since]::before{content:"Running "}
#sidebar .sidebar-agent::before{top:0;height:22px;left:calc(var(--indent) + 9px)}
#sidebar .tree-row[data-nested] .chat svg:first-child{color:var(--mac-mark)}
#sidebar .tree-row[data-nested][data-folder-member]::before{left:calc(var(--indent) - 6px);bottom:50%;width:13px;border-bottom:1px solid var(--line);border-bottom-left-radius:6px}
#phone-options #theme{border-top:1px solid var(--line)}
#phone-options #theme::after{content:"";width:46px;height:28px;border-radius:16px;background:
  radial-gradient(circle at 14px 14px,#fff 10px,transparent 11px),#777}
#phone-options #theme[aria-pressed=true]::after{background:radial-gradient(circle at 32px 14px,#fff 10px,transparent 11px),#358456}
#phone-options #font-size{max-width:none;min-height:44px;font-size:16px;text-align:right}
#phone-options #disconnect-phone{background:var(--phone-button);border-radius:16px;color:var(--error);justify-content:center}
#account-body{font-size:15px}
#account-body :is(.observed,.remaining,.missing){font-size:13px}
#account-details #account-close{width:100%;min-height:46px;border-radius:24px;font-size:16px}
@media(min-width:650px){#phone-options,#account-details{margin:auto;border-radius:24px}}
@media(max-width:760px){
  #sidebar{width:min(100%,430px);padding-inline:max(12px,env(safe-area-inset-left)) max(12px,env(safe-area-inset-right))}
  body.typing #sidebar{position:absolute;padding-top:0;padding-bottom:6px}
  body.typing #sidebar .brand{height:48px}
  body.typing #sidebar:has(#search:not([hidden])) :is(#draft-section,#archive-filter,.foot){display:none}
  body.typing #sidebar .foot{padding-top:4px}
}
#sidebar .foot #archive-filter{width:46px;height:46px;justify-content:center;margin:0;padding:0;border-radius:50%}
#sidebar .foot #archive-filter .twist{display:none}
#sidebar .foot #archive-filter span{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
#phone-account-link{display:none}
@media(max-height:680px){
  #sidebar #usage{display:none}
  #sidebar #phone-account-link{display:flex;align-items:center;min-height:48px;margin-top:6px;padding:0 12px;
    font-size:14px;gap:7px;border-top:1px solid var(--line);border-radius:0}
  #phone-account-link span{margin-right:auto;font-size:13px;color:var(--dim)}
  #phone-account-link svg{width:16px;height:16px}
  #phone-account-link svg:last-child{transform:rotate(-90deg);color:var(--dim)}
  body.typing #sidebar #phone-account-link{display:none}
  #sidebar .foot{padding-top:6px;gap:8px}
}
@media(max-height:440px){
  #sidebar #phone-account-link{display:none}
  #sidebar .brand{height:46px}
  #sidebar{padding-block:4px}
}
@media(max-width:360px){
  #sidebar .brand{font-size:16px;gap:6px}
  #sidebar .foot :is(#phone-settings,#new-chat){padding-inline:10px}
  :is(#usage,#phone-accounts) .usage-row{gap:9px;padding-inline:10px}
}
body{padding:env(safe-area-inset-top) env(safe-area-inset-right) 0 env(safe-area-inset-left)}
body.typing{height:var(--visible-height);position:absolute;inset:var(--visible-top) 0 auto;padding-top:0}
body.typing #main #dock{padding-bottom:6px}
body.typing #main.home #dock{padding-top:48px}
body.typing #main #message{max-height:min(110px,calc(var(--visible-height) * .22))}
body.typing #main header{height:44px;min-height:44px}
#main .choices{min-width:0;width:100%;order:-1;gap:0 6px;flex-wrap:wrap}
#main .choices select{font-size:14px;min-height:44px;max-width:100%;text-overflow:ellipsis}
#main #model{flex:1 1 calc(100% - 115px);min-width:0}
#main #effort,#main #speed{flex:0 1 auto;max-width:48%}
#main .choices .picker{flex:none;padding-inline:0}
#main .actions{gap:14px}
#main #dictate{width:44px;height:44px;touch-action:none;-webkit-touch-callout:none;user-select:none;-webkit-user-select:none}
#main #dictate[aria-pressed=true]{color:var(--bg);background:var(--error)}
#dictate[aria-pressed=true] svg{display:none}
#dictate[aria-pressed=true]::after{content:"";width:14px;height:14px;border-radius:3px;background:currentColor}
#main #dictate[aria-disabled=true]{color:var(--dim);cursor:default}
#dictate[aria-disabled=true] svg{display:none}
#dictate[aria-disabled=true]::after{content:"";width:4px;height:4px;border-radius:50%;background:currentColor;box-shadow:-7px 0,7px 0}
#voice-bar{display:flex;align-items:center;gap:8px;min-height:44px;font-size:14px;color:var(--dim);padding-left:3px}
#voice-bar time{font-variant-numeric:tabular-nums;color:var(--ink)}
#voice-bar[data-recording] span{color:var(--error);font-weight:550}
#voice-bar button{margin-left:auto;min-height:44px;padding:0 6px;color:var(--ink);font-weight:500}
#main .tools{flex-wrap:wrap}
#dock #mobile-note{padding:12px 0 4px;line-height:1.5;text-align:center}
@media(max-width:355px){#main .choices select{font-size:12px}#main .choices{gap:2px}}
</style>
<script>
(() => {
  const request = window.fetch.bind(window);
  const key='kestir.phone.v1', savedKey='kestir.remember.v1';
  function forget(token) {
    if(sessionStorage.getItem(key)!==token)return;
    sessionStorage.removeItem(key);
    try {if(JSON.parse(localStorage.getItem(savedKey))?.key===token)localStorage.removeItem(savedKey)} catch {}
    if(document.querySelector('meta[name="kestir-remote"]')){
      // Disconnect also tears down the public address. Clear the chat without
      // asking a now-unreachable server for the login screen.
      const closed='<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'+
        '<title>KESTIR CODE</title><body style="color-scheme:light dark;font:16px/1.5 system-ui;margin:12vh 8vw">'+
        '<h2>Phone disconnected</h2>To pair again, open More &gt; Remote Sessions on your Mac.</body>';
      // Navigate away so the old document's timers and observers stop together.
      location.replace(URL.createObjectURL(new Blob([closed],{type:'text/html'})));
    }else location.replace('/');
  }
  window.fetch = async (path,options={})=>{
    if(typeof path!=='string' || !path.startsWith('/api/')) return request(path,options);
    if(path==='/api/drafts')return new Response(JSON.stringify(options.method==='POST'?{ok:true}:{drafts:[]}));
    const target=new URL(path,location.origin);
    if(target.origin!==location.origin)throw Error('Local requests only.');
    const headers=new Headers(options.headers), token=sessionStorage.getItem(key);
    headers.set('X-Kestir-Phone',token||'');
    const response=await request(target,{...options,headers,credentials:'omit',redirect:'error'});
    if(response.status===401 && token)forget(token);
    return response;
  };
  document.addEventListener('DOMContentLoaded',()=>{
    const viewport=window.visualViewport;
    if(viewport){
      // iOS can move the visual viewport without resizing the page layout.
      const fit=()=>{
        const typing=viewport.scale===1 && innerHeight-viewport.height>110;
        document.body.classList.toggle('typing',typing);
        if(typing){
          document.body.style.setProperty('--visible-top',viewport.offsetTop+'px');
          document.body.style.setProperty('--visible-height',viewport.height+'px');
        }
      };
      viewport.addEventListener('resize',fit);
      viewport.addEventListener('scroll',fit);
      fit();
    }
    const button=document.createElement('button');
    button.id='disconnect-phone';button.textContent='Disconnect';button.type='button';
    button.onclick=async()=>{
      button.disabled=true;
      const token=sessionStorage.getItem(key);
      try {
        await window.kestir.api('disconnect',{});
        forget(token);
      } catch {
        button.textContent='Retry disconnect';
        button.disabled=false;
      }
    };
    const byId=id=>document.getElementById(id);
    const close=byId('close-sidebar'), search=byId('toggle-search');
    close.before(search);
    close.querySelector('use').setAttribute('href','#close');
    search.setAttribute('aria-controls','search');
    const settings=document.createElement('button');
    settings.id='phone-settings';
    settings.type='button';
    settings.setAttribute('aria-label','Phone settings');
    settings.setAttribute('aria-haspopup','dialog');
    settings.append(byId('footer-settings').querySelector('svg').cloneNode(true));
    settings.append('Settings');
    document.querySelector('#sidebar .foot').append(settings,byId('new-chat'));
    const dialog=document.createElement('dialog');
    dialog.id='phone-options';
    dialog.setAttribute('aria-labelledby','phone-options-title');
    dialog.innerHTML='<h2><span id="phone-options-title">Phone settings</span>'+
      '<button aria-label="Close settings"><svg><use href="#close"/></svg></button></h2>'+
      '<button id="phone-refresh"><span>↻ &nbsp; Reload app</span><small>v__PHONE_VERSION__</small></button>'+
      '<span id="phone-refresh-note" role="status"></span>'+
      '<section id="phone-accounts" aria-label="Mac accounts"></section>'+
      '<div id="phone-appearance"><label for="font-size">Text size</label></div>';
    dialog.querySelector('button').onclick=()=>dialog.close();
    const theme=byId('theme'), size=byId('font-size');
    theme.textContent='Dark mode';
    size.title='Text size';
    size.setAttribute('aria-label','Text size');
    dialog.querySelector('label').append(size);
    dialog.querySelector('#phone-appearance').append(theme);
    dialog.append(button);
    document.body.append(dialog);
    const remote=!!document.querySelector('meta[name="kestir-remote"]');
    byId('usage').hidden=byId('phone-accounts').hidden=!remote;
    const archive=byId('archive-filter'), shortScreen=matchMedia('(max-height:680px)');
    const placeArchive=()=>{
      if(shortScreen.matches) settings.after(archive);
      else byId('usage').before(archive);
    };
    shortScreen.addEventListener('change',placeArchive);
    placeArchive();
    if(remote){
      const compact=document.createElement('button');
      compact.id='phone-account-link';
      compact.setAttribute('aria-haspopup','dialog');
      compact.innerHTML='<span>Mac accounts</span><svg><use href="#codex"/></svg>Codex '+
        '<svg><use href="#claude"/></svg>Claude<svg><use href="#down"/></svg>';
      compact.onclick=()=>openAccount();
      byId('usage').after(compact);
      renderUsage();
    }
    const refresh=byId('phone-refresh'), note=byId('phone-refresh-note');
    let pending=false, loading=false, checking=false;
    const unsafe=()=>dictating || byId('message').value || Array.from(drafts.values()).some(d=>
      d.text || d.sending || d.reading || d.checking || d.phoneSaving || d.unconfirmed ||
      d.shots.length || d.outbox?.length || d.afterFailure || d.inFlight);
    async function reloadPhone(manual=false){
      if(loading || document.hidden || (!manual && (!pending || document.querySelector('dialog[open]') ||
          (narrow.matches && !byId('sidebar').hidden) || document.activeElement===byId('message')))) return;
      if(unsafe()){
        if(manual) note.textContent=dictating?'Finish dictation first.':'Finish your drafts before reloading.';
        return;
      }
      loading=true;
      try{
        const res=await fetch('/api/phone-version',{cache:'no-store',signal:AbortSignal.timeout(8000)});
        if(!res.ok) throw Error();
        if(unsafe() || document.hidden || (!manual && (document.querySelector('dialog[open]') ||
          (narrow.matches && !byId('sidebar').hidden) || document.activeElement===byId('message')))) return;
        if(active) sessionStorage.setItem('kestir.phone.restore',active);
        location.reload();
      }catch{if(manual) note.textContent='Cannot reach your Mac. Try again.'}
      finally{loading=false}
    }
    refresh.onclick=()=>reloadPhone(true);
    window.kestir.startup.then(()=>{
      const previous=sessionStorage.getItem('kestir.phone.restore');
      sessionStorage.removeItem('kestir.phone.restore');
      if(previous && !active && !unsafe() && chats.some(c=>c.id===previous)) openChat(previous,true);
    });
    async function checkVersion(){
      if(document.hidden || checking) return;
      checking=true;
      try{
        const res=await fetch('/api/phone-version',{cache:'no-store',signal:AbortSignal.timeout(8000)});
        if(res.ok) pending=(await res.json()).version!=='__PHONE_VERSION__';
        if(pending) await reloadPhone();
      }catch{}finally{checking=false}
    }
    setInterval(checkVersion,60000);
    document.addEventListener('visibilitychange',checkVersion);
    window.addEventListener('online',checkVersion);
    let reading=false;
    async function readAgents(){
      if(reading || document.hidden || byId('sidebar').hidden) return;
      reading=true;
      try{
        const {agents}=await window.kestir.api('phone-agents');
        const next=new Map();
        for(const a of agents){
          if(!next.has(a.chat_id)) next.set(a.chat_id,[]);
          const list=next.get(a.chat_id);
          if(list.length<30) list.push(a);
        }
        if(JSON.stringify([...next])!==JSON.stringify([...sidebarAgents])){
          sidebarAgents.clear();
          for(const [id,rows] of next) sidebarAgents.set(id,rows);
          renderedList=null;
          renderList();
        }
      }catch{}finally{reading=false}
    }
    new MutationObserver(readAgents).observe(byId('sidebar'),{attributes:true,attributeFilter:['hidden']});
    setInterval(readAgents,5000);
    readAgents();
    settings.onclick=()=>{
      note.textContent='';
      dialog.showModal();
      if(remote) loadUsage(true);
    };
    for(const sheet of [dialog,byId('account-details')]){
      sheet.addEventListener('click',event=>{
        if(event.target!==sheet) return;
        const r=sheet.getBoundingClientRect();
        if(event.clientX<r.left || event.clientX>r.right || event.clientY<r.top || event.clientY>r.bottom) sheet.close();
      });
    }
  },{once:true});
})();
</script>"""


def app_html(*, remote=False):
    page = core.INDEX.read_text(encoding="utf-8")
    viewer = Path(__file__).with_name("viewer.js")
    if not viewer.is_file() or viewer.is_symlink():
        raise core.Problem(503, "App unavailable.")
    script = viewer.read_text(encoding="utf-8").replace("</script", r"<\/script")
    page = page.replace('<script src="/viewer.js"></script>', "<script>" + script + "</script>", 1)
    for script in ("starter.js", "accounts.js", "schedules.js", "permission.js", "insights.js", "machines.js", "overview.js"):
        page = page.replace(f'<script src="/{script}"></script>', '')
    if remote:
        # Keep the application scripts behind the pairing check. Script tags
        # cannot attach our token, so return them with the authenticated HTML.
        page = page.replace("</head>", '<meta name="kestir-remote" content="1"></head>', 1)
        picker = Path(__file__).with_name("phone_targets.js")
        if not picker.is_file() or picker.is_symlink():
            raise core.Problem(503, "App unavailable.")
        script = picker.read_text(encoding="utf-8").replace("</script", r"<\/script")
        anchor = '<script src="/queue.js"></script>'
        page = page.replace(anchor, anchor + "<script>" + script + "</script>", 1)
        # extras.js only hides desktop panels on HTTPS. Keep its desktop code off the wire.
        page = page.replace('<script src="/extras.js"></script>', '')
        for name in ("controls.js", "markdown.js", "queue.js"):
            source = core.STATIC["/" + name][0]
            if source.is_symlink() or not source.is_file():
                raise core.Problem(503, "App unavailable.")
            script = source.read_text(encoding="utf-8").replace("</script", r"<\/script")
            page = page.replace(f'<script src="/{name}"></script>', "<script>" + script + "</script>")
    page = page.replace("</head>", PHONE.replace("__PHONE_VERSION__", PHONE_VERSION) + "</head>", 1)
    if 'id="mobile-note"' not in page:
        page = page.replace('<form id="composer">', '<p id="mobile-note" role="status">View only on this phone. '
                            'Use New chat to write.</p><form id="composer">', 1)
    # Never serve recording code as a public script, even through Funnel.
    mic = Path(__file__).with_name("phone_mic.js")
    if mic.is_file() and not mic.is_symlink():
        script = mic.read_text(encoding="utf-8").replace("</script", r"<\/script")
        before, closing, after = page.rpartition("</body>")
        page = before + "<script>" + script + "</script>" + closing + after
    return page.encode()


def phone_usage(snapshot):
    """Only numeric windows and fixed access states, never account or plan details."""
    def copy_time(source, target, key):
        value = source.get(key)
        if type(value) is int and 0 < value <= 8640000000000000:
            target[key] = value

    result = {}
    for provider in ("codex", "claude"):
        data = snapshot.get(provider)
        if not isinstance(data, dict):
            continue
        account = {}
        access = data.get("access")
        if access in ("local", "unknown", "signed_out", "inactive", "free", "api", "disabled", "missing"):
            account["access"] = "inactive" if access == "free" else access
        for period in ("session", "weekly"):
            item = data.get(period)
            if not isinstance(item, dict):
                continue
            window = {}
            pct = item.get("usedPct")
            if type(pct) in (int, float) and 0 <= pct <= 100:
                window["usedPct"] = pct
            copy_time(item, window, "resetAtMs")
            if window:  # Claude Code can report the reset before it reports a percentage.
                copy_time(item, window, "observedAtMs")
                account[period] = window
        if account:
            copy_time(data, account, "observedAtMs")
            result[provider] = account
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def send_error(self, code, message=None, explain=None):
        self.send_data(code, {"error": "Invalid request."})

    def send_data(self, status, data, mime="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        if status == 200 and len(raw) >= 1024 and mime in ("text/html", "application/json"):
            self.send_header("Vary", "Accept-Encoding")
            if "gzip" in (part.strip().lower() for part in self.headers.get("Accept-Encoding", "").split(",")):
                raw = gzip.compress(raw, compresslevel=5)
                self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        # /app is written into the original login document, whose policy remains in force.
        document = status == 200 and mime == "text/html" and self.path in ("/", "/app")
        mic = "self" if document else ""
        worklet = " blob:" if document else ""
        self.send_header("Permissions-Policy", f"microphone=({mic}), geolocation=(), camera=()")
        self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'self' 'unsafe-inline'{worklet}; "
                         "style-src 'unsafe-inline'; font-src data:; img-src 'self' data: blob:; connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def read_bytes(self, limit, content_type):
        if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get_content_type() != content_type:
            raise core.Problem(415, "Unsupported request format.")
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not re.fullmatch("[0-9]{1,10}", lengths[0]):
            raise core.Problem(400, "Invalid request size.")
        size = int(lengths[0])
        if size > limit:
            raise core.Problem(413, "Request too large.")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise core.Problem(400, "Incomplete request.")
        return raw

    def body(self, limit):
        raw = self.read_bytes(limit, "application/json")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise core.Problem(400, "Invalid request.")
        return data

    def remote_usage(self, remote):
        # The desktop meter can take up to five seconds. Let concurrent requests
        # reuse the last safe reading while keeping chat polling and revocation free.
        with remote.lock:
            remote.check(self.headers)
            now = time.monotonic()
            if now < remote.usage_until:
                return remote.usage
            remote.usage_until = now + 10
        try:
            snapshot = self.server.usage_provider()
        except Exception:
            snapshot = {}
        try:
            chat = self.server.chat
            report = chat.account_usage(snapshot if isinstance(snapshot, dict) else {})
            result = phone_usage(chat.accounts.displayed_usage(report))
        except Exception:
            result = {}
        with remote.lock:
            remote.check(self.headers)
            remote.usage = result
            return result

    def route(self):
        server = self.server
        logins = self.headers.get_all("Tailscale-User-Login", [])
        origin = self.headers.get_all("Origin", [])
        post = self.command == "POST"
        # Public requests never trust an identity header. Private Serve still requires it.
        remote = server.access if server.remote else None
        if (self.headers.get_all("Host") != [server.origin[8:]]
                or (not remote and (len(logins) != 1 or not hmac.compare_digest(
                    hashlib.sha256(logins[0].encode()).digest(), server.owner)))
                or ((post or origin) and origin != [server.origin])
                or (post and self.headers.get_all("X-Kestir") != ["1"])
                or "?" in self.path or "#" in self.path):
            raise core.Problem(403, DENIED)
        if not post:
            if self.path == "/":
                return REMOTE_LOGIN if remote else LOGIN, "text/html"
            if remote and self.path == "/api/pair-status":
                return remote.poll(self.headers), "application/json"
            if self.path == "/manifest.webmanifest":
                return MANIFEST, "application/manifest+json"
            if self.path in STATIC and (not remote or self.path in ("/brand.png", "/brand@2x.png", "/favicon.ico")):
                source, mime = core.STATIC[self.path]
                if not source.is_file() or source.is_symlink():
                    raise core.Problem(404, "Not found.")
                return source.read_bytes(), mime
        elif self.path == "/api/pair":
            return server.access.pair(self.body(256)), "application/json"
        server.access.check(self.headers)
        if not post and self.path == "/app":
            return app_html(remote=bool(remote)), "text/html"
        if remote and not post and self.path == "/api/usage":
            return self.remote_usage(remote), "application/json"
        if post and self.path == "/api/dictate":
            # Only fixed-format mono PCM, no codecs, filenames or model selection from the phone.
            if not DICTATION.acquire(blocking=False):
                raise core.Problem(429, "Another recording is being transcribed. Try again shortly.")
            try:
                pcm = self.read_bytes(phone_parakeet.MAX_BYTES, "application/octet-stream")
                if len(pcm) < phone_parakeet.MIN_BYTES or len(pcm) % 2:
                    raise core.Problem(400, "Record at least a second of speech.")
                server.access.check(self.headers)
                result = transcribe(pcm)  # Don't block revocation or chat polling while Parakeet runs.
                server.access.check(self.headers)
                return result, "application/json"
            finally:
                DICTATION.release()
        body = self.body(core.MAX_MESSAGE_BODY if self.path == "/api/messages" else core.MAX_BODY) if post else None
        if remote and post and self.path == "/api/messages":
            refresh_target(server.chat, remote, self.headers, body)
        if remote and not post and (target := phone_targets.ROUTE.fullmatch(self.path)):
            phone_targets.refresh(server.chat, target[1])
        with server.access.lock:
            server.access.check(self.headers)  # Revocation during a slow upload must win.
            if post and self.path == "/api/disconnect" and not body:
                if remote:
                    remote.revoke()
                else:
                    server.access.digest = None
                return {"ok": True}, "application/json"
            return chat_route(server.chat, self.path, body, remote), "application/json"

    def do_GET(self):
        try:
            result, mime = self.route()
            status = 200
        except core.Problem as exc:
            status, result, mime = exc.status, {"error": str(exc)}, "application/json"
        except (ValueError, RecursionError):
            status, result, mime = 400, {"error": "Invalid request."}, "application/json"
        except Exception:
            status, result, mime = 500, {"error": "Unable to process this request."}, "application/json"
        try:
            self.send_data(status, result, mime)
        except OSError:
            pass

    do_POST = do_GET


class PhoneServer(ThreadingHTTPServer):
    # Bound simultaneous requests, including pre-authentication uploads.
    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(24)
        super().__init__(*args)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # No request or connection details in application logs.


class Controller:
    def __init__(self, server, owner, origin, *, remote_access=None):
        self.http = http = PhoneServer(("127.0.0.1", 0 if remote_access else PORT), Handler)
        http.chat = server.chat
        http.remote = remote_access is not None
        if http.remote:
            http.usage_provider = lambda: server.usage_provider()
        http.access = remote_access or Access()
        http.owner = owner
        http.origin = origin
        self.thread = threading.Thread(target=http.serve_forever, args=(.2,), daemon=True)
        try:
            self.thread.start()
        except BaseException:
            http.server_close()
            raise

    def status(self):
        return self.http.access.status(self.http.origin)

    def close(self):
        access = self.http.access
        with access.lock:
            access.enabled = False
            access.digest = access.code = None
        self.http.shutdown()
        self.thread.join()
        self.http.server_close()


def enable(server):
    return Controller(server, *identity())


def enable_remote(server, *, resume=False):
    from remote_sessions import RemoteAccess
    if not server.capability:
        raise RuntimeError("Enable Remote Sessions in the Mac app.")
    owner, private_origin = identity()
    origin = private_origin.rsplit(":", 1)[0] + ":10000"
    access = RemoteAccess(server.chat.root / "remote-phone.json", owner.hex() + "@" + origin, resume=resume)
    return Controller(server, None, origin, remote_access=access)
