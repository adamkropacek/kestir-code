"""Git update channel tests on throwaway local repositories. No network."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from macos import update

ENV = {'PATH': '/usr/bin:/bin', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
       'GIT_TERMINAL_PROMPT': '0', 'LC_ALL': 'C', 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid',
       'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid'}


@unittest.skipUnless(os.access(update.GIT, os.X_OK), 'system git missing')
class GitSourceTest(unittest.TestCase):
    def git(self, cwd, *args):
        return subprocess.run([update.GIT, '-C', str(cwd), *args], env=ENV, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode().strip()

    def commit(self, repo, name, text):
        (repo / name).write_text(text)
        self.git(repo, 'add', name)
        self.git(repo, 'commit', '-q', '-m', name)
        return self.git(repo, 'rev-parse', 'HEAD')

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bare, self.up, self.root = self.tmp / 'remote.git', self.tmp / 'up', self.tmp / 'src'
        self.git(self.tmp, 'init', '-q', '--bare', '-b', 'main', str(self.bare))
        self.git(self.tmp, 'init', '-q', '-b', 'main', str(self.up))
        self.commit(self.up, 'a.txt', 'one\n')
        self.git(self.up, 'push', '-q', str(self.bare), 'main')
        self.git(self.tmp, 'clone', '-q', '-b', 'main', str(self.bare), str(self.root))
        self.source = update.GitSource(self.root)
        self.source.trusted = (str(self.bare),)
        self.source.env = dict(self.source.env, HOME=str(self.tmp), **ENV)

    def publish(self, name='b.txt', text='two\n'):
        sha = self.commit(self.up, name, text)
        self.git(self.up, 'push', '-q', str(self.bare), 'main')
        return sha

    def head(self):
        return self.git(self.root, 'rev-parse', 'HEAD')

    def test_fast_forward(self):
        head, sha = self.head(), self.publish()
        self.assertEqual(self.source.check(), (head, sha))
        self.assertEqual(self.head(), head, 'check must not merge')
        self.assertTrue(self.source.apply(head, sha))
        self.assertEqual(self.head(), sha)
        self.assertEqual((self.root / 'b.txt').read_text(), 'two\n')

    def test_up_to_date(self):
        self.assertIsNone(self.source.check())
        self.assertEqual(self.source.check(include_current=True), (self.head(), self.head()))

    def test_dirty_tracked_refused(self):
        self.publish()
        (self.root / 'a.txt').write_text('mine\n')
        self.assertIsNone(self.source.check())

    def test_untracked_refused(self):
        self.publish()
        (self.root / 'new.txt').write_text('mine\n')
        self.assertIsNone(self.source.check())

    def test_dirty_after_check_keeps_local_edit(self):
        head, sha = self.head(), self.publish()
        found = self.source.check()
        (self.root / 'a.txt').write_text('mine\n')
        self.assertFalse(self.source.apply(*found))
        self.assertEqual(self.head(), head)
        self.assertEqual((self.root / 'a.txt').read_text(), 'mine\n')

    def test_divergence_refused(self):
        self.publish()
        local = self.commit(self.root, 'c.txt', 'local\n')
        self.assertIsNone(self.source.check())
        remote = self.git(self.root, 'rev-parse', 'origin/main')
        self.assertFalse(self.source.apply(local, remote))
        self.assertEqual(self.head(), local)

    def test_remote_moved_after_check(self):
        head, first = self.head(), self.publish()
        found = self.source.check()
        second = self.publish('c.txt', 'three\n')
        self.assertEqual(self.source.check(), (head, second))
        self.assertFalse(self.source.apply(*found))
        self.assertEqual(self.head(), head)
        self.assertNotEqual(first, second)

    def test_head_moved_after_check(self):
        head, sha = self.head(), self.publish()
        self.source.check()
        self.assertFalse(self.source.apply('0' * 40, sha))
        self.assertEqual(self.head(), head)

    def test_untrusted_remote_never_fetched(self):
        self.publish()
        before = self.git(self.root, 'rev-parse', 'origin/main')
        self.source.trusted = update.TRUSTED
        self.assertIsNone(self.source.check())
        self.assertEqual(self.git(self.root, 'rev-parse', 'origin/main'), before)

    def test_wrong_branch_refused(self):
        self.publish()
        self.git(self.root, 'checkout', '-q', '-b', 'other', '--track', 'origin/main')
        self.assertIsNone(self.source.check())

    def test_wrong_upstream_refused(self):
        self.publish()
        self.git(self.root, 'branch', '-q', '--unset-upstream')
        self.assertIsNone(self.source.check())

    def test_hooks_not_run(self):
        head, sha = self.head(), self.publish()
        hook = self.root / '.git/hooks/post-merge'
        hook.write_text('#!/bin/sh\ntouch ./hooked\n')
        hook.chmod(0o755)
        self.assertTrue(self.source.apply(*self.source.check()))
        self.assertFalse((self.root / 'hooked').exists())
        self.assertEqual(self.head(), sha)
        self.assertNotEqual(head, sha)

    def test_missing_git_binary(self):
        self.source.git = str(self.tmp / 'nogit')
        self.assertIsNone(self.source.check())
        self.assertFalse(self.source.apply('0' * 40, '1' * 40))


class SourceReadyTest(unittest.TestCase):
    def test_only_community_repository_is_trusted(self):
        self.assertEqual(set(update.TRUSTED), {
            'https://github.com/adamkropacek/kestir-code-community.git',
            'git@github.com:adamkropacek/kestir-code-community.git',
        })

    def updates(self, changed, pending):
        u = update.Updates.__new__(update.Updates)
        u.lock = mock.MagicMock()
        u.git = mock.Mock()
        u.pending = pending
        u.changed = mock.Mock(side_effect=changed)
        return u

    def test_local_edits_and_untrusted_checkouts_are_not_built(self):
        u = self.updates([True], None)
        self.assertFalse(u.source_ready())
        u.git.apply.assert_not_called()
        u.pending = ('a' * 40, 'b' * 40)
        u.git = None
        self.assertFalse(u.source_ready())

    def test_retry_after_clean_fast_forward(self):
        u = self.updates([True], ('a' * 40, 'a' * 40))
        u.git.apply.return_value = True
        self.assertTrue(u.source_ready())
        u.git.apply.assert_called_once_with('a' * 40, 'a' * 40)

    def test_git_only_on_click(self):
        u = self.updates([True], ('a' * 40, 'b' * 40))
        u.git.apply.return_value = True
        self.assertTrue(u.source_ready())
        u.git.apply.assert_called_once_with('a' * 40, 'b' * 40)
        self.assertIsNone(u.pending)

    def test_refused_apply(self):
        u = self.updates([False], ('a' * 40, 'b' * 40))
        u.git.apply.return_value = False
        self.assertFalse(u.source_ready())

    def test_nothing_pending(self):
        u = self.updates([False], None)
        self.assertFalse(u.source_ready())
        u.git.apply.assert_not_called()


if __name__ == '__main__':
    unittest.main()
