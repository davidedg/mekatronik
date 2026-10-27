"""Where a program gets the keyboards and their events: the service (normal use), or the keyboards
themselves with --direct (development; refused while the service runs). Both run on GLib's default
main context (the program's main loop: GLib's in the agent, Qt's in the GUI). They call the handler:
added(keyboard), removed(port), event(port, kind, value, slot).
"""
import logging
import threading

from gi.repository import Gio, GLib

from mekatronik.model.tracker import Tracker
from mekatronik.protocol.requests import MODE_GAME, MODE_NORMAL
from mekatronik.transport import DeviceError
from mekatronik.transport import dbus as client
from mekatronik.transport import dbusapi as api
from mekatronik.transport.hidraw import Reader

log = logging.getLogger("mekatronik")
KINDS = {"Profile": "profile", "Mode": "mode", "Backlight": "backlight", "Launch": "launch"}
MODES = {"normal": MODE_NORMAL, "game": MODE_GAME}


class ServiceSource:
    """Subscribed to mekatronikd (which starts it); when the service starts again (update, crash), the
    subscription and the keyboards are taken again (and so the lights sent again)."""

    def __init__(self, handler):
        self.handler = handler
        self.connection = None
        self.keyboards = {}       # object path -> client.Keyboard
        self.subscribing = False
        self.subscribed = False

    def start(self):
        self.connection = client.connect()
        if self.connection is None:
            raise DeviceError("no D-Bus system bus")
        self.subscriptions = [
            client.subscribe(self.connection, api.KEYBOARD, None, self._signal),
            client.subscribe(self.connection, api.MANAGER, api.MANAGER_PATH, self._manager_signal),
            self.connection.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                                             "/org/freedesktop/DBus", api.NAME, Gio.DBusSignalFlags.NONE, self._owner)]
        self.subscribe()

    def close(self):
        """No more calls to the handler (a program that goes on without it: the GUI's window closed)."""
        if self.connection is not None:
            for subscription in getattr(self, "subscriptions", []):
                self.connection.signal_unsubscribe(subscription)
            self.connection.close_sync(None)
            self.connection = None

    def subscribe(self):
        """Subscribe (again), then announce the keyboards: also when this session becomes active again
        after a refusal."""
        if self.subscribing or self.subscribed:
            return
        self.subscribing = True
        self._call(api.MANAGER_PATH, api.MANAGER, "Subscribe", None, self._subscribed)

    def _call(self, path, interface, method, parameters, done, reply=None):
        def finished(connection, result):
            try:
                value = connection.call_finish(result)
            except GLib.Error as e:
                done(None, e)
            else:
                done(value.unpack() if value is not None else None, None)
        self.connection.call(api.NAME, path, interface, method, parameters,
                             GLib.VariantType(reply) if reply else None,
                             Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, -1, None, finished)

    def _subscribed(self, _, error):
        self.subscribing = False
        if error:
            log.warning("subscribing to mekatronikd: %s", error.message)
            return
        self.subscribed = True
        self._call(api.MANAGER_PATH, api.MANAGER, "ListKeyboards", None, self._listed, "(a(os))")

    def _listed(self, value, error):
        if error:
            log.warning("keyboards of mekatronikd: %s", error.message)
            return
        for path, port in value[0]:
            self._add(path, port)

    def _add(self, path, port):
        if path in self.keyboards:
            return
        keyboard = client.Keyboard(self.connection, path, port)
        self.keyboards[path] = keyboard
        log.info("keyboard on port %s", port)
        self.handler.added(keyboard)

    def _remove(self, path):
        keyboard = self.keyboards.pop(path, None)
        if keyboard is not None:
            self.handler.removed(keyboard.port)

    def _manager_signal(self, connection, sender, path, interface, name, parameters):
        object_path, port = parameters.unpack()
        if name == "KeyboardAdded":
            self._add(object_path, port)
        elif name == "KeyboardRemoved":
            self._remove(object_path)

    def _signal(self, connection, sender, path, interface, name, parameters):
        keyboard = self.keyboards.get(path)
        if keyboard is None or name not in KINDS:
            return
        values = parameters.unpack()
        slot = values[0] if name == "Launch" else None
        self.handler.event(keyboard.port, KINDS[name], values[-1], slot)

    def _owner(self, connection, sender, path, interface, name, parameters):
        _, old, new = parameters.unpack()
        if old and not new:
            log.info("mekatronikd stopped")
            self.subscribed = False
            for path in list(self.keyboards):
                self._remove(path)
        elif new and not self.subscribing:
            log.info("mekatronikd started")
            self.subscribed = False
            self.subscribe()

    def select(self, port, slot, done):
        keyboard = next((k for k in self.keyboards.values() if k.port == port), None)
        if keyboard is not None:
            self._call(keyboard.path, api.KEYBOARD, "Select", GLib.Variant("(y)", (slot,)),
                       lambda _, error: done(error.message if error else None))

    def set_mode(self, port, mode, done):
        """mode: "normal" or "game"; the service sends the Mode signal."""
        keyboard = next((k for k in self.keyboards.values() if k.port == port), None)
        if keyboard is not None:
            self._call(keyboard.path, api.KEYBOARD, "SetMode", GLib.Variant("(s)", (mode,)),
                       lambda _, error: done(error.message if error else None))


