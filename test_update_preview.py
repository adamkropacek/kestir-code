"""Private update status, invalidation and recovery on disposable files."""
import json
from pathlib import Path
import plistlib
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

from macos import deploy, update


class Preview(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = tmp / 'source'
        self.archive = tmp / 'archive'
        code = Path(__file__).resolve().parent
        for path in update.source_files(code):
            dst = self.root / path.relative_to(code)
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(path, dst)
        resources = tmp / 'Contents/Resources'
        resources.mkdir(parents=True)
        self.plist = self.root / 'macos/Info.plist'
        self.info = plistlib.loads(self.plist.read_bytes())
        shutil.copy2(self.plist, resources.parent / 'Info.plist')
        self.original = update.fingerprint(self.root)
        (resources / 'source.json').write_text(json.dumps(dict(root=str(self.root),hash=self.original)))
        with patch('threading.Thread.start'):
            self.u = update.Updates(resources)

    def test_public_preview_is_only_a_verified_commit(self):
        self.assertEqual(self.u.preview(), 'unavailable')
        self.u.git = Mock()
        self.assertEqual(self.u.preview(), 'current')
        (self.root / 'core.py').write_text('local edit')
        self.assertEqual(self.u.preview(), 'unavailable')
        self.u.pending = ('a' * 40, 'b' * 40)
        self.assertEqual(self.u.preview(), 'git ' + 'b' * 40)
        self.u.expected = 'c' * 40
        self.assertFalse(self.u.source_ready())
        self.u.git.apply.assert_not_called()

    def test_source_change_after_preparation_does_not_stop_work(self):
        self.u.child = Mock()
        self.u.child.poll.return_value = None
        self.u.prepared.set()
        self.u.built = self.original
        self.assertTrue(self.u.can_apply())
        (self.root / 'core.py').write_text('changed')
        with patch('threading.Thread.start') as start:
            self.assertFalse(self.u.can_apply())
            start.assert_called_once()
        self.assertFalse(self.u.prepared.is_set())
        self.u.child.stdin.close.assert_called_once()
        self.u.child.stdin.write.assert_not_called()

    def test_recoverable_source_excludes_profile_and_rejects_tampering(self):
        (self.root / 'chat.sqlite3').write_text('private')
        with patch.dict(sys.modules, update=update):
            saved = deploy.save_source(self.root, self.original, self.archive)
            self.assertEqual(update.fingerprint(saved), self.original)
            self.assertFalse((saved / 'chat.sqlite3').exists())
            (saved / 'index.html').write_text('broken')
            with self.assertRaises(ValueError):
                deploy.save_source(self.root, self.original, self.archive)
