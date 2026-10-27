"""The GUI in the desktop session: one window per session, the agent (running? start, quit, start at
login), the desktop's keyboard layout. All over D-Bus or files: the GUI never imports the agent."""
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from gi.repository import Gio, GLib

NAME = "io.github.davidedg.Mekatronik.Gui"
PATH = "/io/github/davidedg/Mekatronik/Gui"
AGENT = "io.github.davidedg.Mekatronik.Agent"
AGENT_DESKTOP = "Mekatronik.Agent.desktop"
DBUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
XML = f"""<node><interface name="{NAME}"><method name="Activate"/></interface></node>"""


def session_bus():
    return Gio.bus_get_sync(Gio.BusType.SESSION, None)


def _dbus(connection, method, signature, args, reply):
    return connection.call_sync(*DBUS, method, GLib.Variant(signature, args), GLib.VariantType(reply),
                                Gio.DBusCallFlags.NONE, 2000, None).unpack()


class Instance:
    """The window's name on the session bus: the first GUI owns it and is raised by the next ones."""

    def __init__(self, connection, activate):
        self.connection = connection
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.registration = connection.register_object(PATH, node.interfaces[0],
                                                       lambda *a: (activate(), a[-1].return_value(None)), None, None)

    def close(self):
        self.connection.unregister_object(self.registration)

    def own(self):
        """True when this is the first GUI of the session."""
        try:
            return _dbus(self.connection, "RequestName", "(su)", (NAME, 4), "(u)")[0] in (1, 4)   # DO_NOT_QUEUE
        except GLib.Error:
            return True


def activate_first(connection):
    """Raise the window of the GUI already running."""
    try:
        connection.call_sync(NAME, PATH, NAME, "Activate", None, None, Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        pass


class Agent:
    """Is the agent running in this session (changed(running) when that changes); start and quit it."""

    def __init__(self, connection, changed):
        self.connection = connection
        self.running = self._has_owner()
        self.subscription = connection.signal_subscribe(DBUS[0], DBUS[2], "NameOwnerChanged", DBUS[1], AGENT,
                                                        Gio.DBusSignalFlags.NONE, lambda *a: self._owner(a[-1], changed))

    def close(self):
        self.connection.signal_unsubscribe(self.subscription)

    def _has_owner(self):
        try:
            return _dbus(self.connection, "NameHasOwner", "(s)", (AGENT,), "(b)")[0]
        except GLib.Error:
            return False

    def _owner(self, parameters, changed):
        self.running = bool(parameters.unpack()[2])
        changed(self.running)

    def start(self):
        """-> an error message, or None."""
        program = shutil.which("mekatronik-agent")
        argv = [program] if program else [sys.executable, "-m", "mekatronik.agent"]
        try:
            subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError as e:
            return f"cannot run Mekatronik Agent: {e.strerror or e}"
        return None

    def quit(self):
        """Ask it to end (as at the end of the session) -> an error message, or None."""
        try:
            pid = _dbus(self.connection, "GetConnectionUnixProcessID", "(s)", (AGENT,), "(u)")[0]
            os.kill(pid, signal.SIGTERM)
        except (GLib.Error, OSError) as e:
            return f"cannot quit Mekatronik Agent: {e}"
        return None


def _config_dirs():
    return [Path(d) for d in os.environ.get("XDG_CONFIG_DIRS", "/etc/xdg").split(":") if d]


def _user_autostart():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "autostart" / AGENT_DESKTOP


def _system_autostart():
    return next((d / "autostart" / AGENT_DESKTOP for d in _config_dirs()
                 if (d / "autostart" / AGENT_DESKTOP).is_file()), None)


def _hidden(path):
    keys = GLib.KeyFile()
    try:
        keys.load_from_file(str(path), GLib.KeyFileFlags.NONE)
        return keys.get_boolean("Desktop Entry", "Hidden")
    except GLib.Error:
        return False


def starts_at_login():
    user = _user_autostart()
    if user.is_file():
        return not _hidden(user)
    return _system_autostart() is not None


def set_start_at_login(on):
    """The user's own autostart entry: none (the package's applies), Hidden=true to turn it off, or one
    of its own when the package installed none (a copy from the source tree)."""
    user, system = _user_autostart(), _system_autostart()
    if on and system is not None:
        user.unlink(missing_ok=True)
        return
    user.parent.mkdir(parents=True, exist_ok=True)
    if on:
        user.write_text("[Desktop Entry]\nType=Application\nName=Mekatronik Agent\nExec=mekatronik-agent\n"
                        "Icon=Mekatronik\nNoDisplay=true\nX-KDE-autostart-phase=2\n")
    else:
        user.write_text("[Desktop Entry]\nType=Application\nName=Mekatronik Agent\nHidden=true\n")


def desktop_layout():
    """The system's keyboard layout (localed: X11Layout, first of a list), e.g. "it"; "us" when unknown."""
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        value = connection.call_sync("org.freedesktop.locale1", "/org/freedesktop/locale1",
                                     "org.freedesktop.DBus.Properties", "Get",
                                     GLib.Variant("(ss)", ("org.freedesktop.locale1", "X11Layout")),
                                     GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 2000, None).unpack()[0]
        layout = str(value).split(",")[0].strip()
        return layout or "us"
    except GLib.Error:
        return "us"
