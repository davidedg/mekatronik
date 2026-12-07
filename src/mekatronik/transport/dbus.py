"""Client of the service (mekatronikd): a keyboard with the methods of direct.Keyboard, served over
D-Bus. The service runs the requests (with the same rules and resends) and answers with their result.

MEKATRONIK_BUS picks the bus: system (default), session (the service run with --session, tests), or
none (never the service).
"""
import os

from gi.repository import Gio, GLib

from mekatronik.protocol.notifications import Notification
from mekatronik.transport import DeviceError
from mekatronik.transport import dbusapi as api
from mekatronik.transport.common import compare_slot, differing_lights

READ_TIMEOUT_MS = 60_000
NO_TIMEOUT = GLib.MAXINT32   # writes: the service bounds the time on the keyboard (and asks for a password)
BUSES = {"system": Gio.BusType.SYSTEM, "session": Gio.BusType.SESSION}
MODE_NAMES = {value: name for name, value in api.MODES.items()}
OWNER = "the service mekatronikd"
STOP_HINT = "stop it first (systemctl stop mekatronikd)"


def bus_type():
    """The bus of the service, or None when it is not to be used."""
    return BUSES.get(os.environ.get("MEKATRONIK_BUS", "system"))


def connect():
    """A connection of its own (not the shared one): None when there is no bus."""
    kind = bus_type()
    if kind is None:
        return None
    try:
        address = Gio.dbus_address_get_for_bus_sync(kind, None)
        return Gio.DBusConnection.new_for_address_sync(
            address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
    except GLib.Error:
        return None


def _bus_call(connection, method, signature, args, reply):
    parameters = GLib.Variant(f"({signature})", args) if signature else None
    return connection.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method,
                                parameters, GLib.VariantType(reply), Gio.DBusCallFlags.NONE, -1, None).unpack()


def running(connection=None):
    """Does the service own its name now?"""
    connection = connection or connect()
    if connection is None:
        return False
    try:
        return _bus_call(connection, "NameHasOwner", "s", (api.NAME,), "(b)")[0]
    except GLib.Error:
        return False


def available(connection=None):
    """Is the service running, or can the bus start it?"""
    connection = connection or connect()
    if connection is None:
        return False
    if running(connection):
        return True
    try:
        return api.NAME in _bus_call(connection, "ListActivatableNames", "", (), "(as)")[0]
    except GLib.Error:
        return False


def _raise(e, what, keyboard=False):
    if Gio.DBusError.is_remote_error(e):
        name = Gio.DBusError.get_remote_error(e)
        message = e.message.removeprefix(f"GDBus.Error:{name}: ")
        exception = api.exception_of(name, message)
        if exception is not None:
            raise exception from None
        if name in ("org.freedesktop.DBus.Error.ServiceUnknown", "org.freedesktop.DBus.Error.NameHasNoOwner"):
            raise DeviceError("the service mekatronikd is not running") from None
        if keyboard and name in ("org.freedesktop.DBus.Error.UnknownObject", "org.freedesktop.DBus.Error.UnknownMethod"):
            raise DeviceError("the keyboard was unplugged") from None
    raise DeviceError(f"{what}: {e.message}") from None


def call(connection, path, interface, method, signature, args, reply, timeout=READ_TIMEOUT_MS, log=None):
    if log:
        log(f"mekatronikd {method}{args if signature else '()'}")
    parameters = GLib.Variant(f"({signature})", args) if signature else None
    try:
        result = connection.call_sync(api.NAME, path, interface, method, parameters,
                                      GLib.VariantType(f"({reply})") if reply else None,
                                      Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, timeout, None)
    except GLib.Error as e:
        _raise(e, method, keyboard=path != api.MANAGER_PATH)
    return result.unpack() if reply else ()


def find(connection=None):
    """The keyboards the service offers to this caller, not opened."""
    connection = connection or connect()
    if connection is None:
        raise DeviceError("no D-Bus connection")
    keyboards = call(connection, api.MANAGER_PATH, api.MANAGER, "ListKeyboards", "", (), "a(os)")[0]
    return [Keyboard(connection, path, port) for path, port in keyboards]


