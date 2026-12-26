"""Only a remembered phone's digest survives restart. Chat grants are ephemeral."""
import json
import os
import secrets
import tempfile

import core
from mobile import Access, SESSION_SECONDS, writable

APPROVAL_SECONDS = 120


class RemoteAccess(Access):
    def __init__(self, path=None, identity=None, *, resume=False):
        self.path, self.identity = path, identity
        self.remember = False
        super().__init__()
        if resume:
            if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid():
                raise ValueError("Unsafe phone storage.")
            data = json.loads(path.read_text())
            digest = bytes.fromhex(data["digest"])
            if data["identity"] != identity or len(digest) != 32:
                raise ValueError("Phone identity changed.")
            self.digest, self.code, self.remember = digest, None, True
            self.expires_at = None

    def forget(self):
        if self.remember and self.path:
            self.path.unlink(missing_ok=True)
        self.remember = False

    def renew(self):
        with self.lock:
            self.forget()
            super().renew()
            # First publication can require several minutes of DNS propagation.
            self.set_deadline(15 * 60)
            self.verification = None
            self.grants = {}
            self.usage = {}
            self.usage_until = 0
            self.target_key = secrets.token_bytes(32)

    def suspend(self):
        with self.lock:
            self.enabled = False
            self.digest = self.code = self.verification = None
            self.grants.clear()

    def revoke(self):
        with self.lock:
            self.forget()
            self.suspend()

    def expire(self):
        if self.expires_at is not None:
            super().expire()
        if self.enabled and self.code is None and self.digest is None:
            self.revoke()

    def pair(self, body):
        with self.lock:
            body = dict(body)
            remember = body.pop("remember", False)
            if type(remember) is not bool or (remember and self.path is None):
                raise core.Problem(400, "Invalid pairing option.")
            result = super().pair(body)
            self.remember = remember
            # A valid code is an application for access, not an authenticated phone.
            self.verification = f"{secrets.randbelow(1_000_000):06d}"
            self.set_deadline(APPROVAL_SECONDS)
            return dict(result, verify=self.verification, expires_at=self.expires_at)

    def poll(self, headers):
        with self.lock:
            super().check(headers)
            return {"paired": self.verification is None, "expires_at": self.expires_at}

    def check(self, headers):
        with self.lock:
            super().check(headers)
            if self.verification is not None:
                raise core.Problem(403, "Confirm the matching number on your Mac.")

    def approve(self, verification):
        with self.lock:
            self.expire()
            if not self.enabled or not self.verification or verification != self.verification:
                raise core.Problem(409, "This pairing request has expired.")
            if self.remember:
                with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as out:
                    tmp = self.path.parent / out.name
                    try:
                        json.dump(dict(identity=self.identity, digest=self.digest.hex()), out)
                        out.flush()
                        os.fsync(out.fileno())
                        os.replace(tmp, self.path)
                    finally:
                        tmp.unlink(missing_ok=True)
                self.expires_at = None
            else:
                self.set_deadline(SESSION_SECONDS)
            self.verification = None

    @staticmethod
    def scope(chat, record):
        field = core.REMOTE_FOLDERS.get(record["machine"], "workspace_id")
        return (record["machine"], record[field], record["permission"],
                record["provider"], chat.scope_versions.get(record["id"], 0))

    def grant_for(self, chat, record, *, retained=()):
        # The caller holds the access lock and chat.lock, in that order.
        if (not self.digest or self.verification or not record["remote_enabled"]
                or record["machine"] not in ("mac", *core.REMOTE_FOLDERS) or record["permission"] not in core.PERMISSIONS
                or writable(record)):
            return None
        # The approved phone gets the current chat scope. Never silently upgrade a stale send.
        cid, scope = record["id"], self.scope(chat, record)
        if cid not in self.grants or self.grants[cid][0] != scope:
            # Only an explicit switch on this phone may retain control of earlier live turns.
            self.grants[cid] = (scope, secrets.token_hex(16), frozenset(retained))
        return self.grants[cid][1]

    def retained_turn(self, cid, rid):
        return cid in self.grants and rid in self.grants[cid][2]

    def status(self, origin):
        with self.lock:
            result = super().status(origin)
            if self.verification:
                result.update(verify=self.verification, paired=False)
            return dict(result, mode="remote", remember=self.remember)
