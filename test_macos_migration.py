"""Use signed dummy bundles on macOS, never register or launch a real application."""
import io
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

if sys.platform == 'darwin':
    from macos import deploy


@unittest.skipUnless(sys.platform == 'darwin', 'requires codesign, ditto and renamex_np')
class MacMigration(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / 'Applications' / 'KESTIR CODE.app'
        self.app.parent.mkdir()
        self.legacy = self.app.with_name('KESTIR CODE Local.app')
        self.backups = self.root / 'backups'
        self.source = self.root / 'stage' / self.app.name
        self.opened, self.registered = [], []
        self.enterContext(patch.multiple(deploy, CORE=self.root, APP=self.app, BACKUPS=self.backups,
                                         check_idle=Mock()))
        self.enterContext(patch.object(deploy, 'STATE', self.root / 'state'))
        self.original_ready = deploy.service_ready
        self.ready = self.enterContext(patch.object(deploy, 'service_ready', return_value=True))
        self.real_run = subprocess.run
        self.enterContext(patch.object(subprocess, 'run', self.run_command))
        self.bundle(self.source, 30)

    def run_command(self, command, **kwargs):
        if command[0] == deploy.REGISTER:
            self.registered.append(command[-1])
            if getattr(self, 'fail_registration', False) and kwargs['check']:
                raise subprocess.CalledProcessError(1, command)
        elif command[0] == '/usr/bin/open':
            self.opened.append(command[-1])
        elif command[0] == '/bin/bash':
            self.assertEqual(command[-1].name, self.app.name)
            self.assertEqual(kwargs['env']['KESTIR_BUILD_NUMBER'], '30')
            self.assertEqual(kwargs['env'].get('KESTIR_LOCAL_SOURCE'), getattr(self, 'linked', str(self.root)))
            shutil.copytree(self.source, command[-1])
        else:
            self.assertIn(command[0], ('/usr/bin/codesign', '/usr/bin/ditto'))
            if not kwargs.get('capture_output'):
                kwargs.setdefault('stderr', subprocess.PIPE)
            return self.real_run(command, **kwargs)

    def bundle(self, path, build, identifier='local.kestir.code.local'):
        contents = path / 'Contents'
        (contents / 'MacOS').mkdir(parents=True)
        executable = 'KESTIR CODE' if path == self.source else 'KestirLocal'
        binary = contents / 'MacOS' / executable
        shutil.copyfile('/usr/bin/true', binary)
        binary.chmod(0o755)
        info = dict(CFBundleName=path.stem, CFBundleExecutable=executable,
                    CFBundleIdentifier=identifier, CFBundlePackageType='APPL',
                    CFBundleShortVersionString='1.2.3', CFBundleVersion=str(build))
        (contents / 'Info.plist').write_bytes(plistlib.dumps(info))
        subprocess.run(['/usr/bin/codesign', '-f', '-s', '-', '--timestamp=none', path],
                       check=True, stderr=subprocess.PIPE)

    def prepare(self):
        (self.root / 'macos').mkdir()
        (self.root / 'macos/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleShortVersionString='1.2.3', CFBundleVersion='27')))
        with patch.object(sys, 'argv', ['deploy.py', '--prepare']), patch.object(sys, 'path', sys.path[:]), \
                patch.dict(sys.modules, update=Mock()), patch.object(deploy, 'save_source'), patch('os.umask'), \
                patch.object(sys, 'stdin', io.StringIO('install\n')), patch('builtins.print'):
            deploy.main()

    def test_install_links_only_when_requested(self):
        (self.root / 'macos').mkdir()
        (self.root / 'macos/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleShortVersionString='1.2.3', CFBundleVersion='27')))
        self.bundle(self.app, 29)
        for args, self.linked in (([], None), (['--updates'], str(self.root))):
            with patch.object(sys, 'argv', ['deploy.py', '--install', *args]), \
                    patch.object(sys, 'path', sys.path[:]), patch.dict(sys.modules, update=Mock()), \
                    patch.dict('os.environ', KESTIR_LOCAL_SOURCE='inherited'), patch('os.umask'), \
                    patch.object(deploy, 'save_source'), patch.object(deploy, 'install') as install, patch('builtins.print'):
                deploy.main()
                install.assert_called_once()

    def test_prepare_migrates_once_and_restore_recovers_original_path(self):
        self.bundle(self.legacy, 29)
        old = deploy.inspect(self.legacy)
        self.assertEqual(deploy.installed_app(), self.legacy)
        self.prepare()
        self.assertEqual(self.opened, [self.app])
        self.assertEqual(deploy.installed_app(), self.app)
        self.assertEqual(deploy.bundle_info(self.app)['CFBundleExecutable'], 'KESTIR CODE')
        self.assertFalse(self.legacy.exists())
        self.assertEqual(deploy.inspect(self.app), deploy.inspect(self.source))
        self.assertEqual(deploy.install(self.source), 'Already installed')
        saved, = self.backups.glob('*.saved')
        self.assertEqual(deploy.inspect(saved), old)
        deploy.install(saved, restore=True)
        self.assertEqual(deploy.inspect(self.legacy), old)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.registered, [self.app, self.legacy])

    def test_failed_registration_rolls_back_and_reopens_legacy(self):
        self.bundle(self.legacy, 29)
        old = deploy.inspect(self.legacy)
        self.fail_registration = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.prepare()
        self.assertEqual(deploy.inspect(self.legacy), old)
        self.assertFalse(self.app.exists())
        self.assertEqual(self.registered, [self.app, self.legacy])
        self.assertEqual(self.opened, [self.legacy])

    def test_older_version_with_higher_build_is_rejected(self):
        self.bundle(self.app, 29)
        older = dict(CFBundleShortVersionString="1.2.2")
        with self.assertRaisesRegex(ValueError, "older"):
            deploy.guard_version(older, self.app)
        info = deploy.bundle_info
        with patch.object(deploy, "bundle_info", side_effect=lambda app: dict(info(app), **older) if app == self.source else info(app)):
            with self.assertRaisesRegex(ValueError, "older"):
                deploy.install(self.source)
        self.assertFalse(list(self.backups.glob("*.saved")))

    def test_closed_failed_start_restores_only_verified_backup(self):
        self.bundle(self.legacy, 29)
        old = deploy.inspect(self.legacy)
        with patch.object(deploy, "open_verified", side_effect=ValueError("test")), self.assertRaisesRegex(ValueError, "restored"):
            self.prepare()
        self.assertEqual(self.opened, [self.legacy])
        self.assertEqual(deploy.inspect(self.legacy), old)
        self.assertFalse(list(self.backups.glob("*.pending")))
        self.assertEqual(sorted(deploy.inspect(p)[0] for p in self.backups.glob("*.saved")), [29, 30])

    def test_active_session_blocks_replacement_after_failed_start(self):
        with patch.object(deploy, "open_verified", side_effect=ValueError("test")), patch.object(
                deploy, "check_idle", side_effect=ValueError("busy")), patch.object(deploy, "install") as install:
            with self.assertRaisesRegex(ValueError, "busy"):
                deploy.start_or_restore(self.app, (), self.source, (), "hash", None)
            install.assert_not_called()

    def test_startup_receipt_requires_fresh_matching_live_pair(self):
        marker = self.root / "ready"
        marker.write_text(json.dumps(dict(pid=222, parent=111, hash="new")))
        since = marker.stat().st_mtime_ns
        with patch.object(deploy, "service_ready", self.original_ready), patch.object(subprocess, "run") as probe:
            self.assertFalse(deploy.service_ready(marker, "new", since + 1))
            self.assertFalse(deploy.service_ready(marker, "old", since))
            probe.assert_not_called()
            probe.side_effect = [Mock(returncode=0, stdout=value) for value in (b"111", b"111", b"333", b"111")]
            self.assertTrue(deploy.service_ready(marker, "new", since))
            self.assertFalse(deploy.service_ready(marker, "new", since))

    def test_restore_schema_guard(self):
        before = (1, {"turns": (("id", "INTEGER", 1, None, 1),)})
        added = before[1]["turns"] + (("scope", "TEXT", 0, None, 0),)
        self.assertTrue(deploy.compatible(before, (1, {"turns": added})))
        self.assertFalse(deploy.compatible(before, (2, {"turns": added})))
        self.assertFalse(deploy.compatible(before, (1, {})))
        self.assertFalse(deploy.compatible(before, (1, {"turns": added+(("new", "TEXT", 1, None, 0),)})))

    def test_conflicting_or_foreign_app_is_untouched(self):
        self.bundle(self.app, 15, 'other.app')
        original = (self.app / 'Contents/Info.plist').read_bytes()
        with self.assertRaisesRegex(ValueError, 'Expected KESTIR CODE'):
            deploy.install(self.source)
        self.bundle(self.legacy, 29)
        with self.assertRaisesRegex(ValueError, 'Both'):
            deploy.install(self.source)
        self.assertEqual((self.app / 'Contents/Info.plist').read_bytes(), original)
        self.assertEqual(deploy.inspect(self.legacy)[0], 29)
        self.assertFalse(self.registered)

    def test_exclusive_rename_rolls_back_if_target_appears_during_swap(self):
        self.bundle(self.legacy, 29)
        rename = deploy.rename

        def race(src, dst, flags):
            if src == self.legacy and dst == self.app:
                self.app.write_bytes(b'other')
            rename(src, dst, flags)

        with patch.object(deploy, 'rename', race), self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(self.app.read_bytes(), b'other')
        self.assertEqual(deploy.inspect(self.legacy)[0], 29)
        self.assertEqual(self.opened, [self.legacy])

    def test_broken_link_blocks_first_install(self):
        self.legacy.symlink_to(self.root / 'missing')
        with self.assertRaisesRegex(ValueError, 'link'):
            deploy.install(self.source)
        self.assertFalse(self.app.exists())

    def test_tampered_legacy_signature_blocks_update(self):
        self.bundle(self.legacy, 29)
        info = self.legacy / 'Contents/Info.plist'
        info.write_bytes(info.read_bytes() + b'\n')
        with self.assertRaises(subprocess.CalledProcessError):
            deploy.install(self.source)
        self.assertTrue(self.legacy.exists())
        self.assertFalse(self.app.exists())
        self.assertFalse(self.registered)

    def test_zip_uses_signed_short_version_and_new_bundle_name(self):
        path = deploy.package(self.source, self.root / 'output')
        self.assertEqual(path.name, 'KESTIR-CODE-mac-1.2.3.zip')
        with zipfile.ZipFile(path) as archive:
            self.assertIn('KESTIR CODE.app/Contents/Info.plist', archive.namelist())
