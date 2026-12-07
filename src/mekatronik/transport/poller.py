"""Profile and backlight changes where the keyboard's own notifications cannot be read (Windows): `04`
read every POLL_S (tested on Windows 11: 900 reads in 180 s, no error, about 2 ms each, every change
seen, typing unaffected; ARCHITECTURE "Windows port").

`04` also changes with the tool's own writes (`31` lights, `14` select, a slot write): Watched reads it
again after each of them, in the same hold of the keyboard's lock, and compares only with that. So
the lights sent by the program itself never read as the backlight key.

A profile change is passed on with `15` read at once (as the service on Linux does for each profile
report): the Tracker tells an Instant Shift held (`15` still the slot before) from a profile key.
"""
import logging
import threading

from mekatronik.protocol.notifications import status_notes
from mekatronik.transport import DeviceError

log = logging.getLogger("mekatronik")
POLL_S = 0.2
WRITES = {"select", "set_mode", "set_lights", "write_slot"}


class Watched:
    """A direct.Keyboard shared by threads, one request sequence at a time (as sources.Locked), whose
    `04` is compared with the last read."""

    def __init__(self, keyboard, lock):
        self._keyboard, self._lock = keyboard, lock
        self.port = keyboard.port
        self.last = None          # the `04` status compared with: None until the first poll
        self.holding = False      # the computer is suspending: what `04` reads after it is no key

    def __getattr__(self, name):
        method = getattr(self._keyboard, name)
        if not callable(method):
            return method

        def locked(*args, **kwargs):
            with self._lock:
                try:
                    return method(*args, **kwargs)
                finally:
                    if name in WRITES:
                        self._rebase()
        return locked

    def _rebase(self):
        try:
            self.last = self._keyboard.status()
        except DeviceError:
            self.last = None      # the next poll starts again from what it reads

    def poll(self):
        """Read `04` -> [(Notification, `15` for a profile change)] since the last read."""
        with self._lock:
            if self.holding:
                self.last = None
                return []
            now = self._keyboard.status()
            before, self.last = self.last, now
            if before is None:
                return []
            notes = status_notes(before, now)
            found = [(note, self._keyboard.active_profile() if note.kind == "profile" else None) for note in notes]
        if found:
            log.info("keyboard on port %s: 04 %s -> %s%s", self.port, before, now,
                     "".join(f"; 15 {active}" for _, active in found if active is not None))
        return found

    def recover(self):
        """After a failed poll: does the keyboard answer `15` again (direct.Keyboard.answers)? Then it may be
        used again."""
        with self._lock:
            if self._keyboard.answers():
                self._keyboard.failed = False
                self.last = None
                return True
            return False


class Poller:
    def __init__(self, watched, on_notes, on_failed, interval=POLL_S):
        """on_notes(list) with what poll() found, on_failed(why) when the keyboard stopped answering; both
        in the poller's thread."""
        self.watched, self.on_notes, self.on_failed, self.interval = watched, on_notes, on_failed, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"poller {watched.port}", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                notes = self.watched.poll()
            except DeviceError as e:
                if self._stop.is_set():
                    break
                log.info("keyboard on port %s: status not read: %s", self.watched.port, e)
                if not self.watched.recover():
                    if not self._stop.is_set():
                        self.on_failed(str(e))
                    break
                continue
            if notes and not self._stop.is_set():
                self.on_notes(notes)
