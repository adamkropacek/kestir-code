"""Exercise the private native command pipe without launching a real installer."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import core
from macos import serve, update


class ConfirmedRestart(unittest.TestCase):
    def test_running_work_and_late_submission(self):
        started = threading.Event()
        stopped = threading.Event()
        calls = []

        def provider(name, text, history, image, cancel):
            calls.append(text)
            if text == 'active':
                started.set()
                if cancel.wait(6):
                    stopped.set()
            return 'test result'

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        server = core.make_server(state_dir=root, provider=provider, port=0)
        self.addCleanup(server.server_close)
        installer = Mock()
        installer.can_apply.side_effect = [False, True]
        installer.commit.side_effect = lambda: self.assertFalse(hasattr(server, 'chat'))
        output = io.StringIO()

        def commands():
            chat = server.chat
            cid = chat.submit(dict(request_id='one', text='active', provider='codex'))['chat_id']
            self.assertTrue(started.wait(2))
            yield 'quit\n'
            self.assertIn('busy', output.getvalue().splitlines())
            self.assertFalse(stopped.is_set())
            yield 'restart-after-update\n'
            self.assertIn('update failed', output.getvalue().splitlines())
            self.assertTrue(chat.busy())
            installer.commit.assert_not_called()
            yield 'prepare-update\n'
            installer.requested.set.assert_called_once()
            chat.submit(dict(chat_id=cid, request_id='two', text='queued', provider='codex'))
            yield 'restart-after-update\n'
            self.fail('Confirmed update did not exit')

        with patch.object(core, 'make_server', return_value=server), patch.object(serve, 'extensions', None), \
                patch.dict(sys.modules, update=update), patch.object(update, 'Updates', return_value=installer), \
                patch('signal.signal'), patch('os.umask'), patch.object(sys, 'stdin', commands()), \
                contextlib.redirect_stdout(output):
            serve.run()
        self.assertTrue(stopped.is_set())
        self.assertNotIn('update busy', output.getvalue())
        installer.commit.assert_called_once()
        with core.make_server(state_dir=root, provider=provider, port=0) as reopened:
            self.assertEqual('interrupted', reopened.chat.receipt('one')['status'])
            deadline = time.monotonic() + 3
            while reopened.chat.receipt('two')['status'] != 'done' and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual('done', reopened.chat.receipt('two')['status'])
        self.assertEqual(['active', 'queued'], calls)

    def test_confirmed_resume_once_and_ordinary_quit_never_replays(self):
        for confirmed in (True, False):
            with self.subTest(confirmed=confirmed):
                started, resumed = threading.Event(), threading.Event()
                calls = []
                def provider(name, text, history, image, cancel):
                    calls.append((text, history))
                    if text == 'first task':
                        started.set()
                        cancel.wait(4)
                    else:
                        resumed.set()
                    return 'done'
                root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                with core.make_server(state_dir=root, provider=provider, port=0) as server:
                    chat = server.chat
                    key = chat.submit(dict(request_id='original', provider='codex', text='first task'))['chat_id']
                    self.assertTrue(started.wait(2))
                    chat.interrupt(updating=confirmed)
                    with chat.lock, chat.db:
                        end = chat.db.execute("SELECT finished_at FROM turns WHERE request_id='original'").fetchone()[0]
                        if confirmed:
                            self.assertFalse(core.queue_update_resume(chat.db, 'original', end))
                        self.assertEqual(int(confirmed), chat.db.execute(
                            "SELECT count(*) FROM turns WHERE status='queued'").fetchone()[0])
                with core.make_server(state_dir=root, provider=provider, port=0) as opened:
                    self.assertEqual('interrupted', opened.chat.receipt('original')['status'])
                    if confirmed:
                        self.assertTrue(resumed.wait(2))
                        self.assertNotEqual(calls[-1][0], 'first task')
                        self.assertEqual(calls[-1][1][-1][0], 'first task')
                with core.make_server(state_dir=root, provider=provider, port=0):
                    pass
                self.assertEqual(len(calls), 1 + int(confirmed))
