"""One thread per keyboard: the queue of its requests (item 3 of the design). pyusb and the pacing
waits block, and a profile write takes seconds; the D-Bus loop never waits for them.

A failed job leaves the keyboard as a new run of the CLI would find it: only `15` is sent until it
answers (direct.Keyboard.answers), then the next job may run. The keyboard is blocked until it is
unplugged when it does not answer, or when a `13` failed (after a failed `13` nothing but `15` is sent
until the keyboard loses power).
"""
import logging
import queue
import threading

from mekatronik.protocol import requests as rq
from mekatronik.transport import DeviceError, NotAnswering, UnsupportedFirmware

log = logging.getLogger("mekatronikd")


class Gone(DeviceError):
    """The keyboard was unplugged."""


class Worker:
    def __init__(self, keyboard, post, after=None):
        """keyboard: a direct.Keyboard; post(fn, *args) runs fn in the service's main context; after: the
        worker of the same keyboard before it went and came back (a reset): its last job ends first, so
        that two threads never send requests to one keyboard."""
        self.keyboard = keyboard
        self.post = post
        self.after = after
        self.blocked = None       # the error every job gets: hung, unsupported firmware, gone
        self.queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, name=f"keyboard {keyboard.port}", daemon=True)
        self.thread.start()

    def submit(self, job, done, wanted=lambda: True):
        """Run job(keyboard) in turn; done(result, error) in the main context. A job is skipped (done not
        called) when wanted() is false as it starts: its caller went away."""
        if self.blocked is not None and isinstance(self.blocked, Gone):
            done(None, self.blocked)
            return
        self.queue.put((job, done, wanted))

    def stop(self, why=None):
        """The keyboard was unplugged (or the service stops: why): the jobs still queued get an error."""
        self.blocked = Gone(why or f"keyboard on port {self.keyboard.port} unplugged")
        self.queue.put(None)

    def _run(self):
        if self.after is not None:
            self.after.thread.join()
            self.after = None
        while True:
            item = self.queue.get()
            if item is None:
                break
            job, done, wanted = item
            if not wanted():
                continue
            if self.blocked is not None:
                self.post(done, None, self.blocked)
                continue
            try:
                result, error = job(self.keyboard), None
            except (DeviceError, ValueError) as e:
                result, error = None, e
                if isinstance(e, DeviceError):
                    self._after_failure(e)
            except Exception as e:  # a bug: reported to the caller, the keyboard treated as failed
                log.exception("job on port %s", self.keyboard.port)
                result, error = None, DeviceError(f"internal error: {e}")
                self._after_failure(error)
            self.post(done, result, error)
        while not self.queue.empty():
            item = self.queue.get()
            if item is not None:
                self.post(item[1], None, self.blocked)

    def _after_failure(self, error):
        keyboard = self.keyboard
        if isinstance(error, UnsupportedFirmware):
            self.blocked = error
        elif isinstance(error, NotAnswering) or keyboard.request == rq.READ_DATA or not keyboard.answers():
            what = "a read of the macro data (13) failed" if keyboard.request == rq.READ_DATA else "it does not answer"
            self.blocked = NotAnswering(f"keyboard on port {keyboard.port}: {what}: unplug it and plug it back")
            log.warning("%s", self.blocked)
        else:
            keyboard.failed = False   # it answers: as a new run of the CLI would find it
