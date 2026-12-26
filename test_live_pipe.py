"""Regression: the last frame must arrive while the writer is still open."""
import io
import os
import queue
import threading
import unittest

import live_run


@unittest.skipIf(os.name != "posix", "POSIX pipe selector")
class LivePipe(unittest.TestCase):
    def check_pipe(self, frame, limit, expected):
        reader, writer = os.pipe()
        done = threading.Event()
        frames = queue.Queue()
        with io.open(reader, "rb", buffering=65536) as stream:
            def consume():
                for line in live_run._live_lines(stream, done, limit):
                    frames.put(line)
                    if len(line) > limit:
                        break

            def produce():
                view = memoryview(frame)
                while view:
                    view = view[os.write(writer, view):]

            # Preload the complete burst on systems with a sufficiently large
            # pipe. On smaller pipes the producer may block until reading starts.
            ready = threading.Event()
            def send():
                produce()
                ready.set()
            out = threading.Thread(target=send, daemon=True)
            out.start()
            ready.wait(.1)
            worker = threading.Thread(target=consume, daemon=True)
            worker.start()
            try:
                for line in expected:
                    try:
                        self.assertEqual(frames.get(timeout=2), line)
                    except queue.Empty:
                        self.fail("Frame stalled until another write or EOF")
                done.set()
                worker.join(1)
                self.assertFalse(worker.is_alive(), "Idle reader failed to stop")
            finally:
                done.set()
                os.close(writer)
                worker.join(1)
                out.join(1)

    def test_completion_without_eof(self):
        for size in (7800, 9000, 11600):
            with self.subTest(size=size):
                first = b'{"method":"item/completed","text":"' + b'a' * size + b'"}\n'
                last = b'{"method":"turn/completed","padding":"' + b'b' * 480 + b'"}\n'
                self.check_pipe(first + last, 32768, [first, last])

    def test_oversize_limit(self):
        self.check_pipe(b"x" * 10000, 9000, [b"x" * 9001])

    def test_split_utf8(self):
        frame = b"x" * 8191 + "řeka\n".encode()
        self.check_pipe(frame, 32768, [frame])
