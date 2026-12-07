"""The keyboards for the GUI: from the service (Linux) or the agent (Windows), or the keyboards themselves
with --direct, through the same sources as the agent: on Linux on GLib's default context (run by Qt's
loop), on Windows posted to the GUI thread. Every request to a keyboard runs in one worker thread, one at
a time; its result comes back in the GUI thread."""
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
# a from-import: with PySide6 (6.11) loaded, Python 3.15 does not resolve the lazy module attribute
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

from mekatronik.control import lights as control_lights
from mekatronik.control import slots as control_slots
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import state
from mekatronik.storage.profiles import FileError
from mekatronik.transport import DeviceError

WINDOWS = sys.platform == "win32"


def make_source(direct, handler, post):
    """The source of keyboards and events (imported only here: Linux's need GLib)."""
    if WINDOWS:
        if direct:
            from mekatronik.transport.winsources import WinDirectSource
            return WinDirectSource(handler, post)
        from mekatronik.transport.pipeclient import PipeSource
        return PipeSource(handler, post)
    from mekatronik.transport.sources import DirectSource, ServiceSource
    return (DirectSource if direct else ServiceSource)(handler)


@dataclass
class Slot:
    """What the GUI shows of a slot."""
    number: int
    name: str = "…"            # the profile's name, "Unknown content", "Never written"
    known: bool = False        # one of the user's profiles, or what this program wrote
    stale: bool = False        # the name is the profile written last, but the slot no longer matches it
    file: object = None        # the profile file, when known (or written last)
    profile: object = None     # what the slot holds (model Profile): the file's when identical, else read back
    named: bool = False        # profile is the file's (macro names, commands), not only read back
    warning: str = ""          # e.g. the slot or the file changed after it was written
    details: list = field(default_factory=list)   # lines for the "i" popup


@dataclass
class Keyboard:
    """A connected keyboard and what was read of it."""
    device: object             # transport keyboard (service client or direct)
    port: str
    firmware: str = ""
    active: int | None = None
    mode: str = "unknown"
    kept: dict | None = None   # the lights kept in the state file
    lights: tuple | None = None   # the lights now (kept, or as the backlight key left them)
    slots: list = field(default_factory=lambda: [Slot(n) for n in PROFILES])
    read_at: str = ""
    error: str = ""


def describe(content, written):
    """A slot as read, and the state file's entry against it -> Slot fields."""
    number = content.read.slot
    slot = Slot(number)
    if content.state in (control_slots.ERASED, control_slots.INVALID):
        slot.name = "Never written" if content.state == control_slots.ERASED else "Not valid"
        slot.details = [control_slots.unreadable(content)]
    elif content.state == control_slots.UNRECOGNISED:
        slot.name, slot.details = "Unknown content", [f"content not recognised ({content.error})"]
    elif content.exact:
        # identical files (a copy): the one written there, when it is one of them
        file = written.entry.get("file") if written is not None else None
        path, profile = next(((p, pr) for p, pr in content.exact if file is not None and
                              Path(p).resolve() == Path(file).resolve()), content.exact[0])
        slot.name, slot.known, slot.file = profile.name, True, path
        slot.profile, slot.named = profile, True
        slot.details = [f"profile {profile.name} ({path})"]
    else:
        slot.name, slot.profile = "Unknown content", content.profile
        slot.details = ["not one of your profiles (Profiles › Import reads it into a new one)"]
    if written is not None:
        entry = written.entry
        when = entry["time"].strftime("%d %b %H:%M") if hasattr(entry["time"], "strftime") else entry["time"]
        what = f"{entry.get('profile')}" + (f" by the set {entry['set']}" if "set" in entry else ", written alone")
        if written.incomplete:
            slot.warning = "A write did not end: apply the profile again"
        elif written.differs and not slot.known:     # a slot holding one of the files is fine as it is
            slot.warning = "Slot or profile have changed since slot was last written."
        if not slot.known:     # the profile written last, marked when the slot no longer holds it
            slot.name, slot.file = str(entry.get("profile")), entry.get("file")
            slot.stale = written.incomplete or written.differs
            slot.known = not slot.stale
        verified = "verified" if written.verified else "not verified"
        slot.details.append(f"written {when} ({what}; {verified})")
        if slot.warning:
            slot.details.append(slot.warning)
    return slot


