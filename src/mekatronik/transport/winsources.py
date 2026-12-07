"""The keyboards on Windows, from this process (the agent; the GUI and the CLI when no agent runs):
WinUSB on interface 1 (`mekatronik driver`) gives the control requests and the consumer reports;
the profile and backlight changes come from polling `04` (transport/poller.py). No GLib: the handler
(added(keyboard), removed(port), event(port, kind, value, slot), as transport/sources.py) is called
through post(fn, *args), which runs fn in the program's main thread (Qt's).

Arrival and removal: Windows' device notifications (CM_Register_Notification) on the WinUSB interface
of the keyboard and on USB devices, each a reason to look again (libusb's list of devices); a
keyboard whose reader or poller ended is looked at again too. A keyboard another program holds
(Access denied: the GUI without the agent, the agent of another user), or one that went away while it
was being opened (No such device: the bind task changing its driver, a port still settling), is tried
again every RETRY_S. A keyboard that failed otherwise is tried again at the next device notification.
A keyboard without WinUSB (a USB port where it was never set up) is reported to unbound(nodes) once it
has stayed so for UNBOUND_WAIT_S when the optional task of new ports is installed (it took 2 s when tried), at once
otherwise.

Media keys: every consumer report but the launch keys' goes to media(report) in the reader's thread
(SendInput there: no wait for the main thread).
"""
import ctypes
import errno
import logging
import threading
import time
import uuid
from ctypes import wintypes

import usb.core
import usb.util

from mekatronik.model.tracker import UNKNOWN, Tracker
from mekatronik.protocol.notifications import parse_consumer_report
from mekatronik.transport import DeviceError, direct, windriver
from mekatronik.transport.consumer import Reader
from mekatronik.transport.poller import Poller, Watched
from mekatronik.transport.wire import MODES

log = logging.getLogger("mekatronik")
KINDS = {"Profile": "profile", "Mode": "mode", "Backlight": "backlight", "Launch": "launch"}   # as sources.py
RETRY_S = 3
UNBOUND_WAIT_S = 15
SETTLE_S = 0.3                 # device notifications come in bursts: look once they are over
WINUSB_INTERFACE = uuid.UUID(windriver.INTERFACE_GUID.strip("{}"))
USB_DEVICE = uuid.UUID("A5DCBF10-6530-11D2-901F-00C04FB951ED")   # GUID_DEVINTERFACE_USB_DEVICE
KEYBOARD_ID = f"VID_{direct.VENDOR_ID:04X}&PID_{direct.PRODUCT_ID:04X}"


class _Filter(ctypes.Structure):    # CM_NOTIFY_FILTER (cfgmgr32.h)
    _fields_ = [("cbSize", wintypes.DWORD), ("Flags", wintypes.DWORD), ("FilterType", wintypes.DWORD),
                ("Reserved", wintypes.DWORD), ("u", ctypes.c_byte * 400)]


_NOTIFY = ctypes.WINFUNCTYPE(wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD) if hasattr(ctypes, "WINFUNCTYPE") else None


