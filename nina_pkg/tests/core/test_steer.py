"""Exercise stdin ownership using real pipe descriptors, without a model or terminal."""
from __future__ import annotations

import io
import os
import select
import threading
import time
import unittest

from nina.agent.steer import StdinSteer


class TestStdinSteer(unittest.TestCase):
    def pipe(self):
        reader, writer = os.pipe()
        source = os.fdopen(reader, "r", encoding="utf-8")
        self.addCleanup(source.close)
        self.addCleanup(os.close, writer)
        steer = StdinSteer(source)
        self.addCleanup(steer.stop)
        return steer, source, writer

    def collect(self, steer, count=1):
        lines = []
        deadline = time.monotonic() + 2
        while len(lines) < count and time.monotonic() < deadline:
            lines.extend(steer.drain())
            if len(lines) < count:
                threading.Event().wait(0.005)
        self.assertEqual(len(lines), count)
        return lines

    def test_inactive_input_stays_available_to_prompt(self):
        steer, source, writer = self.pipe()
        steer.start()
        os.write(writer, b"next prompt\n")
        threading.Event().wait(0.08)
        self.assertEqual(steer.drain(), [])
        self.assertTrue(select.select([source], [], [], 0)[0])
        self.assertEqual(source.readline(), "next prompt\n")

    def test_active_lines_are_queued_in_order_and_drain_is_nonblocking(self):
        steer, source, writer = self.pipe()
        steer.start()
        steer.set_active(True)
        os.write(writer, "correction one\nuse café instead\n".encode())
        self.assertEqual(self.collect(steer, 2), ["correction one", "use café instead"])
        self.assertEqual(steer.drain(), [])
        self.assertFalse(select.select([source], [], [], 0)[0])

    def test_deactivation_preserves_later_input_and_can_reactivate(self):
        steer, source, writer = self.pipe()
        steer.start()
        steer.set_active(True)
        os.write(writer, b"first correction\n")
        self.assertEqual(self.collect(steer), ["first correction"])
        steer.set_active(False)
        os.write(writer, b"ordinary prompt\n")
        threading.Event().wait(0.08)
        self.assertEqual(steer.drain(), [])
        self.assertTrue(select.select([source], [], [], 0)[0])
        self.assertEqual(source.readline(), "ordinary prompt\n")
        steer.set_active(True)
        os.write(writer, b"second correction\n")
        self.assertEqual(self.collect(steer), ["second correction"])

    def test_stop_ends_an_inactive_daemon_without_consuming_input(self):
        steer, source, writer = self.pipe()
        steer.start()
        self.assertTrue(steer._thread.daemon)
        os.write(writer, b"leave for prompt\n")
        steer.stop()
        self.assertFalse(steer._thread.is_alive())
        self.assertTrue(select.select([source], [], [], 0)[0])
        self.assertEqual(source.readline(), "leave for prompt\n")

    def test_blank_lines_and_spaces_are_preserved(self):
        steer, _, writer = self.pipe()
        steer.start()
        steer.set_active(True)
        os.write(writer, b"\n  keep spaces  \r\n")
        self.assertEqual(self.collect(steer, 2), ["", "  keep spaces  "])

    def test_partial_line_does_not_block_stop(self):
        steer, _, writer = self.pipe()
        steer.start()
        steer.set_active(True)
        os.write(writer, b"unfinished")
        threading.Event().wait(0.05)
        start = time.monotonic()
        steer.stop()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertFalse(steer._thread.is_alive())
        self.assertEqual(steer.drain(), [])

    def test_stop_is_idempotent_and_does_not_close_the_source(self):
        steer, source, _ = self.pipe()
        steer.stop()
        steer.start()
        steer.start()
        steer.stop()
        steer.stop()
        self.assertFalse(source.closed)

    def test_no_fd_memory_stream_and_eof(self):
        steer = StdinSteer(io.StringIO("one\r\ntwo\n"))
        self.addCleanup(steer.stop)
        steer.set_active(True)
        steer.start()
        self.assertEqual(self.collect(steer, 2), ["one", "two"])
        steer.stop()
        self.assertFalse(steer._thread.is_alive())

    def test_eof_flushes_a_final_unterminated_line(self):
        steer = StdinSteer(io.StringIO("last correction"))
        self.addCleanup(steer.stop)
        steer.set_active(True)
        steer.start()
        self.assertEqual(self.collect(steer), ["last correction"])

    def test_pipe_eof_flushes_unterminated_line_and_exits(self):
        reader, writer = os.pipe()
        source = os.fdopen(reader, "r", encoding="utf-8")
        self.addCleanup(source.close)
        steer = StdinSteer(source)
        self.addCleanup(steer.stop)
        os.write(writer, b"last correction")
        os.close(writer)
        steer.set_active(True)
        steer.start()
        self.assertEqual(self.collect(steer), ["last correction"])
        steer.stop()
        self.assertFalse(steer._thread.is_alive())

    def test_default_stream_is_current_stdin(self):
        from unittest.mock import patch
        with patch("sys.stdin", io.StringIO("from stdin\n")):
            steer = StdinSteer()
        self.addCleanup(steer.stop)
        steer.set_active(True)
        steer.start()
        self.assertEqual(self.collect(steer), ["from stdin"])

    def test_unselectable_blocking_stream_is_rejected_explicitly(self):
        class BlockingStream:
            def readline(self):
                raise AssertionError("must not enter an uninterruptible read")

        with self.assertRaisesRegex(ValueError, "selectable descriptor or StringIO"):
            StdinSteer(BlockingStream())


if __name__ == "__main__":
    unittest.main()
