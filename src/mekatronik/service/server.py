"""The D-Bus objects of the service: the manager and one object per keyboard.

Every call is authorised first (auth.py), then the keyboard's requests run in its worker thread, in
order. The service checks again everything the direct transport checks (the values travel as bytes
from any authorised process), keeps nothing of the user's, and sends the notifications only to the
subscribers whose session is the active one of the keyboard's seat.
"""
import collections
import logging
from dataclasses import dataclass, field

from gi.repository import Gio, GLib

from mekatronik.model.tracker import Tracker
from mekatronik.service.auth import Refused
from mekatronik.service.worker import Worker
from mekatronik.transport import DeviceError
from mekatronik.transport import dbusapi as api
from mekatronik.transport.hidraw import Reader

log = logging.getLogger("mekatronikd")

DBUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
ISS_RECHECK_S = 0.1   # `15` read again once when it answers another slot than a profile report's


@dataclass
class Keyboard:
    port: str
    seat: str
    path: str
    worker: Worker
    tracker: Tracker = field(default_factory=Tracker)
    ready: bool = False        # opened (`20`, `15`, `04` done)
    reader: Reader | None = None
    registration: int = 0
    notes: collections.deque = field(default_factory=collections.deque)   # waiting for a profile's `15`


class Service:
    def __init__(self, connection, authoriser, devices, idle_seconds=60, on_idle=None):
        """connection: the bus the service owns its name on; devices: the source of keyboards (devices.py);
        idle_seconds: exit (on_idle) after that long with no keyboard, no subscriber and no call (0: never).
        Must be built in the thread that runs the main context it serves."""
        self.context = GLib.MainContext.ref_thread_default()
        self.connection = connection
        self.auth = authoriser
        authoriser.post = self.post
        self.devices = devices
        self.idle_seconds, self.on_idle = idle_seconds, on_idle
        self.keyboards = {}          # port -> Keyboard
        self.retired = {}            # port -> worker of a keyboard gone (it may still end a job)
        self.subscribers = {}        # unique name -> auth.Caller
        self.calls = {}              # unique name -> calls in progress
        self.vanished = set()        # names that went away with calls in progress
        self.idle_source = None
        info = Gio.DBusNodeInfo.new_for_xml(api.XML)
        self.manager_info = info.lookup_interface(api.MANAGER)
        self.keyboard_info = info.lookup_interface(api.KEYBOARD)
        self.registration = connection.register_object(api.MANAGER_PATH, self.manager_info, self._method, None, None)
        self.watch = connection.signal_subscribe(*DBUS[:1], DBUS[2], "NameOwnerChanged", DBUS[1], None,
                                                 Gio.DBusSignalFlags.NONE, self._owner_changed)
        devices.start(self._added, self._removed)
        self._idle_check()

    def close(self):
        """Stop (SIGTERM, idle): the jobs queued get an error, but a job already running ends first (a write
        cut halfway leaves a slot that plays garbage until it is written again) and its caller gets the reply."""
        self.devices.stop()
        for port in list(self.keyboards):
            self._removed(port, "the service mekatronikd stopped")
        self.connection.signal_unsubscribe(self.watch)
        self.connection.unregister_object(self.registration)
        for port, worker in self.retired.items():
            if worker.thread.is_alive():
                log.info("keyboard on port %s: waiting for the request running", port)
            worker.thread.join()
        while self.context.iteration(False):    # the replies the workers posted
            pass
        if self.idle_source:
            self.idle_source.destroy()
        self.connection.flush_sync(None)

    def post(self, fn, *args):
        """Run fn(*args) in the service's main context (from any thread)."""
        source = GLib.idle_source_new()
        source.set_callback(lambda *_: fn(*args) and False)
        source.attach(self.context)

    # keyboards

    def _added(self, port, keyboard, seat):
        if port in self.keyboards:
            return
        before = self.retired.pop(port, None)
        entry = Keyboard(port, seat, api.keyboard_path(port), Worker(keyboard, self.post, before))
        entry.registration = self.connection.register_object(entry.path, self.keyboard_info, self._method, None, None)
        self.keyboards[port] = entry
        log.info("keyboard on port %s (seat %s)", port, seat)

        def opening(keyboard):
            keyboard.open()
            active = keyboard.active_profile()
            keyboard.status()
            return active

        def opened(active, error):
            if port not in self.keyboards:
                return
            entry.ready = True
            if error:
                log.warning("keyboard on port %s: %s", port, error)
            else:
                entry.tracker.reset(active)
                log.info("keyboard on port %s: firmware %s, slot %s active", port, keyboard.firmware, active)
                if self.subscribers:
                    self._start_reader(entry)
            self._broadcast(entry, api.MANAGER_PATH, api.MANAGER, "KeyboardAdded", "os", (entry.path, port))

        entry.worker.submit(opening, opened)
        self._idle_check()

    def _removed(self, port, why=None):
        entry = self.keyboards.pop(port, None)
        if entry is None:
            return
        self._stop_reader(entry)
        entry.worker.stop(why)
        self.retired[port] = entry.worker
        self.connection.unregister_object(entry.registration)
        log.info("keyboard on port %s removed", port)
        self._broadcast(entry, api.MANAGER_PATH, api.MANAGER, "KeyboardRemoved", "os", (entry.path, port))
        self._idle_check()

    # notifications

    def _start_reader(self, entry):
        if entry.reader or not entry.ready or entry.worker.blocked:
            return
        try:
            fds = self.devices.open_reports(entry.port)
        except DeviceError as e:
            log.warning("keyboard on port %s: %s", entry.port, e)
            return
        entry.reader = Reader(entry.port, fds, lambda note: self.post(self._note, entry, note),
                              lambda error: self.post(self._reader_ended, entry, error))
        # what happened while nobody listened was not seen
        entry.worker.submit(lambda keyboard: keyboard.active_profile(),
                            lambda active, error: entry.tracker.reset(None if error else active))

    def _stop_reader(self, entry):
        if entry.reader:
            entry.reader.stop()
            entry.reader = None
        entry.notes.clear()

    def _reader_ended(self, entry, error):
        if entry.reader:
            log.info("keyboard on port %s: reports ended (%s)", entry.port, error)
            self._stop_reader(entry)

    def _note(self, entry, note):
        """A notification, in order: a profile report waits for `15` (an ISS press in Game mode tells
        itself only so: tracker.py), and the notifications after it wait with it."""
        if self.keyboards.get(entry.port) is not entry:
            return
        entry.notes.append(note)
        if len(entry.notes) == 1:
            self._next_note(entry)

    def _next_note(self, entry):
        while entry.notes:
            note = entry.notes[0]
            if note.kind == "profile" and not note.instant_shift:
                entry.worker.submit(lambda keyboard: active_after(keyboard, note.value),
                                    lambda active, error: self._noted(entry, note, None if error else active))
                return
            entry.notes.popleft()
            self._send(entry, entry.tracker.feed(note))

    def _noted(self, entry, note, active):
        if self.keyboards.get(entry.port) is not entry or not entry.notes or entry.notes[0] is not note:
            return   # unplugged, or the reports were closed meanwhile
        entry.notes.popleft()
        self._send(entry, entry.tracker.feed(note, active))
        self._next_note(entry)

    def _send(self, entry, signals):
        for signal in signals:
            self._broadcast(entry, entry.path, api.KEYBOARD, signal.name, signal.signature, signal.values)

    def _broadcast(self, entry, path, interface, name, signature, values):
        """To each subscriber whose session is the active one of the keyboard's seat (unicast)."""
        for sender, caller in list(self.subscribers.items()):
            if self.auth.on_seat(caller, entry.seat):
                self.connection.emit_signal(sender, path, interface, name, api.variant(signature, *values))

    def _subscribe(self, sender, caller):
        first = not self.subscribers
        self.subscribers[sender] = caller
        if first:
            for entry in self.keyboards.values():
                self._start_reader(entry)

    def _unsubscribe(self, sender):
        if self.subscribers.pop(sender, None) is not None and not self.subscribers:
            for entry in self.keyboards.values():
                self._stop_reader(entry)
        self._idle_check()

    def _owner_changed(self, connection, sender, path, interface, signal, parameters):
        name, _, new = parameters.unpack()
        if new or not name.startswith(":"):
            return
        self._unsubscribe(name)
        if name in self.calls:
            self.vanished.add(name)
            self.auth.forget(name)

    # calls

    def _method(self, connection, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        entry = None
        if interface == api.KEYBOARD:
            entry = next((k for k in self.keyboards.values() if k.path == path), None)
            if entry is None:
                invocation.return_dbus_error(api.ERROR + "Device", "the keyboard was unplugged")
                return
        if method == "Unsubscribe":
            self._unsubscribe(sender)
            invocation.return_value(None)
            return
        self.calls[sender] = self.calls.get(sender, 0) + 1
        self._idle_check()
        interactive = bool(invocation.get_message().get_flags() & Gio.DBusMessageFlags.ALLOW_INTERACTIVE_AUTHORIZATION)

        def finish(signature=None, values=(), error=None):
            if sender not in self.vanished:
                if error is not None:
                    name = api.ERROR + error.name if isinstance(error, Refused) else api.error_name(error)
                    invocation.return_dbus_error(name, str(error))
                else:
                    invocation.return_value(api.variant(signature, *values) if signature else None)
            self.calls[sender] -= 1
            if not self.calls[sender]:
                del self.calls[sender]
                self.vanished.discard(sender)
            self._idle_check()

        def authorised(caller, error):
            if error is not None:
                finish(error=error)
            elif sender in self.vanished:
                finish()
            elif entry is not None and self.keyboards.get(entry.port) is not entry:
                finish(error=DeviceError("the keyboard was unplugged"))
            else:
                try:
                    self._serve(entry, method, args, sender, caller, finish)
                except ValueError as e:
                    finish(error=e)

        self.auth.check(sender, api.ACTION_PREFIX + api.ACTIONS[method], entry.seat if entry else None,
                        interactive, authorised)

    def _serve(self, entry, method, args, sender, caller, finish):
        if method == "ListKeyboards":
            visible = [(k.path, k.port) for k in self.keyboards.values() if self.auth.on_seat(caller, k.seat)]
            finish("a(os)", (visible,))
            return
        if method == "Subscribe":
            self._subscribe(sender, caller)
            finish()
            return
        if method == "Mode":
            finish("s", (entry.tracker.mode,))
            return
        if method == "Answers":
            finish("b", (entry.worker.blocked is None,))
            return
        job, signature, after = self._job(entry, method, args)

        def done(result, error):
            if error is not None:
                finish(error=error)
                return
            if after:
                self._send(entry, after(result))
            finish(signature, result if isinstance(result, tuple) else (result,) if signature else ())

        entry.worker.submit(job, done, wanted=lambda: sender not in self.vanished)

    def _job(self, entry, method, args):
        """(job(keyboard), reply signature, after(result) -> signals) of a keyboard method; ValueError for
        values the direct transport would refuse."""
        tracker = entry.tracker
        if method == "Info":
            return lambda k: (k.port, k.firmware or "", entry.seat), "sss", None
        if method == "ActiveSlot":
            return lambda k: k.active_profile(), "y", None
        if method == "Status":
            return lambda k: api.status_out(k.status()), "yayy", None
        if method == "ReadIndex":
            slot = api.slot_in(args[0])
            return lambda k: k.read_index(slot), "ay", None
        if method == "ReadSlot":
            slot = api.slot_in(args[0])
            return lambda k: api.read_out(k.read_slot(slot)), "aybayayay", None
        if method == "WriteSlot":
            slot, matrix, index, data, keymap, iss, after = args
            slot, after = api.slot_in(slot), api.slot_in(after)
            image = api.image_in(matrix, index, data, keymap, iss)

            def write(k):
                retries = []
                k.write_slot(slot, image, after, on_retry=retries.append)
                return (retries,)
            return write, "as", lambda _: tracker.selected(after)
        if method == "Select":
            slot = api.slot_in(args[0])
            return lambda k: k.select(slot), None, lambda _: tracker.selected(slot)
        if method == "SetMode":
            mode, value = args[0], api.mode_in(args[0])
            return lambda k: k.set_mode(value), None, lambda _: tracker.mode_set(mode)
        if method == "SetLights":
            zones = api.zones_in(args[0])

            def lights(k):
                retries = []
                k.set_lights(zones, on_retry=retries.append)
                return (retries,)
            return lights, "as", None
        raise ValueError(f"unknown method {method}")

    # exit when not needed

    def _idle_check(self):
        idle = not self.keyboards and not self.subscribers and not self.calls
        if idle and self.idle_seconds and self.on_idle and self.idle_source is None:
            self.idle_source = GLib.timeout_source_new(self.idle_seconds * 1000)
            self.idle_source.set_callback(self._idle_timeout)
            self.idle_source.attach(self.context)
        elif not idle and self.idle_source is not None:
            self.idle_source.destroy()
            self.idle_source = None

    def _idle_timeout(self, *_):
        self.idle_source = None
        if not self.keyboards and not self.subscribers and not self.calls:
            log.info("no keyboard and no client for %s s: exiting", self.idle_seconds)
            self.on_idle()
        return False


def active_after(keyboard, slot):
    """`15` after a profile report to slot; read again a moment later when it answers another slot, so
    that a profile key is not taken for an ISS press if the keyboard were slow to change."""
    active = keyboard.active_profile()
    if active != slot:
        keyboard.sleep(ISS_RECHECK_S)
        active = keyboard.active_profile()
    return active