class DeviceNotifications:
    """fn() for every arrival or removal of a device interface of the keyboard (any thread)."""

    def __init__(self, fn):
        self.fn = fn
        self.handles = []
        self.callback = _NOTIFY(self._event)     # kept: Windows calls it

    def start(self):
        cm = ctypes.WinDLL("cfgmgr32")
        cm.CM_Register_Notification.argtypes = (ctypes.POINTER(_Filter), ctypes.c_void_p, _NOTIFY,
                                                ctypes.POINTER(ctypes.c_void_p))
        cm.CM_Unregister_Notification.argtypes = (ctypes.c_void_p,)
        self.cm = cm
        for guid in (WINUSB_INTERFACE, USB_DEVICE):
            f = _Filter(cbSize=ctypes.sizeof(_Filter), FilterType=0)    # CM_NOTIFY_FILTER_TYPE_DEVICEINTERFACE
            ctypes.memmove(f.u, guid.bytes_le, 16)
            handle = ctypes.c_void_p()
            rc = cm.CM_Register_Notification(ctypes.byref(f), None, self.callback, ctypes.byref(handle))
            if rc:
                log.warning("device notifications not registered (CONFIGRET %d): keyboards are looked for every "
                            "%d s only", rc, RETRY_S)
                continue
            self.handles.append(handle)

    def _event(self, handle, context, action, data, size):
        try:
            link = ctypes.wstring_at(data + 24) if data and size > 24 else ""   # FilterType, Reserved, GUID
            if KEYBOARD_ID in link.upper():
                self.fn()
        except Exception:
            log.exception("device notification")
        return 0

    def stop(self):
        """Not from inside the callback (Windows would wait for it)."""
        for handle in self.handles:
            self.cm.CM_Unregister_Notification(handle)
        self.handles = []


class _Entry:
    def __init__(self, keyboard, watched, tracker):
        self.keyboard, self.watched, self.tracker = keyboard, watched, tracker
        self.reader = self.poller = None
        self.dead = False