class Keyboard:
    """A keyboard served by mekatronikd: the methods of direct.Keyboard."""
    via = "service"

    def __init__(self, connection, path, port):
        self.connection, self.path, self.port = connection, path, port
        self.firmware = None
        self.seat = None
        self.log = None

    def _call(self, method, signature="", args=(), reply="", timeout=READ_TIMEOUT_MS):
        return call(self.connection, self.path, api.KEYBOARD, method, signature, args, reply, timeout, self.log)

    def open(self):
        _, self.firmware, self.seat = self._call("Info", reply="sss")
        return self.firmware

    def active_profile(self):
        return self._call("ActiveSlot", reply="y")[0]

    def mode(self):
        """The mode the service saw last ("normal", "game"), or "unknown"."""
        return self._call("Mode", reply="s")[0]

    def answers(self):
        """After a failed request: does the keyboard answer (False: hung, unplug it)?"""
        return self._call("Answers", reply="b")[0]

    def status(self):
        return api.status_in(*self._call("Status", reply="yayy"))

    def read_index(self, slot):
        return bytes(self._call("ReadIndex", "y", (slot,), "ay")[0])

    def read_slot(self, slot):
        return api.read_in(slot, *self._call("ReadSlot", "y", (slot,), "aybayayay"))

    def select(self, slot):
        self._call("Select", "y", (slot,))

    def set_mode(self, mode):
        self._call("SetMode", "s", (MODE_NAMES[mode],))

    def set_lights(self, zones, gap=None, on_retry=None):
        for line in self._call("SetLights", "as", (api.zones_out(zones),), "as", NO_TIMEOUT)[0]:
            if on_retry:
                on_retry(line)

    def verify_lights(self, zones):
        return differing_lights(self.status(), zones)

    def write_slot(self, slot, image, active_after, on_retry=None):
        retries = self._call("WriteSlot", "yayayayayqy", (slot, *api.image_out(image), active_after), "as",
                             NO_TIMEOUT)[0]
        for line in retries:
            if on_retry:
                on_retry(line)

    def verify_slot(self, slot, image):
        return compare_slot(self.read_slot(slot), image)


def subscribe(connection, interface, path, callback):
    """The signals of the service on an interface (path None: every object). Only from the owner of the
    service's name: another process could send a signal to us (GLib tracks the owner, CVE-2024-34397)."""
    return connection.signal_subscribe(api.NAME, interface, None, path, None, Gio.DBusSignalFlags.NONE, callback)


def notifications(keyboard):
    """The keyboard's notifications as they come (blocks); DeviceError when it goes away or the service
    stops. Instant Shift events are not among them (the service drops them)."""
    connection, context = keyboard.connection, GLib.MainContext.default()
    queue, ended = [], []

    def signal(conn, sender, path, interface, name, parameters):
        values = parameters.unpack()
        if interface == api.MANAGER:
            if name == "KeyboardRemoved" and values[1] == keyboard.port:
                ended.append("the keyboard was unplugged")
            return
        kind = {"Profile": "profile", "Mode": "mode", "Backlight": "backlight", "Launch": "launch"}[name]
        queue.append(Notification(kind, values[-1]))

    def owner(conn, sender, path, interface, name, parameters):
        if not parameters.unpack()[2]:
            ended.append("the service stopped")

    subscriptions = [
        subscribe(connection, api.KEYBOARD, keyboard.path, signal),
        subscribe(connection, api.MANAGER, api.MANAGER_PATH, signal),
        connection.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                                    "/org/freedesktop/DBus", api.NAME, Gio.DBusSignalFlags.NONE, owner),
    ]
    try:
        call(connection, api.MANAGER_PATH, api.MANAGER, "Subscribe", "", (), "")
        while True:
            context.iteration(True)
            while queue:
                yield queue.pop(0)
            if ended:
                raise DeviceError(ended[0])
    finally:
        for subscription in subscriptions:
            connection.signal_unsubscribe(subscription)
        try:
            call(connection, api.MANAGER_PATH, api.MANAGER, "Unsubscribe", "", (), "")
        except DeviceError:
            pass
