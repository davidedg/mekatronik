"""Notifications of the keyboard, read from the hidraw nodes of interfaces 0 and 1 (protocol docs:
device-to-host/81, 82). Nothing is grabbed: with the hwdb of linux/udev the desktop gets no key
event for these codes anyway.

Interface 0 is the boot keyboard: in Normal mode every key press goes through it. Only the
notifications are passed on; every other report is dropped.
"""
import os
import re
import select
import threading
from pathlib import Path

from mekatronik.protocol.notifications import parse_boot_report, parse_consumer_report
from mekatronik.transport import DeviceError

SYSFS = Path("/sys/class/hidraw")
PARSERS = {0: parse_boot_report, 1: parse_consumer_report}  # interface -> parser


def nodes(port, sysfs=SYSFS):
    """{interface: /dev/hidrawN} for interfaces 0 and 1 of the keyboard on a USB port."""
    interface = re.compile(rf"{re.escape(port)}:\d+\.(\d+)")
    found = {}
    if not sysfs.is_dir():
        return found
    for entry in sorted(sysfs.iterdir()):
        for part in Path(os.path.realpath(entry)).parts:
            m = interface.fullmatch(part)
            if m and int(m.group(1)) in PARSERS:
                found[int(m.group(1))] = Path("/dev") / entry.name
    return found


def open_nodes(port, sysfs=SYSFS):
    """The hidraw nodes of interfaces 0 and 1 opened (non-blocking) -> {fd: parser}. DeviceError when
    they are missing or not readable."""
    found = nodes(port, sysfs)
    if set(found) != set(PARSERS):
        raise DeviceError(f"hidraw nodes of interfaces 0 and 1 not found for the keyboard on port {port}")
    fds = {}
    for number, path in sorted(found.items()):
        try:
            fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = PARSERS[number]
        except OSError as e:
            close(fds)
            if isinstance(e, PermissionError):
                raise DeviceError(f"no access to {path}: install the service mekatronikd (or, for development, "
                                  "the udev rule linux/udev/70-mekatronik.rules), or run as root") from None
            raise DeviceError(f"{path}: {e.strerror}") from None
    return fds


def close(fds):
    for fd in fds:
        os.close(fd)


def notifications(port, sysfs=SYSFS):
    """The notifications as they come (blocks). DeviceError when the nodes are missing or not
    readable, or when the keyboard goes away."""
    fds = open_nodes(port, sysfs)
    try:
        yield from read_reports(fds)
    finally:
        close(fds)


def read_one(fd, parser):
    """One report from a ready descriptor -> a notification or None; DeviceError when the node ends."""
    try:
        report = os.read(fd, 64)
    except BlockingIOError:
        return None
    except OSError as e:
        raise DeviceError(f"keyboard gone ({e.strerror})") from None
    if not report:
        raise DeviceError("keyboard gone")
    return parser(report)


def read_reports(fds):
    """Notifications from open report descriptors {fd: parser}, one report per read; DeviceError
    when one of them ends."""
    while True:
        ready, _, _ = select.select(list(fds), [], [])
        for fd in ready:
            notification = read_one(fd, fds[fd])
            if notification:
                yield notification


class Reader:
    def __init__(self, port, fds, on_note, on_end):
        """fds: {fd: parser} (hidraw.open_nodes), closed by stop(); on_note(notification) and on_end(error)
        are called from the reader thread."""
        self.fds = fds
        self.on_note, self.on_end = on_note, on_end
        self.wake_r, self.wake_w = os.pipe()
        self.thread = threading.Thread(target=self._run, name=f"reports {port}", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            while True:
                ready, _, _ = select.select([*self.fds, self.wake_r], [], [])
                if self.wake_r in ready:
                    return
                for fd in ready:
                    note = read_one(fd, self.fds[fd])
                    if note:
                        self.on_note(note)
        except DeviceError as e:
            self.on_end(e)

    def stop(self):
        os.write(self.wake_w, b"x")
        self.thread.join(5)
        close(self.fds)
        os.close(self.wake_r)
        os.close(self.wake_w)
