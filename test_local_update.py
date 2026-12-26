import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from macos.update import Updates, fingerprint


class LocalUpdate(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = Path(__file__).resolve().parent
        for pattern in ('*', 'meter/*', 'macos/*'):
            for path in source.glob(pattern):
                if path.is_file():
                    dest = self.root / path.relative_to(source)
                    dest.parent.mkdir(exist_ok=True)
                    dest.write_bytes(path.read_bytes())
        self.before = fingerprint(self.root)

    def test_only_source_changes_trigger_update(self):
        cfg = self.root / 'source.json'
        cfg.write_text(json.dumps(dict(hash=self.before, root=str(self.root))))
        with patch('threading.Thread.start'):
            updates = Updates(self.root)
        (self.root / 'test_example.py').write_text('test')
        self.assertFalse(updates.changed())
        for name in ('index.html', 'core.py', 'macos/Info.plist', 'macos/KestirLocal.swift', 'brand.png'):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(original + b' ')
            self.assertTrue(updates.changed())
            path.write_bytes(original)
            self.assertFalse(updates.changed())

    def test_portable_build_does_not_watch(self):
        (self.root / 'source.json').write_text(json.dumps(dict(hash=self.before, root=None)))
        with patch('threading.Thread.start') as start:
            Updates(self.root)
            start.assert_not_called()

    def test_prepared_build_requires_explicit_commit(self):
        updates = Updates(self.root)
        self.assertFalse(updates.can_apply())
        updates.root = self.root
        updates.original = 'old'
        updates.git = Mock()
        updates.pending = ('a' * 40, 'a' * 40)
        updates.git.apply.return_value = True
        updates.requested.set()
        with patch('subprocess.Popen') as popen, patch('builtins.print') as report:
            child = popen.return_value
            child.stdout.readline.return_value = b'prepared\n'
            child.poll.return_value = None
            updates.watch()
            self.assertEqual([x.args[0] for x in report.call_args_list],
                             ['update available', 'update ready'])
            self.assertTrue(updates.can_apply())
            child.poll.return_value = 1
            self.assertFalse(updates.can_apply())
            updates.commit()
            child.stdin.write.assert_not_called()
            with patch('threading.Thread.start') as retry:
                updates.retry_if_exited()
                retry.assert_called_once()
            self.assertFalse(updates.prepared.is_set())
            child.poll.return_value = None
            updates.pending = ('a' * 40, 'a' * 40)
            updates.requested.set()
            updates.watch()
            updates.commit()
            child.stdin.write.assert_called_once_with(b'install\n')
