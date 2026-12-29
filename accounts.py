"""Desktop profiles and per-account quota windows. No credentials in SQLite."""
import os
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

import ollama_local
import providers
import provider_setup

NATIVE = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR"}
PERIODS = ("session", "weekly", "other")
UNKNOWN_RETRY_MS = 60_000


class AccountError(Exception):
    """Fixed messages safe for the desktop."""


def now():
    return int(time.time() * 1000)


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ollama_models (
            target TEXT PRIMARY KEY, identity TEXT NOT NULL, catalog TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS provider_accounts (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1, ready INTEGER NOT NULL DEFAULT 1,
            protocol TEXT, url TEXT, model TEXT, model_id TEXT, keyed INTEGER NOT NULL DEFAULT 0,
            changed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS account_selection (
            scope TEXT PRIMARY KEY, account TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_readings (
            account TEXT PRIMARY KEY, identity_hash TEXT, plan TEXT, checked INTEGER
        );
        CREATE TABLE IF NOT EXISTS account_windows (
            account TEXT NOT NULL REFERENCES provider_accounts(id) ON DELETE CASCADE,
            period TEXT NOT NULL, observed INTEGER NOT NULL, used REAL, reset INTEGER,
            PRIMARY KEY(account,period)
        );
        INSERT OR IGNORE INTO provider_accounts(id,provider,name) VALUES
            ('codex','codex','Default Codex'),('claude','claude','Default Claude');
    """)


def _field(body, key, size):
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > size or not value.isprintable():
        raise AccountError("Check the account name and model settings.")
    return value.strip()


def _api_fields(body):
    import model_api
    if set(body) != {"action", "provider", "name", "protocol", "url", "model", "key"}:
        raise AccountError("Enter the model, API address and key.")
    try:
        url = model_api.validate_endpoint(_field(body, "url", 1024))
    except ValueError:
        raise AccountError("Use an HTTPS API base URL or a loopback server without a query or credentials.") from None
    model = _field(body, "model", 256)
    protocol, key = body["protocol"], body["key"]
    if protocol not in ("chat", "messages", "responses"):
        raise AccountError("Choose an API format.")
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{0,2048}", key):
        raise AccountError("Check the API key for spaces or invalid characters.")
    if not key and urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise AccountError("An API key is required for a remote endpoint.")
    return protocol, url, model, key


class Accounts:
    def __init__(self, chat, usage):
        self.chat = chat
        self.db = chat.db
        self.lock = chat.lock
        self.usage = usage
        self.manage = threading.Lock()
        self.status = {aid:dict(identity=identity,plan=plan,checked=checked,state="unknown")
                       for aid,identity,plan,checked in self.db.execute("SELECT * FROM account_readings")}
        self.live_models = None
        self.ollama = ollama_local.Ollama(chat)

    def sync(self, catalog=False, *, only=None):
        with self.manage:
            rows = self.rows()
            if only is not None:
                rows = [r for r in rows if r["id"] == only and r["enabled"] and r["provider"] in NATIVE]
                if not rows:
                    raise AccountError("Choose an enabled profile in Accounts.")
            for row in rows:
                aid, provider = row["id"], row["provider"]
                if not row["enabled"] or provider not in NATIVE:
                    continue
                try:
                    if only is not None:
                        # During sign-in, read only the requested identity. No quota or model requests.
                        data = provider_setup.account_probe(provider, self.environment(row), identity_only=True)
                    else:
                        data = provider_setup.account_probe(provider, self.environment(row), catalog and row["default"])
                except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError, AccountError):
                    data = {"state":"unknown"}
                stamp = now()
                state = data["state"]
                with self.lock, self.db:
                    current = self.db.execute("SELECT changed FROM provider_accounts WHERE id=?", (aid,)).fetchone()
                    if not current or current[0] != row["changed"]:
                        continue
                    previous = self.status.get(aid, {})
                    identity = data.get("identity")
                    if state == "unknown":
                        self.status[aid] = dict(previous, state="unknown")
                        continue
                    changed = previous.get("identity") and identity != previous["identity"]
                    generation = stamp if changed or state in ("api","signed_out","inactive") else row["changed"]
                    ready = state in ("local","live")
                    self.db.execute("UPDATE provider_accounts SET ready=?,changed=? WHERE id=?",
                                    (int(ready), generation, aid))
                    self.status[aid] = dict(state=state, identity=identity, checked=stamp,
                                            plan=data.get("plan"))
                    if state=="local" and provider=="codex" and not changed:
                        self.status[aid].update(plan=previous.get("plan"), checked=previous.get("checked"))
                    self.db.execute("INSERT OR REPLACE INTO account_readings VALUES (?,?,?,?)",
                                    (aid,identity,self.status[aid]["plan"],self.status[aid]["checked"]))
                    if aid=="codex":
                        if changed or not ready:
                            self.live_models = None
                        if data.get("models") is not None:
                            self.live_models = data["models"]
                    self.report(aid, data.get("windows"), generation=generation)
            return self.snapshot()

    def selected_native(self):
        with self.lock:
            selected = {name: self.selection(name, None) for name in NATIVE}
            return {r["provider"]: r for r in self.rows() if selected.get(r["provider"]) == r["id"]}

    def setup_status(self):
        # The guide must check the same profile that the next local message will use.
        with self.manage:
            rows = self.selected_native()
            profiles = {k:self.environment(r) for k,r in rows.items() if r["enabled"]}
            result = provider_setup.status(profiles)
            with self.lock, self.db:
                for key, row in rows.items():
                    self._note_login(row["id"], result.get(key, {}).get("state"))
            return result

    def start_login(self, provider):
        with self.manage:
            row = self.selected_native().get(provider)
            if not row or not row["enabled"]:
                raise AccountError("Choose an enabled profile in Accounts.")
            provider_setup.perform(provider, "login", account_env=self.environment(row))
            self.login_started(row["id"])

    def displayed_usage(self, sample):
        selected = self.selected_native()
        result = {key: {'access':'disabled'} for key in NATIVE if key not in selected}
        for aid, row in selected.items():
            # The desktop meter has no identity for added profiles.
            if row["default"] and aid in sample:
                result[aid] = sample[aid]
            info = self.status.get(row["id"], {})
            if not row["enabled"] or not row["ready"] or info.get("state") in ("missing","inactive","api","signed_out"):
                # Keep the reason visible, without carrying over the previous login's usage.
                access = info.get("state", "unknown") if row["enabled"] else "disabled"
                if access == "inactive" and info.get("plan") == "free":
                    access = "free"
                if access in ("local","live"):
                    access = "unknown"
                result[aid] = {"access": access}
                continue
            if not info and row["default"]:
                continue
            if not info:
                info = {"state":"unknown"}
            data = dict(result.get(aid) or {})
            if (data.get("observedAtMs") or 0) < row["changed"]:
                data = {}
            for key, value in row.items():
                if isinstance(value,dict) and "usedPct" in value:
                    if value["observedAtMs"] >= ((data.get(key) or {}).get("observedAtMs") or data.get("observedAtMs") or 0):
                        data[key] = value
            data["observedAtMs"] = max([data.get("observedAtMs") or 0]+[
                v.get("observedAtMs",0) for v in data.values() if isinstance(v,dict)])
            data["plan"] = info.get("plan") if info["state"]=="live" else None
            data["access"] = info["state"]
            result[aid] = data
        return result

    def catalogs(self):
        chosen = self.selected_native()
        codex, claude = providers.codex_models(), providers.claude_models()
        with self.lock:
            if self.live_models is not None and chosen.get("codex", {}).get("default"):
                cache = {m["id"]:m for m in codex}
                codex = [dict(cache.get(m["id"],{}), **m) for m in self.live_models]
            result = []
            for name, models in (("codex",codex),("claude",claude)):
                row = chosen.get(name)
                if (not row or not row["enabled"] or not row["ready"]
                        or self.status.get(row["id"],{}).get("state") in ("inactive","api","signed_out","missing")):
                    models = []
                result.append(models)
            return result

    def environment(self, row):
        if row["default"]:
            return {}
        if not re.fullmatch("[0-9a-f]{32}", row["id"]):
            raise AccountError("Invalid profile.")
        path = self.chat.root / "Profiles" / row["id"]
        if providers.WINDOWS:
            providers.win_provider.secure_workspace(path)
        else:
            for folder in (path.parent, path):
                folder.mkdir(mode=0o700, exist_ok=True)
                if folder.is_symlink() or folder.stat().st_uid != os.getuid():
                    raise AccountError("Invalid profile directory.")
                folder.chmod(0o700)
        return {NATIVE[row["provider"]]: str(path)}

    def rows(self, *, claude_model=None):
        stamp = now()
        with self.lock:
            rows = {}
            for raw in self.db.execute("SELECT * FROM provider_accounts WHERE provider!='disconnected' ORDER BY rowid"):
                row = dict(raw)
                row.update(enabled=bool(row["enabled"]), ready=bool(row["ready"]),
                           default=row["id"] in NATIVE, selected=False)
                rows[row["id"]] = row
            for aid, period, observed, used, reset in self.db.execute(
                    "SELECT account,period,observed,used,reset FROM account_windows"):
                # Only the two known Claude windows are shared. Legacy "other"
                # observations have no model identity and cannot veto a new request.
                if aid in rows and rows[aid]["provider"] == "claude":
                    if period == "other":
                        continue
                    if claude_model is not None and period == "model:" + claude_model:
                        period = "other"
                if (period not in PERIODS and not period.startswith(("model:", "limit:"))) or aid not in rows or not rows[aid]["changed"] <= observed <= stamp:
                    continue
                if stamp >= (reset or observed + UNKNOWN_RETRY_MS):
                    continue
                rows[aid][period] = dict(usedPct=used, resetAtMs=reset, observedAtMs=observed)
        return list(rows.values())

    def models(self):
        with self.lock:
            models = self.db.execute("""SELECT model_id,model,url,protocol FROM provider_accounts
                WHERE provider='custom' AND enabled=1 GROUP BY model_id ORDER BY min(rowid)""").fetchall()
        return [dict(id=mid, name=f"{model} ({urlsplit(url).netloc}{urlsplit(url).path}, {protocol})", efforts=[])
                for mid, model, url, protocol in models] + self.ollama.models()

    def _refresh(self):
        # The existing desktop meter belongs only to the default profiles.
        try:
            sample = self.usage()
        except Exception:
            sample = {}
        snapshot = self.chat.account_usage(sample if isinstance(sample, dict) else {})
        for aid in NATIVE:
            data = snapshot.get(aid)
            if isinstance(data, dict):
                self.report(aid, data, meter=True)

    def report(self, aid, windows, *, meter=False, generation=None, claude_model=None):
        stamp = now()
        if not isinstance(windows, dict):
            return
        with self.lock, self.db:
            row = self.db.execute("SELECT changed FROM provider_accounts WHERE id=?", (aid,)).fetchone()
            if not row or (generation is not None and generation != row[0]):
                return
            for period, window in windows.items():
                if period not in PERIODS and not (isinstance(period,str) and re.fullmatch(r"limit:[A-Za-z0-9._-]{1,120}",period)):
                    continue
                if not isinstance(window, dict):
                    continue
                observed = window.get("observedAtMs", windows.get("observedAtMs")) if meter else stamp
                if type(observed) is not int or not row[0] <= observed <= stamp:
                    continue
                used, reset = window.get("usedPct"), window.get("resetAtMs")
                if type(used) not in (int, float) or not 0 <= used <= 100:
                    used = None
                if reset is not None and (type(reset) is not int or not stamp < reset <= stamp + 366 * 86400000):
                    continue
                if reset is None and (meter or used is None):
                    continue
                if period == "other" and claude_model is not None:
                    period = "model:" + claude_model
                self.db.execute("""INSERT INTO account_windows VALUES (?,?,?,?,?)
                    ON CONFLICT(account,period) DO UPDATE SET observed=excluded.observed,
                    used=CASE WHEN excluded.reset=reset AND excluded.used IS NULL THEN used ELSE excluded.used END,
                    reset=CASE WHEN excluded.reset IS NULL AND reset>? THEN reset ELSE excluded.reset END
                    WHERE excluded.observed>=observed""", (aid, period, observed, used, reset, stamp))

    def snapshot(self):
        self._refresh()
        rows = self.rows()
        with self.lock:
            selected = dict(self.db.execute("SELECT scope, account FROM account_selection"))
        for row in rows:
            info = self.status.get(row["id"], {})
            row["access"] = {k:v for k,v in info.items() if k != "identity"}
            if info.get("state") in ("api","inactive","signed_out","missing"):
                row["ready"] = False
            row.pop("keyed")
            row.pop("changed")
            scope = row["model_id"] or row["provider"]
            fallback = row["provider"] if row["provider"] in NATIVE else row["id"]
            row["selected"] = row["id"] == selected.setdefault(scope, fallback)
        return dict(accounts=rows, custom=self.models())

    def change(self, body):
        with self.manage:
            try:
                self._change(body)
            except provider_setup.SetupError as exc:
                raise AccountError(str(exc)) from None
            except (OSError, sqlite3.Error, ValueError):
                raise AccountError("Could not update the profile. Check the system credential store and permissions.") from None

    def _change(self, body):
        import account_keys
        action = body.get("action")
        rows = self.rows()
        if action == "add":
            if len(rows) >= 128:
                raise AccountError("Remove an unused profile first.")
            provider, name = body.get("provider"), _field(body, "name", 64)
            if any(row["provider"] == provider and row["name"].casefold() == name.casefold() for row in rows):
                raise AccountError("Choose a different account name.")
            aid = uuid.uuid4().hex
            if provider == "custom":
                protocol, url, model, key = _api_fields(body)
                group = next((r["model_id"] for r in rows if (r["protocol"], r["url"], r["model"])
                              == (protocol, url, model)), "api-" + uuid.uuid4().hex)
                row = dict(id=aid, protocol=protocol, url=url, model=model)
                if key:
                    account_keys.credential(row, "save", key)
                try:
                    with self.lock, self.db:
                        self.db.execute("""INSERT INTO provider_accounts
                            (id,provider,name,protocol,url,model,model_id,keyed) VALUES (?,?,?,?,?,?,?,?)""",
                            (aid, provider, name, protocol, url, model, group, int(bool(key))))
                except sqlite3.Error:
                    if key:
                        account_keys.credential(row, "delete")
                    raise
                return
            if provider not in ("codex", "claude") or set(body) != {"provider", "name", "action"}:
                raise AccountError("Choose an installed assistant.")
            env = self.environment(dict(id=aid, provider=provider, default=False))
            provider_setup.perform(provider, "login", account_env=env)
            with self.lock, self.db:
                self.db.execute("INSERT INTO provider_accounts(id,provider,name,ready) VALUES (?,?,?,0)",
                                (aid, provider, name))
            return
        row = next((r for r in rows if r["id"] == body.get("id")), None)
        if not row or set(body) != ({"action", "id", "enabled"} if action == "enable" else {"action", "id"}):
            raise AccountError("Choose an existing account.")
        aid, provider = row["id"], row["provider"]
        if action == "enable" and type(body["enabled"]) is bool:
            with self.lock, self.db:
                self.db.execute("UPDATE provider_accounts SET enabled=? WHERE id=?", (int(body["enabled"]), aid))
        elif action == "select" and row["enabled"] and row["ready"]:
            with self.lock, self.db:
                self.db.execute("INSERT OR REPLACE INTO account_selection(scope,account) VALUES (?,?)",
                                (row["model_id"] or provider, aid))
        elif action == "remove" and not row["default"]:
            # Disconnect only a profile added here. Never touch the CLI's login files.
            if row["keyed"]:
                account_keys.credential(row, "delete")
            with self.lock, self.db:
                self.db.execute("""UPDATE provider_accounts SET enabled=0,ready=0,name='',provider='disconnected',
                    url=NULL,model=NULL,model_id=NULL,protocol=NULL,keyed=0 WHERE id=?""", (aid,))
        elif provider in NATIVE and action in ("login", "check"):
            env = self.environment(row)
            if action == "login":
                provider_setup.perform(provider, "login", account_env=env)
                self.login_started(aid)
            else:
                if not row["default"]:
                    self.note_status({provider: {"state": provider_setup._state(provider)}})
                state = provider_setup._state(provider, account_env=env)
                if state not in ("ready", "missing", "signed_out"):
                    raise AccountError(provider_setup.CHECK_UNAVAILABLE)
                with self.lock, self.db:
                    self._note_login(aid, state)
        else:
            raise AccountError("Invalid account action.")

    def _note_login(self, aid, state):
        # A confirmed loss of access invalidates previous native bindings, even
        # if the same default profile is already signed back in at the next send.
        previous = self.status.get(aid, {})
        if state == "ready":
            self.db.execute("UPDATE provider_accounts SET ready=1 WHERE id=?", (aid,))
            if previous.get("state") not in ("live", "local"):
                self.status[aid] = dict(previous, state="local", plan=None, checked=now())
        elif state in ("missing", "signed_out", "api", "inactive"):
            self.db.execute("UPDATE provider_accounts SET ready=0,changed=? WHERE id=? AND ready=1", (now(), aid))
            self.status[aid] = dict(previous, state=state, plan=None, checked=now())

    def note_status(self, status):
        # A missing default CLI login must not shadow a verified additional profile.
        with self.lock, self.db:
            for provider in NATIVE:
                self._note_login(provider, status.get(provider, {}).get("state"))

    def login_started(self, aid):
        with self.lock, self.db:
            self.db.execute("UPDATE provider_accounts SET changed=?,ready=0 WHERE id=?", (now(), aid))
            self.status[aid] = dict(self.status.get(aid, {}), state="unknown")

    def selection(self, provider, model):
        """Read the user's choice without consulting account limits."""
        if provider == "custom" and (model or "").startswith("ollama-"):
            return None
        scope = provider if provider in NATIVE else model
        with self.lock:
            choice = self.db.execute("SELECT account FROM account_selection WHERE scope=?", (scope,)).fetchone()
            if choice:
                return choice[0]
            if provider in NATIVE:
                return provider
            # The first key for a new endpoint is its initial choice.
            row = self.db.execute("""SELECT id FROM provider_accounts
                WHERE model_id=? AND provider='custom' ORDER BY rowid LIMIT 1""", (model,)).fetchone()
            return row[0] if row else None

    def invoke(self, job, prompt, history, options):
        provider = job.provider
        # A private API turn must remain stateless even for callers outside the queue.
        if provider == "custom" and (job.options.get("without_memory") or job.record.get("without_memory")
                                     or options.get("private_turn") or options.get("without_memory")):
            history = ()
        if provider == "custom" and (options.get("model") or "").startswith("ollama-"):
            try:
                return self.ollama.run(options["model"], prompt, history, job.image, job.cancel, options)
            except ollama_local.OllamaError as exc:
                raise AccountError(str(exc)) from None
        if job.cancel.is_set():
            raise InterruptedError()
        model = options.get("model")
        # A queued message keeps the profile it had at submission, including the default.
        aid = job.options.get("account_id") or (provider if provider in NATIVE else self.selection(provider, model))
        row = next((r for r in self.rows() if r["id"] == aid and r["provider"] == provider), None)
        if not row or not row["enabled"] or (provider == "custom" and row["model_id"] != model):
            raise AccountError("Choose an enabled account for this model in Accounts.")
        if not row["default"]:
            job.record["account_id"] = aid

        def report(windows):
            self.report(aid, windows, generation=row["changed"],
                        claude_model=(model or "") if provider == "claude" else None)

        if provider == "custom":
            return self._api(row, job, prompt, history, options, report)
        env = self.environment(row)
        if self.chat.provider is providers.native_provider:
            try:
                signed_in = provider_setup.subscription_login(provider, env)
            except provider_setup.SetupError as exc:
                raise AccountError(str(exc)) from None
            if signed_in is False:
                with self.lock, self.db:
                    self._note_login(aid, "signed_out")
                raise AccountError("This profile is signed out. Sign in to the selected profile in Accounts.")
            if signed_in is not True:
                raise AccountError(provider_setup.CHECK_UNAVAILABLE)
            if job.cancel.is_set():
                raise InterruptedError()
            if "account_generation" in job.record:
                with self.lock:
                    current = self.db.execute("SELECT changed FROM provider_accounts WHERE id=? AND enabled=1",
                                              (aid,)).fetchone()
                if not current or current[0] != job.record["account_generation"]:
                    raise AccountError("The account changed during verification. Check Accounts and send again.")
        attempt = dict(options, account_env=env, account_limits=report)
        if not row["default"]:
            attempt.pop("on_limits", None)
        return self.chat.provider(provider, prompt, history, job.image, job.cancel, options=attempt)

    @staticmethod
    def _api(row, job, prompt, history, options, report):
        import account_keys
        import model_api
        try:
            key = account_keys.credential(row, "read") if row["keyed"] else ""
        except (OSError, ValueError):
            raise AccountError("API key unavailable. Check your system credential store.") from None
        return model_api.run(dict(row, key=key), prompt, history, job.image, job.cancel, options, report)
