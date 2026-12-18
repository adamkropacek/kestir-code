"""Windows update from a linked local checkout. Runs on any OS; no Git, PowerShell or network is used."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('kestir_windows_update_test', ROOT / 'windows' / 'update.py')
update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update)


def forbidden(*args, **kwargs):
    raise AssertionError('a check must not start a process')


class Recorder:
    """Stands in for subprocess.Popen and records each command."""

    def __init__(self, build=0, install=0, archive=True):
        self.calls, self.build, self.install, self.archive = [], build, install, archive

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        script = Path(command[command.index('-File') + 1]).name
        code = self.install
        if script == 'build.ps1':
            code = self.build
            out = Path(command[command.index('-Output') + 1])
            out.mkdir(parents=True)
            if self.archive:
                (out / 'KESTIR-CODE-windows-x64-9.9.zip').write_bytes(b'zip')
        return mock.Mock(wait=mock.Mock(return_value=code), poll=mock.Mock(return_value=code))


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'src'
        for name in update.FIXED + update.REQUIRED + (
                'core.py', 'controls.js', 'windows/desktop.py', 'windows/KestirLocal.cs', 'test_x.py'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        self.resources = self.base / 'install'
        (self.resources / 'app' / 'windows').mkdir(parents=True)
        (self.resources / 'app' / 'windows' / 'source.hash').write_text(update.fingerprint(self.root))
        self.link({'root': str(self.root)})
        self.lines = []

    def link(self, info):
        (self.resources / 'source.json').write_text(json.dumps(info))

    def updates(self):
        return update.Updates(self.resources, self.lines.append)


class Fingerprint(Base):
    def test_tracks_windows_sources_only(self):
        first = update.fingerprint(self.root)
        (self.root / 'test_x.py').write_text('changed')
        (self.root / '.build').mkdir()
        (self.root / '.build' / 'x.py').write_text('x')
        self.assertEqual(update.fingerprint(self.root), first)
        for name in ('windows/desktop.py', 'windows/KestirLocal.cs', 'windows/build.ps1', 'macos/update.py', 'core.py'):
            before = update.fingerprint(self.root)
            (self.root / name).write_text('edited ' + name)
            self.assertNotEqual(update.fingerprint(self.root), before, name)

    def test_command_prints_only_hash(self):
        done = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'windows' / 'update.py'), '--fingerprint',
                               str(self.root)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.strip(), update.fingerprint(self.root))
        self.assertNotIn(str(self.root), done.stdout)


class Link(Base):
    def test_valid_link(self):
        self.assertEqual(update.load_source(self.resources), (self.root, update.fingerprint(self.root)))

    def test_rejects_untrusted_links(self):
        for info in ({'root': str(self.root), 'extra': 1}, {'root': 'src'}, {'root': str(self.base / 'missing')},
                     {'root': str(self.base)}, ['root'], {'root': 7}):
            self.link(info)
            self.assertIsNone(update.load_source(self.resources), info)

    def test_rejects_missing_or_bad_hash(self):
        (self.resources / 'app' / 'windows' / 'source.hash').write_text('x' * 64)
        self.assertIsNone(update.load_source(self.resources))
        (self.resources / 'app' / 'windows' / 'source.hash').unlink()
        self.assertIsNone(update.load_source(self.resources))

    def test_unlinked_archive_never_updates(self):
        (self.resources / 'source.json').unlink()
        updates = self.updates()
        with mock.patch.object(update.threading, 'Thread', forbidden):
            updates.start()
        updates.request()
        self.assertEqual(self.lines, ['update hidden'])


class Check(Base):
    def test_check_runs_nothing_and_shows_only_real_changes(self):
        updates = self.updates()
        with mock.patch.object(subprocess, 'Popen', forbidden), mock.patch.object(subprocess, 'run', forbidden):
            updates.announce()
            self.assertEqual(self.lines, [])
            original = (self.root / 'core.py').read_text()
            (self.root / 'core.py').write_text('local edit')
            updates.announce()
            updates.announce()
            (self.root / 'core.py').write_text(original)
            updates.announce()
            updates.pending = ('a' * 40, 'b' * 40)
            updates.announce()
        self.assertEqual(self.lines, ['update available'])

    def test_git_polls_at_most_every_15_minutes(self):
        updates = self.updates()
        updates.git = mock.Mock(check=mock.Mock(return_value=None))
        waits = []
        updates.stopped = mock.Mock(is_set=lambda: bool(waits), wait=waits.append)
        updates.poll()
        self.assertEqual(updates.git.check.call_count, 1)
        self.assertEqual(waits, [update.CHECK_EVERY])
        self.assertGreaterEqual(update.CHECK_EVERY, 15 * 60)
        self.assertTrue(4 <= update.LOCAL_EVERY <= 10)


class Deploy(Base):
    def run_handle(self, recorder, edit=True):
        if edit:
            (self.root / 'core.py').write_text('local edit')
        updates = self.updates()
        updates.git = mock.Mock()
        updates.pending = ('a' * 40, 'a' * 40)
        updates.git.apply.return_value = True
        env = {'OPENAI_API_KEY': 'secret', 'ANTHROPIC_API_KEY': 'secret', 'KEEP_ME': '1'}
        with mock.patch.object(subprocess, 'Popen', recorder), mock.patch.dict(os.environ, env):
            result = updates.handle()
        return result

    def test_builds_verifies_then_installs_into_linked_source(self):
        recorder = Recorder()
        self.assertTrue(self.run_handle(recorder))
        self.assertEqual(self.lines, ['update ready'])
        (build, build_kw), (install, install_kw) = recorder.calls
        for command, kwargs in recorder.calls:
            self.assertEqual(command[0], str(update.powershell()))
            self.assertTrue(Path(command[0]).is_absolute() or command[0].startswith('C:\\'))
            self.assertNotIn('shell', kwargs)
            self.assertIs(kwargs['stdout'], subprocess.DEVNULL)
            self.assertIs(kwargs['stderr'], subprocess.DEVNULL)
            self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
            self.assertNotIn('ANTHROPIC_API_KEY', kwargs['env'])
            self.assertEqual(kwargs['env']['KEEP_ME'], '1')
        self.assertEqual(build[build.index('-File') + 1], str(self.root / 'windows' / 'build.ps1'))
        self.assertIn('-Verify', build)
        self.assertTrue(Path(build[build.index('-Output') + 1]).is_relative_to(self.root / '.build'))
        self.assertEqual(install[install.index('-File') + 1], str(self.root / 'windows' / 'install.ps1'))
        self.assertTrue(install[install.index('-Archive') + 1].endswith('.zip'))
        self.assertEqual(install[install.index('-Source') + 1], str(self.root))
        self.assertFalse(any(str(self.base) in line for line in self.lines))

    def test_untrusted_or_dirty_checkout_cannot_launch_build(self):
        (self.root / 'core.py').write_text('local edit')
        updates = self.updates()
        with mock.patch.object(subprocess, 'Popen', forbidden):
            self.assertFalse(updates.handle())
            updates.git = mock.Mock()
            updates.pending = ('a' * 40, 'b' * 40)
            updates.git.apply.return_value = False
            self.assertFalse(updates.handle())

    def test_failed_build_never_installs(self):
        for recorder in (Recorder(build=1), Recorder(archive=False)):
            self.lines.clear()
            self.assertFalse(self.run_handle(recorder))
            self.assertEqual(self.lines, ['update failed'])
            self.assertEqual(len(recorder.calls), 1)

    def test_failed_install_reported(self):
        self.assertFalse(self.run_handle(Recorder(install=1)))
        self.assertEqual(self.lines, ['update failed'])

    def test_nothing_to_deploy(self):
        recorder = Recorder()
        self.assertFalse(self.run_handle(recorder, edit=False))
        self.assertEqual((self.lines, recorder.calls), (['update hidden'], []))

    def test_git_fast_forward_only_after_click(self):
        updates = self.updates()
        updates.git = mock.Mock()
        updates.git.apply.side_effect = lambda head, sha: (self.root / 'core.py').write_text('pulled') or True
        updates.pending = ('a' * 40, 'b' * 40)
        updates.announce()
        updates.git.apply.assert_not_called()
        recorder = Recorder()
        with mock.patch.object(subprocess, 'Popen', recorder):
            self.assertTrue(updates.handle())
        updates.git.apply.assert_called_once_with('a' * 40, 'b' * 40)
        self.assertEqual(self.lines, ['update available', 'update ready'])

    def test_failed_fast_forward_hides(self):
        updates = self.updates()
        updates.git = mock.Mock(apply=mock.Mock(return_value=False))
        updates.pending = ('a' * 40, 'b' * 40)
        with mock.patch.object(subprocess, 'Popen', forbidden):
            self.assertFalse(updates.handle())
        self.assertEqual(self.lines, ['update hidden'])
        self.assertIsNone(updates.pending)

    def test_stopped_never_starts(self):
        updates = self.updates()
        updates.stop()
        with mock.patch.object(subprocess, 'Popen', forbidden):
            self.assertIsNone(updates.call('build.ps1', timeout=1))


class SharedGit(Base):
    def test_uses_shared_git_source_with_windows_git(self):
        (self.root / '.git').mkdir()
        git = self.base / 'Git' / 'cmd' / 'git.exe'
        git.parent.mkdir(parents=True)
        git.write_bytes(b'')
        env = {'OPENAI_API_KEY': 'secret', 'CLAUDE_CODE_OAUTH_TOKEN': 'secret', 'USERPROFILE': 'C:\\Users\\x'}
        with mock.patch.object(update, 'git_path', return_value=git), mock.patch.dict(os.environ, env):
            source = update.git_source(self.root)
        self.assertEqual(type(source).__name__, 'GitSource')
        self.assertEqual(type(source).__module__, 'kestir_shared_update')
        self.assertEqual(Path(type(source).run.__code__.co_filename), update.SHARED)
        self.assertNotIn('kestir_shared_update', sys.modules)
        self.assertEqual(source.git, str(git))
        self.assertEqual(source.root, self.root)
        self.assertEqual(source.env['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual(source.env['GCM_INTERACTIVE'], 'never')
        self.assertIn('BatchMode=yes', source.env['GIT_SSH_COMMAND'])
        self.assertNotIn('/usr/bin', source.env['PATH'])
        self.assertNotIn('OPENAI_API_KEY', source.env)
        self.assertNotIn('CLAUDE_CODE_OAUTH_TOKEN', source.env)
        self.assertEqual(source.env['USERPROFILE'], 'C:\\Users\\x')

    def test_no_git_without_checkout_or_known_installation(self):
        with mock.patch.object(update, 'git_path', return_value=None):
            (self.root / '.git').mkdir()
            self.assertIsNone(update.git_source(self.root))
        (self.root / '.git').rmdir()
        with mock.patch.object(update, 'git_path', return_value=self.root / 'core.py'):
            self.assertIsNone(update.git_source(self.root))

    def test_git_path_ignores_untrusted_environment(self):
        with mock.patch.dict(os.environ, {'ProgramW6432': '..\\evil', 'ProgramFiles': '\\\\server\\share'}):
            self.assertEqual(update.known_dir(('ProgramW6432', 'ProgramFiles'), 'C:\\Program Files'),
                             Path('C:\\Program Files'))
        with mock.patch.dict(os.environ, {'SystemRoot': 'D:\\Windows'}):
            self.assertEqual(update.system_root(), Path('D:\\Windows'))

    def test_portable_git_in_fixed_user_directory_only(self):
        with mock.patch.object(update, 'known_dir', return_value=self.base / 'System'), \
                mock.patch.object(Path, 'home', return_value=self.base):
            portable = self.base / 'AppData/Local/Programs/PortableGit/cmd/git.exe'
            portable.parent.mkdir(parents=True)
            (self.root / 'git.exe').write_bytes(b'')
            self.assertIsNone(update.git_path())
            portable.write_bytes(b'')
            self.assertEqual(update.git_path(), portable)
            with mock.patch.object(Path, 'resolve', return_value=self.root / 'git.exe'):
                self.assertIsNone(update.git_path())


class Wiring(unittest.TestCase):
    def read(self, name):
        return (ROOT / 'windows' / name).read_text(encoding='utf-8')

    def test_product_and_window_use_the_build_version_and_match_update_artifacts(self):
        build = self.read('build.ps1')
        cs = self.read('KestirLocal.cs')
        self.assertIn('CFBundleShortVersionString', build)
        self.assertIn('AssemblyProduct("KESTIR CODE")', build)
        self.assertIn('AssemblyTitle("KESTIR CODE")', build)
        self.assertIn('Version.ToString(3)', cs)
        self.assertIn('Stage("title " + Text)', cs)
        self.assertIn('$log -notcontains "title KESTIR CODE $version"', build)
        self.assertNotIn('KESTIR CODE Local', cs)
        self.assertIn('KESTIR-CODE-windows-x64-$version.zip', build)
        self.assertIn("'KESTIR CODE.exe'", build)

    def test_archive_carries_hash_and_shared_module_but_no_link(self):
        build = self.read('build.ps1')
        self.assertIn("'update.py'", build)
        self.assertIn('Copy-Item -LiteralPath "$root\\macos\\update.py"', build)
        self.assertIn('source.hash', build)
        self.assertNotIn('source.json', build)
        install = self.read('install.ps1')
        self.assertIn('[string]$Source', install)
        self.assertIn('must not link a source checkout', install)

    def test_desktop_updates_only_outside_self_test_and_only_from_pipe(self):
        desktop = self.read('desktop.py')
        self.assertIn('if not smoke:', desktop)
        self.assertIn('b"prepare-update"', desktop)
        self.assertNotIn('print(', desktop.replace('print(*words', ''))
        cs = self.read('KestirLocal.cs')
        self.assertEqual(cs.count('WriteLine("prepare-update")'), 1)
        self.assertIn('readyForUpdate', cs)
        # A page message can only ask for the native prompt; it never builds, closes or restarts.
        message = cs[cs.index('private void Message('):cs.index('private async void Loaded(')]
        self.assertIn('if (message == "app-update") { if (!smoke) BeginInvoke(new Action(UpdateRequested)); return; }', message)
        for word in ('prepare-update', 'ReadyForUpdate', 'Restart', 'restart', 'consent', 'updating', 'Relaunch', 'SetState'):
            self.assertNotIn(word, message)
        self.assertEqual(cs.count('UpdateRequested'), 2)
        self.assertNotIn('new Button', cs)
        self.assertIn("e.isTrusted&&e.target instanceof Element&&e.target.closest('#app-update')", cs)
        created = cs[cs.index('AddScriptToExecuteOnDocumentCreatedAsync('):cs.index('Stage("webview-ready")')]
        self.assertIn("if (window===top && location.href==='\" + origin + \"')", created)
        self.assertNotIn('prepare-update', created)
        # Update needs the native prompt (default Cancel) before readyForUpdate and the pipe command.
        asked = cs[cs.index('private async void UpdateRequested('):cs.index('private void AskRestart(')]
        prompt = asked.index('MessageBoxDefaultButton.Button2) == DialogResult.OK')
        self.assertLess(asked.index('prompting = true'), prompt)
        self.assertLess(prompt, asked.index('if (!yes ||'))
        self.assertLess(asked.index('if (!yes ||'), asked.index('await ReadyForUpdate()'))
        self.assertLess(asked.index('await ReadyForUpdate()'), asked.index('WriteLine("prepare-update")'))
        self.assertEqual(cs.count('consent = true'), 1)
        self.assertIn('consent = true', asked)
        restart = cs[cs.index('private void AskRestart('):cs.index('private void Restart(')]
        self.assertIn('MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes', restart)
        # Only fixed state names reach the page.
        self.assertIn('new Regex("^(hidden|available|preparing|waiting|saving|failed|restart)$")', cs)
        self.assertEqual(cs.count('window.kestir.updateState('), 1)
        self.assertIn('if (!smoke) { deadline.Stop(); SetState(state); return; }', cs)
        # Relaunch only the verified Start entry, after a clean update close and after the mutex is released.
        self.assertEqual(cs.count('relaunch = '), 1)
        self.assertIn('if (closing) { Stage("clean-exit"); relaunch = restart && installed && !smoke; End(0); }', cs)
        self.assertEqual(cs.count('restart = true'), 1)
        self.assertIn('again = !smoke && code == 0 && app.relaunch;', cs)
        self.assertLess(cs.index('single.ReleaseMutex();'), cs.index('if (again) Relaunch();'))
        self.assertIn('Path.Combine(menu, "KESTIR CODE.lnk")', cs)
        self.assertIn('Environment.GetFolderPath(Environment.SpecialFolder.Programs)', cs)
        self.assertIn("$link = Join-Path $menu 'KESTIR CODE.lnk'", self.read('install.ps1'))
        self.assertEqual(cs.count('Process.Start('), 2)
        for denied in ('MessageBox.Show(this, "A task is running.', 'if (smoke) { Fail("drafts"); return; }'):
            self.assertIn('restart = false;', cs[cs.index(denied) - 200:cs.index(denied) + 200])


if __name__ == '__main__':
    unittest.main()