class DirectSource:
    """The keyboards themselves (development: needs the uaccess udev rule): udev for their arrival, the
    hidraw reports, Instant Shift dropped as the service does."""

    def __init__(self, handler):
        self.handler = handler
        self.keyboards = {}     # port -> (direct.Keyboard, Tracker, Reader)
        self.lock = threading.Lock()

    def start(self):
        if client.running():
            raise DeviceError("the service mekatronikd is running: leave --direct out, or stop it first")
        from mekatronik.transport.udev import UdevDevices
        self.devices = UdevDevices()
        self.devices.start(self._added, self._removed)

    def subscribe(self):
        pass

    def close(self):
        for port in list(self.keyboards):
            self.keyboards.pop(port)[2].stop()
        if getattr(self, "devices", None) is not None:
            self.devices.stop()

    def _added(self, port, keyboard, seat):
        try:
            with self.lock:
                keyboard.open()
                tracker = Tracker()
                tracker.reset(keyboard.active_profile())
            reader = Reader(port, self.devices.open_reports(port),
                            lambda note: GLib.idle_add(self._note, port, note),
                            lambda error: GLib.idle_add(self._ended, port, error))
        except DeviceError as e:
            log.warning("keyboard on port %s: %s", port, e)
            return
        self.keyboards[port] = (Locked(keyboard, self.lock), tracker, reader)
        self.handler.added(self.keyboards[port][0])

    def _removed(self, port):
        entry = self.keyboards.pop(port, None)
        if entry:
            entry[2].stop()
            self.handler.removed(port)

    def _ended(self, port, error):
        log.info("keyboard on port %s: %s", port, error)
        self._removed(port)

    def _note(self, port, note):
        entry = self.keyboards.get(port)
        if entry:
            self._emit(port, entry[1].feed(note))
        return False

    def _emit(self, port, signals):
        for signal in signals:
            kind, values = KINDS[signal.name], signal.values
            self.handler.event(port, kind, values[-1], values[0] if signal.name == "Launch" else None)

    def select(self, port, slot, done):
        entry = self.keyboards.get(port)
        if entry is not None:
            try:
                entry[0].select(slot)
            except DeviceError as e:
                done(str(e))
                return
            done(None)
            self._emit(port, entry[1].selected(slot))

    def set_mode(self, port, mode, done):
        entry = self.keyboards.get(port)
        if entry is not None:
            try:
                entry[0].set_mode(MODES[mode])
            except DeviceError as e:
                done(str(e))
                return
            done(None)
            self._emit(port, entry[1].mode_set(mode))


class Locked:
    """A direct.Keyboard used from several threads, one request sequence at a time."""

    def __init__(self, keyboard, lock):
        self._keyboard, self._lock = keyboard, lock
        self.port = keyboard.port

    def __getattr__(self, name):
        method = getattr(self._keyboard, name)
        if not callable(method):
            return method

        def locked(*args, **kwargs):
            with self._lock:
                return method(*args, **kwargs)
        return locked