class _Handler:
    """What the source calls: added(keyboard), removed(port), event(port, kind, value, slot)."""

    def __init__(self, devices):
        self.added, self.removed, self.event = devices.added, devices.removed, devices.keyboard_event

    def mode_known(self, port, mode):        # WinDirectSource
        self.event(port, "mode", mode)


class Devices(QObject):
    """Signals: keyboards (added or removed), updated(port) (something read), failed(title, text)."""

    keyboards_changed = Signal()
    updated = Signal(str)
    failed = Signal(str, str)
    _main = Signal(object)

    def __init__(self, direct=False):
        super().__init__()
        self.keyboards = {}    # port -> Keyboard
        self.closed = False    # the window has gone: what the source or a request still posts is dropped
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="keyboard")
        self._main.connect(lambda fn: None if self.closed else fn())
        self.source = make_source(direct, _Handler(self), lambda fn, *args: self._main.emit(lambda: fn(*args)))

    def start(self):
        """DeviceError when there is no bus, or the service runs and --direct was asked."""
        self.source.start()

    def close(self):
        self.closed = True
        self.source.close()
        self.keyboards.clear()
        self.pool.shutdown(wait=False, cancel_futures=True)

    # from the source (through _Handler: QObject has an event() of its own)

    def added(self, device):
        self.keyboards[device.port] = Keyboard(device, device.port)
        if len(self.keyboards) == 1:
            try:
                state.follow(device.port)   # the only keyboard takes what is kept under other ports
            except FileError:
                pass
        self.keyboards_changed.emit()
        self.read(device.port)

    def removed(self, port):
        if self.keyboards.pop(port, None) is not None:
            self.keyboards_changed.emit()

    def keyboard_event(self, port, kind, value, slot=None):
        keyboard = self.keyboards.get(port)
        if keyboard is None:
            return
        if kind == "profile":
            keyboard.active = value
        elif kind == "mode":
            keyboard.mode = value
        elif kind == "backlight":
            self.read_lights(port)
            return
        else:
            return
        self.updated.emit(port)

    # requests

    def background(self, fn, done):
        """fn() in the worker thread, then done(result, error) in the GUI thread."""
        def finished(future):
            error = future.exception()
            result = None if error else future.result()
            self._main.emit(lambda: done(result, error))
        self.pool.submit(fn).add_done_callback(finished)

    def read(self, port):
        """Everything the GUI shows of a keyboard, read again."""
        keyboard = self.keyboards.get(port)
        if keyboard is None:
            return
        device = keyboard.device

        def work():
            firmware = device.open()
            active = device.active_profile()
            mode = device.mode() if getattr(device, "via", "direct") == "service" else "unknown"
            kept, now, _ = control_lights.current_lights(device)
            found = control_slots.candidates()
            slots = []
            for number in PROFILES:
                read = device.read_slot(number)
                content = control_slots.identify_slot(read, found)
                entry = state.slot(port, number)
                slots.append(describe(content, control_slots.written(read, entry) if entry else None))
            return firmware, active, mode, kept, now.lights, slots

        def done(result, error):
            if port not in self.keyboards:
                return
            if error is not None:
                keyboard.error = str(error)
                self.updated.emit(port)
                if not isinstance(error, (DeviceError, FileError)):
                    raise error
                return
            (keyboard.firmware, keyboard.active, keyboard.mode, keyboard.kept, keyboard.lights,
             keyboard.slots) = result
            keyboard.error = ""
            keyboard.read_at = time.strftime("%H:%M")
            self.updated.emit(port)
        self.background(work, done)

    def read_lights(self, port):
        keyboard = self.keyboards.get(port)
        if keyboard is None:
            return

        def done(result, error):
            if error is None and port in self.keyboards:
                keyboard.kept, keyboard.lights = result[0], result[1].lights
                self.updated.emit(port)
        self.background(lambda: control_lights.current_lights(keyboard.device), done)

    def select(self, port, slot):
        self.source.select(port, slot, lambda error: error and self.failed.emit(f"Slot {slot}", error))

    def set_mode(self, port, mode):
        self.source.set_mode(port, mode, lambda error: error and self.failed.emit(f"{mode.capitalize()} mode", error))
