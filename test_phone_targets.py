"""Phone launch of NEW paired sessions on configured targets (mac, pc, server).

Reuses the RemoteSessions loopback harness by binding only its setup helpers, so
the original tests are neither collected nor run a second time. No network and no
live machine checks: machines.configured and remote status are mocked.
"""
import unittest
from pathlib import PureWindowsPath
from unittest.mock import patch

import core
import machines
import test_remote_sessions as base

CONFIGURED = {"mac": ("macOS", "local"), "pc": ("Windows", "pc"), "server": ("Linux", "server")}
MODELS = [dict(id="qa-model", efforts=["medium"])]
# target: (status folder, shared chat folder, right shared there, hidden-only folder)
REMOTE = {
    "pc": (r"C:\Projects\Release", r"C:\Projects\Docs", "bypass", r"C:\Projects\Private"),
    "server": ("/home/qa/project", "/home/qa/docs", "workspace-write", "/home/qa/private"),
}
SHAPE = (400, 403, 409)  # wrong body shape; forged or hidden scope stays (403, 409)


def leaf(path):
    return PureWindowsPath(path).name


def strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


def rights(result, provider="codex"):
    return {env["name"]: set(env["permissions"][provider]) for env in result["environments"]}


def ids(result):
    return {env["name"]: env["id"] for env in result["environments"]}


def new_chat(target_id, request_id, provider="codex", permission="read-only", model="qa-model"):
    return dict(request_id=request_id, text="Wait", provider=provider, permission=permission,
                phone_target=target_id, model=model, effort="medium")