class WinDirectSource:
    def __init__(self, handler, post, media=lambda report: None, unbound=lambda nodes: None, find=lambda: direct.find(check_owner=False),
                 driver_nodes=None, notifications=DeviceNotifications):
        self.handler, self.post, self.media, self.unbound = handler, post, media, unbound
        self.find = find
        self.driver_nodes = driver_nodes or windriver.nodes
        self.keyboards = {}       # port -> _Entry, as the main thread knows them
        self._open = {}           # port -> _Entry, as the scanner knows them
        self._wake = threading.Event()
        self._closing = False
        self._paused = False
        self._busy = set()        # ports another program holds: tried again
        self._failed = set()      # ports that failed: tried again at the next device notification
        self._renew = False       # a device notification came: try the failed ports again
        self._unbound = {}        # instance -> first seen without WinUSB
        self._told = set()        # instances reported to unbound()
        self._notifications = notifications(self._device_changed) if notifications else None
        self._ending = []         # readers stopped: close() waits for them (the interface released)
        self._thread = threading.Thread(target=self._scanner, name="keyboards", daemon=True)

    # --- the program's side (main thread) ----------------------------------------------------------
    def start(self):
        if self._notifications is not None:
            self._notifications.start()
        self._thread.start()
        self.scan()

    def subscribe(self):
        pass

    def scan(self):
        """Look for keyboards again (any thread)."""
        self._wake.set()

    def _device_changed(self):
        self._renew = True
        self.scan()

    def release(self):
        """Give the keyboards up (this session disconnected: another user's agent may take them)."""
        self._paused = True
        self.scan()

    def resume(self):
        self._paused = False
        self.scan()

    def hold(self, on):
        """The computer suspends (on) or has resumed: the keyboard may come back with its power-on lights,
        which must not read as the backlight key; after it, `04` is compared from a new first read."""
        for entry in list(self.keyboards.values()):
            entry.watched.holding = on
            entry.watched.last = None

    def close(self):
        """No more calls to the handler; the keyboards are given up (their reads end within ~2 s)."""
        self._closing = True
        if self._notifications is not None:
            self._notifications.stop()
        self.scan()
        self._thread.join(5)
        for reader in self._ending:
            reader.join(3)

    def select(self, port, slot, done):
        self._in_background(port, lambda entry: entry.watched.select(slot),
                            lambda entry: entry.tracker.selected(slot), done)

    def set_mode(self, port, mode, done):
        """mode: "normal" or "game"."""
        self._in_background(port, lambda entry: entry.watched.set_mode(MODES[mode]),
                            lambda entry: entry.tracker.mode_set(mode), done)

    def mode_seen(self, mode):
        """The mode the typing shows (agent option): one keyboard only (the typing does not say which)."""
        if len(self.keyboards) == 1:
            port, entry = next(iter(self.keyboards.items()))
            first = entry.tracker.mode in (None, UNKNOWN)
            signals = entry.tracker.mode_set(mode)
            if first:       # not a change: the mode was not known yet (the agent has just started)
                self.handler.mode_known(port, mode)
            else:
                self._emit(port, signals)

    def call(self, port, entry, job, signals=None):
        """job(keyboard) in this thread (the agent's pipe: a thread per client), through the keyboard's lock;
        then signals(entry) -> the tracker's signals, in the main thread. DeviceError."""
        if entry.dead:
            raise DeviceError("the keyboard was unplugged")
        result = job(entry.watched)
        if signals is not None:
            self.post(self._signals, port, entry, signals)
        return result

    def _signals(self, port, entry, signals):
        if self.keyboards.get(port) is entry:
            self._emit(port, signals(entry))

    def _in_background(self, port, job, signals, done):
        entry = self.keyboards.get(port)
        if entry is None:
            return

        def run():
            try:
                job(entry)
            except DeviceError as e:
                self.post(done, str(e))
                return
            self.post(self._done, port, entry, signals, done)
        threading.Thread(target=run, name=f"request {port}", daemon=True).start()

    def _done(self, port, entry, signals, done):
        done(None)
        if self.keyboards.get(port) is entry:
            self._emit(port, signals(entry))

    def _added(self, port, entry):
        if self._closing:
            return
        self.keyboards[port] = entry
        self.handler.added(entry.watched)

    def _removed(self, port, entry):
        if self.keyboards.get(port) is entry:
            del self.keyboards[port]
            self.handler.removed(port)

    def _notes(self, port, entry, notes):
        if self.keyboards.get(port) is entry and not self._closing:
            for note, active in notes:
                self._emit(port, entry.tracker.feed(note, active))

    def _emit(self, port, signals):
        for signal in signals:
            values = signal.values
            self.handler.event(port, KINDS[signal.name], values[-1], values[0] if signal.name == "Launch" else None)

    # --- the scanner's thread -----------------------------------------------------------------------
    def _scanner(self):
        while True:
            waiting = any(i not in self._told for i in self._unbound)
            timeout = RETRY_S if (self._busy or waiting) and not self._paused else None
            self._wake.wait(timeout)
            if self._closing:
                break
            time.sleep(SETTLE_S)
            self._wake.clear()
            try:
                self._look()
            except Exception:
                log.exception("looking for keyboards")
        for port in list(self._open):
            self._drop(port)

    def _look(self):
        if self._paused:
            for port in list(self._open):
                self._drop(port)
            return
        try:
            found = {k.port: k for k in self.find()}
        except DeviceError as e:
            log.warning("%s", e)
            found = {}
        for port in list(self._open):
            if port not in found or self._open[port].dead:
                self._drop(port)
        if self._renew:
            self._renew = False
            self._failed.clear()
        self._failed &= set(found)
        self._busy &= set(found)
        for port, keyboard in found.items():
            if port not in self._open and port not in self._failed:
                self._take(port, keyboard)
        self._check_drivers()

    def _take(self, port, keyboard):
        try:
            keyboard.open()
            lock = threading.Lock()
            watched = Watched(keyboard, lock)
            tracker = Tracker()
            tracker.reset(keyboard.active_profile())
            entry = _Entry(keyboard, watched, tracker)
            entry.reader = Reader(keyboard.dev, port, lambda report: self._report(port, entry, report),
                                  lambda why: self._reader_ended(port, entry, why))
            entry.reader.start()
        except usb.core.USBError as e:
            self._refused(port, keyboard, e.errno, str(e))
            return
        except DeviceError as e:
            cause = e.__cause__ or e.__context__
            self._refused(port, keyboard, getattr(cause, "errno", None), str(e))
            return
        self._busy.discard(port)
        entry.poller = Poller(watched, lambda notes: self.post(self._notes, port, entry, notes),
                              lambda why: self._poller_failed(port, entry, why))
        entry.poller.start()
        self._open[port] = entry
        log.info("keyboard on port %s", port)
        self.post(self._added, port, entry)

    def _refused(self, port, keyboard, number, message):
        _close(keyboard)
        if number in (errno.EACCES, errno.EBUSY, errno.EPERM) or "in use by another program" in message:
            if port not in self._busy:
                log.info("keyboard on port %s is in use by another program: tried again every %d s", port, RETRY_S)
            self._busy.add(port)
        elif number == errno.ENOENT or "driver --repair" in message:
            pass      # no WinUSB: _check_drivers tells
        elif number == errno.ENODEV or "No such device" in message:
            log.info("keyboard on port %s went away while opening it (driver changing?): tried again in %d s",
                     port, RETRY_S)
            self._busy.add(port)
        else:
            log.warning("keyboard on port %s: %s", port, message)
            self._failed.add(port)

    def _drop(self, port):
        entry = self._open.pop(port, None)
        if entry is None:
            return
        entry.dead = True
        entry.poller.stop()
        entry.reader.stop()
        self._ending = [r for r in self._ending if not r.done.is_set()] + [entry.reader]
        log.info("keyboard on port %s given up", port)
        self.post(self._removed, port, entry)

    def _report(self, port, entry, report):
        note = parse_consumer_report(report)
        if note is not None:
            self.post(self._notes, port, entry, [(note, None)])
        else:
            self.media(report)

    def _reader_ended(self, port, entry, why):
        entry.poller.stop()
        entry.poller.join(2)
        entry.keyboard.failed = True      # nothing more is sent through this handle (a job still queued)
        _close(entry.keyboard)
        if why is not None:
            log.info("keyboard on port %s: %s", port, why)
            entry.dead = True
            self.scan()

    def _poller_failed(self, port, entry, why):
        log.warning("keyboard on port %s does not answer: %s", port, why)
        entry.dead = True
        self._failed.add(port)
        self.scan()

    def _check_drivers(self):
        try:
            nodes = [n for n in self.driver_nodes() if n.present and not n.bound]
        except (OSError, DeviceError) as e:
            log.info("drivers not read: %s", e)
            return
        now = time.monotonic()
        current = {n.instance for n in nodes}
        self._unbound = {i: t for i, t in self._unbound.items() if i in current}
        self._told &= current
        for n in nodes:
            self._unbound.setdefault(n.instance, now)
        wait = UNBOUND_WAIT_S if nodes and windriver.binds_new_ports() else 0
        due = [n for n in nodes if n.instance not in self._told and now - self._unbound[n.instance] >= wait]
        if due:
            self._told.update(n.instance for n in due)
            self.post(self.unbound, due)


def notifications(keyboard):
    """The notifications of an opened direct.Keyboard as they come, without the agent (`mekatronik monitor`):
    the consumer reports' launch keys and the changes `04` shows (blocks; DeviceError when it goes away)."""
    import queue
    events = queue.Queue()
    watched = Watched(keyboard, threading.Lock())

    def report(data):
        note = parse_consumer_report(data)
        if note is not None:
            events.put(note)
    reader = Reader(keyboard.dev, keyboard.port, report, lambda why: why and events.put(DeviceError(why)))
    poller = Poller(watched, lambda notes: [events.put(note) for note, _ in notes],
                    lambda why: events.put(DeviceError(str(why))))
    reader.start()
    poller.start()
    try:
        while True:
            try:
                item = events.get(timeout=0.2)
            except queue.Empty:
                continue
            if isinstance(item, DeviceError):
                raise item
            yield item
    finally:
        poller.stop()
        reader.stop()
        reader.join(3)


def _close(keyboard):
    try:
        usb.util.dispose_resources(keyboard.dev)
    except (usb.core.USBError, AttributeError):
        pass
