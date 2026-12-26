"""Offline regression tests. Run with the selected source or Resources directory as cwd."""
import base64
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))

import pc
import server_host as host


TEXT = '  User input\n\n$() "quoted"\n'
CONTEXT = 'PROFILE-ONLY café 🟩\n\n{"message": "other"}\nEND'
HISTORY = [("one", "two")]
TARGETS = {"server": host, "pc": pc}
RESULTS = {"codex": "ok", "claude": json.dumps({"type": "result", "subtype": "success", "result": "ok"})}


def unpack(machine, packet):
    if machine == "server":
        envelope = json.loads(packet)
        return envelope["args"], base64.b64decode(envelope.pop("body")), envelope
    header, body, png, end = packet.splitlines()
    assert end == b"END"
    return json.loads(header)["args"], base64.b64decode(body), (header, png)


class RemoteProfile(unittest.TestCase):
    def setUp(self):
        for name in ("subprocess.Popen", "subprocess.run"):
            guard = patch(name, side_effect=AssertionError("No subprocesses allowed"))
            guard.start()
            self.addCleanup(guard.stop)

    def send(self, machine, name, history=(), image=None, **options):
        mod = TARGETS[machine]
        opts = {"machine": machine, "permission": "read-only", "request_id": "once", **options}
        with patch.object(mod, "_invoke", return_value=RESULTS[name]) as invoke:
            self.assertEqual(mod.run(name, TEXT, history, image, threading.Event(), options=opts), "ok")
        invoke.assert_called_once()
        raw, _, stream_options = invoke.call_args.args
        self.assertNotIn("shared_context", stream_options)
        args, data, envelope = unpack(machine, raw)
        self.assertNotIn("PROFILE-ONLY", repr(envelope))
        self.assertNotIn("PROFILE-ONLY", repr(stream_options))
        self.assertNotIn("NOT-FOR-MODEL", data.decode())
        return args, data

    def test_no_host_rules_cross_the_remote_boundary(self):
        for machine in TARGETS:
            for name in RESULTS:
                for rules in ("", "QA_ACCOUNT_RULE"):
                    _, data = self.send(machine, name, ecosystem_rules=rules, reference_data="NOT-FOR-MODEL")
                    self.assertNotIn("QA_ACCOUNT_RULE", data.decode())

    def test_exact_input_all_scopes_and_images(self):
        modes = ["read-only", "workspace-write", "bypass"]
        for machine, mod in TARGETS.items():
            for name in RESULTS:
                for permission in modes:
                    if (machine, name, permission) == ("server", "claude", "bypass"):
                        with patch.object(mod, "_invoke") as invoke, self.assertRaises(host.ServerError):
                            mod.run(name, TEXT, [], None, threading.Event(), options=dict(
                                machine=machine, permission=permission, shared_context=CONTEXT))
                        invoke.assert_not_called()
                        continue
                    for history in ([], HISTORY):
                        with self.subTest(machine=machine, provider=name, scope=permission, history=bool(history)):
                            common = dict(permission=permission, history=history, image=[b"first", b"second"])
                            baseline_args, original = self.send(machine, name, **common)
                            args, data = self.send(machine, name, **common, shared_context=CONTEXT,
                                                   work_instructions="NOT-FOR-MODEL", native_thread="NOT-FOR-MODEL",
                                                   account_env={"x": "NOT-FOR-MODEL"}, live_input=object())
                            self.assertEqual(args, baseline_args)
                            self.assertEqual(data, original)
                            if name == "codex":
                                self.assertEqual(data.decode(), TEXT)
                            else:
                                parts = json.loads(data)["message"]["content"]
                                self.assertEqual(len(parts), 3)
                                self.assertEqual(parts[0], dict(type="text", text=TEXT))
                                self.assertEqual([x["type"] for x in parts[1:]], ["image", "image"])

    def test_unsupported_permission_never_reaches_transport(self):
        for machine, mod in TARGETS.items():
            for name in RESULTS:
                with patch.object(mod, "_invoke") as invoke, self.assertRaises(ValueError):
                    mod.run(name, TEXT, [], None, threading.Event(),
                            options=dict(machine=machine, permission="native"))
                invoke.assert_not_called()

    def test_wrong_target_rejected_and_foreign_context_ignored(self):
        for machine, mod in TARGETS.items():
            for name in RESULTS:
                other = "pc" if machine == "server" else "server"
                with patch.object(mod, "_invoke") as invoke, self.assertRaises(ValueError):
                    mod.run(name, TEXT, [], None, threading.Event(),
                            options=dict(machine=other, shared_context=CONTEXT))
                invoke.assert_not_called()
                for bad in (dict(private_turn=True), dict(without_memory=True),
                            dict(shared_context=["PROFILE-ONLY"]), dict(shared_context="á" * 8001)):
                    _, data = self.send(machine, name, **{"shared_context": CONTEXT, **bad})
                    if name == "codex":
                        self.assertEqual(data.decode(), TEXT)
                    else:
                        self.assertEqual(json.loads(data)["message"]["content"], [dict(type="text", text=TEXT)])

    def test_fault_never_replays_or_keeps_profile(self):
        for machine, mod in TARGETS.items():
            other = pc if mod is host else host
            for name in RESULTS:
                with self.subTest(machine=machine, name=name):
                    with patch.object(mod, "_invoke", side_effect=OSError(CONTEXT)) as invoke, \
                            patch.object(other, "_invoke") as fallback, \
                            self.assertRaises((host.ServerError, pc.PCError)) as fault:
                        mod.run(name, TEXT, [], None, threading.Event(), options=dict(machine=machine, shared_context=CONTEXT))
                    invoke.assert_called_once()
                    fallback.assert_not_called()
                    self.assertNotIn("PROFILE-ONLY", str(fault.exception))
                    _, data = self.send(machine, name)
                    if name == "codex":
                        self.assertEqual(data.decode(), TEXT)
                    else:
                        self.assertEqual(json.loads(data)["message"]["content"], [dict(type="text", text=TEXT)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
