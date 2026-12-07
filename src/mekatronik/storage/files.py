"""Writing the user's files safely: through a temporary file of their own, then put in place (a reader
sees the old file or the new one, never a part); and a lock file for a read-change-write.

On Windows a file cannot be replaced while another process has it open without sharing its deletion
(an antivirus, the indexer, another reader of ours for a moment): the replace is tried again for a while."""
import contextlib
import os
import sys
import tempfile
import time

WINDOWS = sys.platform == "win32"
REPLACE_TRIES = 20          # Windows: 2 s in all
REPLACE_WAIT = 0.1

if WINDOWS:
    import msvcrt
else:
    import fcntl


def _replace(source, target):
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not WINDOWS or attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT)


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".new", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        _replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock on the file path (created if needed) for the block; waits for it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as lock:
        if not WINDOWS:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
            return
        lock.seek(0)
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)   # gives up after ~10 s: then again
                break
            except OSError:
                continue
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