class PhoneTargets(unittest.TestCase):
    desktop = base.RemoteSessions.desktop
    send = base.RemoteSessions.send
    request_pair = base.RemoteSessions.request_pair
    approve = base.RemoteSessions.approve

    def setUp(self):
        self.enterContext(patch.object(machines, "configured", return_value=CONFIGURED))
        base.RemoteSessions.setUp(self)
        self.chat.models = MODELS
        self.status = {t: self.enterContext(patch.object(self.chat, t + "_status")) for t in REMOTE}
        for target in REMOTE:
            self.set_status(target)

    fake = base.RemoteSessions.fake

    def set_status(self, target, online=True):
        def info(*_, **__):
            return dict(online=online, providers=["codex"], folders=[REMOTE[target][0]],
                        models=[dict(id="qa-model", efforts=["medium"])])
        setattr(self.chat, target + "_info", info())
        self.status[target].side_effect = info

    def idle(self):
        with self.chat.lock:
            self.assertTrue(self.chat.lock.wait_for(lambda: not self.chat.busy(), timeout=4))

    def no_leak(self, value, secrets=()):
        private = (self.root.name, *secrets)
        self.assertEqual([s for s in strings(value) for p in private if p in s], [])

    def targets(self, target, secrets=()):
        result = self.send("/api/phone-targets/" + target)
        self.assertLessEqual({"online", "providers", "models", "claude", "environments"}, set(result))
        self.assertTrue(all(isinstance(p, str) for p in result["providers"]))
        envs = result["environments"]
        self.assertEqual(envs[0]["name"], "Workspace")
        self.assertEqual(len({e["name"] for e in envs}), len(envs))
        self.assertEqual(len({e["id"] for e in envs}), len(envs))
        for env in envs:
            self.assertEqual(set(env), {"id", "name", "permissions"})
            self.assertIsInstance(env["id"], str)
            self.assertNotIn(env["name"], env["id"])
            self.assertEqual(set(env["permissions"]), set(result["providers"]))
            for granted in env["permissions"].values():
                self.assertIn("read-only", granted)
        self.no_leak(result, secrets)
        return result

    def denied(self, body, codes=SHAPE):
        """Rejected launch: status, no receipt, no new chat, no provider call (no fallback)."""
        before = len(self.calls), len(self.chat.list_chats()["chats"])
        status, _ = base.call(self.port, "/api/messages", body, self.key)
        self.assertIn(status, codes, body)
        self.assertEqual(self.send("/api/receipt/" + body["request_id"]), {"accepted": False})
        self.assertEqual((len(self.calls), len(self.chat.list_chats()["chats"])), before)

    def launch(self, body, secrets):
        """Accepted new chat: duplicate receipt, grant, stop, follow-up; returns fake options."""
        self.ready.clear()
        calls, chats = len(self.calls), len(self.chat.list_chats()["chats"])
        ack = self.send("/api/messages", body)
        self.assertTrue(self.ready.wait(3))
        again = self.send("/api/messages", body)
        self.assertEqual((again["chat_id"], again["request_id"]), (ack["chat_id"], ack["request_id"]))
        self.assertEqual(self.send("/api/receipt/" + body["request_id"])["request_id"], ack["request_id"])
        detail = self.send("/api/chats/" + ack["chat_id"])
        self.assertEqual((detail["permission"], detail["phone_locked"]), (body["permission"], False))
        self.no_leak(detail, secrets)
        self.assertEqual(self.send("/api/stop", {"request_id": ack["request_id"]})["status"], "stopped")
        self.idle()
        self.assertEqual((len(self.calls), len(self.chat.list_chats()["chats"])), (calls + 1, chats + 1))
        text, _, options = self.calls[calls]
        self.assertEqual(text, body["text"])
        self.assertEqual(body["model"], options["model"])
        follow = dict(request_id=body["request_id"] + "-next", chat_id=ack["chat_id"], text="Again",
                      provider=body["provider"], permission=body["permission"],
                      phone_grant=detail["phone_grant"])
        self.assertEqual(self.send("/api/messages", follow)["chat_id"], ack["chat_id"])
        self.idle()
        self.assertEqual(len(self.calls), calls + 2)
        for key in ("machine", "workspace", "workspace_id", "permission"):
            self.assertEqual(self.calls[-1][2].get(key), options.get(key), key)
        return options

    def test_targets_need_approval(self):
        early = new_chat("forged", "early")

        def codes():
            got = {base.call(self.port, "/api/phone-targets/" + t, key=self.key)[0] for t in CONFIGURED}
            return got | {base.call(self.port, "/api/messages", early, self.key)[0]}

        self.assertEqual(codes(), {401})
        verify = self.request_pair()
        self.assertEqual(codes(), {403})
        self.desktop({"action": "approve", "verify": verify})
        for target in CONFIGURED:
            self.assertTrue(self.targets(target)["online"])
        self.send("/api/phone-targets/laptop", status=404)
        self.desktop({"action": "renew"})
        self.assertEqual(codes(), {401})
        self.assertEqual(self.calls, [])

    def test_local_folders_rights_and_exact_bypass(self):
        self.approve()
        wids = {}
        for name in ("Alpha", "Beta", "Gamma", "Delta"):
            (self.root / name).mkdir()
            wids[name] = self.chat.register_workspace(self.root / name)["id"]

        def chat(request_id, name, permission, shared=True):
            hidden = {} if shared else {"remote_enabled": False}
            return self.chat.submit(dict(request_id=request_id, text="Intro", provider="codex",
                permission=permission, workspace_id=wids[name], **hidden))["chat_id"]

        bypass, alpha = chat("a1", "Alpha", "bypass"), chat("a2", "Alpha", "read-only")
        beta = chat("b1", "Beta", "workspace-write")
        chat("b2", "Beta", "bypass", shared=False)
        chat("g1", "Gamma", "bypass", shared=False)  # Gamma is hidden-only
        self.idle()
        secrets = (*wids.values(), "Gamma")
        result = self.targets("mac", secrets)
        self.assertTrue(result["online"])
        self.assertEqual(rights(result), {"Workspace": {"read-only"}, "Alpha": {"read-only", "bypass"},
                                          "Beta": {"read-only", "workspace-write"}, "Delta": {"read-only"}})
        for env in result["environments"]:
            for provider, granted in env["permissions"].items():
                if provider != "codex":
                    self.assertEqual(granted, ["read-only"], provider)
        env = ids(result)
        model = result["models"][0]["id"]
        plain = new_chat(env["Alpha"], "plain", model=model)
        for i, extra in enumerate((dict(workspace_id=wids["Alpha"]), dict(machine="mac"),
                                   dict(workspace=str(self.root / "Alpha")), dict(extra=1))):
            self.denied(dict(plain, request_id=f"key{i}", **extra), SHAPE)
        for i, forged in enumerate(("forged", env["Alpha"] + "x", wids["Alpha"],
                                    str(self.root / "Alpha"), "Alpha")):
            self.denied(dict(plain, request_id=f"target{i}", phone_target=forged))
        grant = self.send("/api/chats/" + alpha)["phone_grant"]
        self.denied(dict(plain, request_id="existing", chat_id=alpha, phone_grant=grant), SHAPE)
        for i, (name, provider) in enumerate((("Alpha", "claude"), ("Beta", "codex"),
                                              ("Delta", "codex"), ("Workspace", "codex"))):
            self.denied(new_chat(env[name], f"elevate{i}", provider, "bypass", model))
        # Hiding revokes: stale bypass on Alpha; Beta becomes hidden-only and disappears.
        self.chat.edit(bypass, {"remote_enabled": False})
        self.denied(new_chat(env["Alpha"], "stale", permission="bypass", model=model))
        self.assertEqual(rights(self.targets("mac", secrets))["Alpha"], {"read-only"})
        self.chat.edit(beta, {"remote_enabled": False})
        self.assertNotIn("Beta", rights(self.targets("mac", secrets)))
        self.denied(new_chat(env["Beta"], "hidden", model=model))
        self.chat.edit(bypass, {"remote_enabled": True})
        fresh = ids(self.targets("mac", secrets))["Alpha"]
        options = self.launch(new_chat(fresh, "phone-new", permission="bypass", model=model), secrets)
        self.assertEqual((options["workspace_id"], options["permission"]), (wids["Alpha"], "bypass"))
        self.assertEqual(options["machine"], "mac")

    def test_repair_rejects_stale_environments_and_revocation_wins_during_refresh(self):
        self.approve()
        old_id = ids(self.targets("pc"))["Workspace"]
        self.desktop({"action": "renew"})
        self.approve()
        current = ids(self.targets("pc"))["Workspace"]
        self.assertNotEqual(old_id, current)
        self.denied(new_chat(old_id, "stale"), (409,))
        self.status["pc"].side_effect = lambda: self.desktop({"action": "renew"})
        status, _ = base.call(self.port, "/api/messages", new_chat(current, "cancelled"), self.key)
        self.assertEqual(status, 401)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.chat.list_chats()["chats"], [])

    def test_claude_server_does_not_allow_bypass(self):
        self.approve()
        self.chat.server_info["providers"] = ["claude"]
        data = self.targets("server")
        self.assertEqual(data["providers"], ["claude"])
        self.assertNotIn("bypass", rights(data, "claude")["Workspace"])
        forged = new_chat(ids(data)["Workspace"], "forged", provider="claude", permission="bypass",
                          model=data["claude"][0]["id"])
        self.denied(forged, (403,))

    def test_remote_folders_models_launch_and_offline(self):
        self.approve()
        for target, (listed, shared, right, hidden) in REMOTE.items():
            with self.subTest(target=target):
                field = core.REMOTE_FOLDERS[target]
                for request_id, folder, permission, extra in (
                        ("s", shared, right, {}), ("h", hidden, "bypass", {"remote_enabled": False})):
                    self.chat.submit(dict(request_id=request_id + target, text="Intro", provider="codex",
                        machine=target, permission=permission, model="qa-model", effort="medium",
                        **{field: folder}, **extra))
                self.idle()
                secrets = (listed, shared, hidden, leaf(hidden))
                result = self.targets(target, secrets)
                self.assertEqual((result["online"], result["providers"], result["models"]),
                                 (True, ["codex"], MODELS))
                self.assertEqual(rights(result), {"Workspace": {"read-only"}, leaf(listed): {"read-only"},
                                                  leaf(shared): {"read-only", right}})
                env = ids(result)
                plain = new_chat(env[leaf(listed)], target + "-plain")
                for i, bad in enumerate((dict(provider="claude"), dict(model="other-model"),
                                         dict(effort="high"), dict(permission="bypass"),
                                         dict(phone_target=listed), dict(phone_target=hidden))):
                    self.denied(dict(plain, request_id=f"{target}-bad{i}", **bad))
                for i, bad in enumerate((dict(machine=target), {field: listed}, dict(workspace=listed))):
                    self.denied(dict(plain, request_id=f"{target}-key{i}", **bad), SHAPE)
                if right != "bypass":
                    self.denied(new_chat(env[leaf(shared)], target + "-elevate", permission="bypass"))
                for folder, permission in ((listed, "read-only"), (shared, right)):
                    body = new_chat(env[leaf(folder)], f"{target}-{permission}", permission=permission)
                    options = self.launch(body, secrets)
                    self.assertEqual((options["machine"], options["workspace"], options["permission"]),
                                     (target, folder, permission))
                self.set_status(target, online=False)
                status, data = base.call(self.port, "/api/phone-targets/" + target, key=self.key)
                self.assertIn(status, (200, 409))
                if status == 200:
                    self.assertFalse(data["online"])
                self.denied(dict(plain, request_id=target + "-offline"), (409,))


if __name__ == "__main__":
    unittest.main()
