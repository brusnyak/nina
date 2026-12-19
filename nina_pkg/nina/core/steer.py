"""Read owner corrections while a turn is active, leaving idle stdin to the REPL."""
from __future__ import annotations

import io
import logging
import os
import queue
import select
import sys
import threading
from typing import TextIO


class StdinSteer:
    """One-shot daemon reader. Deactivate before handing the stream to the REPL.

    Descriptor reads consume one byte at a time so TextIO buffering cannot steal
    later prompt lines. StringIO is supported for callers without a descriptor;
    arbitrary blocking streams without a descriptor cannot be stopped safely.
    The caller owns the stream: stop() joins the thread but never closes stdin.
    """

    def __init__(self, stream: TextIO | None = None) -> None:
        self._stream = sys.stdin if stream is None else stream
        try:
            self._fd: int | None = self._stream.fileno()
        except (AttributeError, OSError, ValueError):
            if not isinstance(self._stream, io.StringIO):
                raise ValueError("steering input needs a selectable descriptor or StringIO") from None
            self._fd = None
        self._queue: queue.Queue[str] = queue.Queue()
        self._condition = threading.Condition()
        self._active = False
        self._stopped = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._condition:
            if self._thread is not None or self._stopped:
                return
            self._thread = threading.Thread(target=self._run, name="nina-stdin-steer", daemon=True)
            self._thread.start()

    def set_active(self, active: bool) -> None:
        with self._condition:
            self._active = active
            self._condition.notify_all()

    def drain(self) -> list[str]:
        lines = []
        while True:
            try:
                lines.append(self._queue.get_nowait())
            except queue.Empty:
                return lines

    def stop(self) -> None:
        with self._condition:
            self._stopped = True
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join()

    def _run(self) -> None:
        pending = bytearray()
        encoding = getattr(self._stream, "encoding", None) or "utf-8"
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._active or self._stopped)
                    if self._stopped:
                        return
                if self._fd is not None and not select.select([self._fd], [], [], 0.05)[0]:
                    continue
                with self._condition:
                    # set_active(False) waits for any current read to finish.
                    if self._stopped:
                        return
                    if not self._active:
                        continue
                    if self._fd is None:
                        line = self._stream.readline()
                        if not line:
                            return
                        eof = False
                    else:
                        if not select.select([self._fd], [], [], 0)[0]:
                            continue
                        chunk = os.read(self._fd, 1)
                        pending.extend(chunk)
                        if chunk and chunk != b"\n":
                            continue
                        eof = not chunk
                        if eof and not pending:
                            return
                        line = pending.decode(encoding, errors="replace")
                        pending.clear()
                    self._queue.put(line.removesuffix("\n").removesuffix("\r"))
                    if eof:
                        return
        except (OSError, ValueError) as err:
            logging.getLogger(__name__).warning("Steering input stopped: %s", err)
