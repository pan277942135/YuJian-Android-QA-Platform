"""Cross-thread and cross-process exclusive lock for all emulator operations."""

from __future__ import annotations

import fcntl
import os
import threading
from pathlib import Path


class AdbLease:
    def __init__(self, owner: "AdbExclusiveLock", fd: int):
        self._owner = owner
        self._fd = fd
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._owner._thread_lock.release()

    def __enter__(self) -> "AdbLease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class AdbExclusiveLock:
    """A non-blocking lease shared by threads and processes on this VM."""

    def __init__(self, lock_file: Path):
        self.lock_file = Path(lock_file)
        self.lock_file.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
        self._thread_lock = threading.Lock()

    def acquire(self) -> AdbLease | None:
        if not self._thread_lock.acquire(blocking=False):
            return None
        fd = -1
        try:
            fd = os.open(self.lock_file, os.O_CREAT | os.O_RDWR, 0o660)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return AdbLease(self, fd)
        except (BlockingIOError, OSError):
            if fd >= 0:
                os.close(fd)
            self._thread_lock.release()
            return None
