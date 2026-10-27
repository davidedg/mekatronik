"""This user's session: to know when it becomes the active one again (a user switch back: the lights
may have been changed by another user meanwhile), and whether its screen is locked (launch keys are
not run then, unless the user's settings say so). Plasma runs the autostart programs outside the login
session, so the session is the one of this process, else the user's display session."""
import logging
import os

from gi.repository import Gio, GLib

log = logging.getLogger("mekatronik-agent")
LOGIN = "org.freedesktop.login1"
SESSION = "org.freedesktop.login1.Session"
PROPERTIES = "org.freedesktop.DBus.Properties"


def _call(system, path, interface, method, signature, args, reply):
    return system.call_sync(LOGIN, path, interface, method, GLib.Variant(f"({signature})", args),
                            GLib.VariantType(reply), Gio.DBusCallFlags.NONE, -1, None).unpack()


def own_session(system):
    """The object path of this process's logind session, or None."""
    try:
        return _call(system, "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "GetSessionByPID", "u",
                     (os.getpid(),), "(o)")[0]
    except GLib.Error:
        pass
    try:
        user = _call(system, "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "GetUser", "u",
                     (os.getuid(),), "(o)")[0]
        display = _call(system, user, PROPERTIES, "Get", "ss", ("org.freedesktop.login1.User", "Display"), "(v)")[0]
        return display[1] if display[1] != "/" else None
    except GLib.Error:
        return None


class Session:
    def __init__(self):
        try:
            self.system = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        except GLib.Error:
            self.system = None
        self.path = own_session(self.system) if self.system else None
        if self.path is None:
            log.info("no logind session found: the lights are not sent again after a user switch, and the "
                     "launch keys run only with launch_when_locked")

    def watch_active(self, on_active):
        """Calls on_active() each time this session becomes active again; nothing when it is not known."""
        if self.path is None:
            return None

        def changed(connection, sender, path, interface, name, parameters):
            interface_name, values, _ = parameters.unpack()
            if interface_name == SESSION and values.get("Active") is True:
                on_active()

        return self.system.signal_subscribe(LOGIN, PROPERTIES, "PropertiesChanged", self.path, SESSION,
                                            Gio.DBusSignalFlags.NONE, changed)

    def locked(self):
        """Is the screen of this session locked (logind's LockedHint, set by the screen locker)? None when
        it cannot be told."""
        if self.path is None:
            return None
        try:
            return bool(_call(self.system, self.path, PROPERTIES, "Get", "ss", (SESSION, "LockedHint"), "(v)")[0])
        except GLib.Error as e:
            log.warning("whether the screen is locked: %s", e.message)
            return None
