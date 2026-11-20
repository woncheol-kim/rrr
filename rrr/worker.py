"""Background directory-size aggregation.

Directory sizes are requested lazily by the UI for rows that are actually on
screen (plus selected directories needed by the status bar).  A daemon thread
computes them using the cache in :mod:`rrr.vfs`, while the main thread keeps
handling keys.
"""

from __future__ import annotations

import queue
import threading

from .vfs import compute_dir_size

MAX_PENDING = 512


class SizeWorker:
    def __init__(self, fs):
        self._fs = fs
        self._queue = queue.Queue()
        self._results = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._pending = set()
        self._closed = False
        self._thread = threading.Thread(
            target=self._run, name="rrr-sizes", daemon=True
        )
        self._thread.start()

    def request(self, node):
        """Ask for a directory's aggregate size; cheap for cached nodes."""
        if not node.is_dir or node.dir_size is not None or self._closed:
            return
        path = node.path
        with self._lock:
            if path in self._pending or len(self._pending) >= MAX_PENDING:
                return
            self._pending.add(path)
        self._queue.put(node)

    def poll(self):
        """Return nodes whose size was computed since the last poll."""
        done = []
        while True:
            try:
                done.append(self._results.get_nowait())
            except queue.Empty:
                break
        return done

    def _run(self):
        while True:
            node = self._queue.get()
            if node is None:
                return
            try:
                compute_dir_size(node)
            except Exception:  # pragma: no cover - defensive
                node.dir_size = node.dir_size if node.dir_size is not None else 0
            with self._lock:
                self._pending.discard(node.path)
            self._results.put(node)

    def stop(self):
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
