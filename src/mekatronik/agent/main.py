"""mekatronik-agent: tray icon and desktop notifications of the MEKA G-Unit, launch keys, lights sent
again when the keyboard has forgotten them. Started by the desktop (xdg autostart), or from its menu;
one per user session (a second one exits: launch commands would run twice). GLib only: the tray and
the notifications are D-Bus services of the desktop (tray.py). Configure, the first entry of its menu,
starts the GUI (mekatronik-gui, another package).

    mekatronik-agent [--direct] [--verbose]
"""
import argparse
import importlib.util
import logging
import pathlib
import shutil
import signal
import sys
# a from-import: with PySide6 (6.11) loaded, Python 3.15 does not resolve the lazy module attribute
from concurrent.futures import ThreadPoolExecutor

from gi.repository import Gio, GLib

from mekatronik import version
from mekatronik.agent import session
from mekatronik.agent.core import Agent, run_detached
from mekatronik.transport.sources import DirectSource, ServiceSource
from mekatronik.agent.tray import Item, Notifications, StatusNotifierItem, notify_now, once, own_name, session_bus
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import settings
from mekatronik.storage.profiles import FileError
from mekatronik.transport import DeviceError

log = logging.getLogger("mekatronik-agent")
TITLE = "MEKA G-Unit"    # of the notifications: they are about the keyboard
APP = "Mekatronik"       # of the tray icon: the program, as its tooltip on Windows
MODES = ("normal", "game")
APP_ID = "Mekatronik"     # the application: desktop files Mekatronik(.Agent).desktop, icon Mekatronik
BUS_NAME = "io.github.davidedg.Mekatronik.Agent"   # on the session bus: one agent per session
GUI, GUI_PACKAGE = "mekatronik-gui", "mekatronik-gui"


def has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False
SETTINGS_REST_MS = 200    # an editor saving settings.toml may change it more than once
ICON_SETS = ("default", "darktheme", "brighttheme", "electronic1")   # the icons setting: tray icon APP_ID-<set>
# run from the source tree: its icons (the folder ends in "icons", as Plasma wants); installed: in the icon theme
SOURCE_ICONS = pathlib.Path(__file__).resolve().parents[3] / "linux" / "icons"


def notification_icon():
    """The application icon for the notifications: a notification server looks names up in the system's
    icon theme only, so from the source tree the file itself."""
    path = SOURCE_ICONS / "hicolor" / "48x48" / "apps" / f"{APP_ID}.png"
    return path.as_uri() if path.is_file() else APP_ID


def tray_icon():
    """The tray icon of the icons setting, and what is wrong with the setting (then the default) or None."""
    try:
        name = settings.get("agent", "icons")
    except FileError as e:
        return f"{APP_ID}-default", f"{e}: default tray icon"
    if name not in ICON_SETS:
        return f"{APP_ID}-default", (f"{settings.settings_path()}: agent.icons must be one of "
                                     f"{', '.join(ICON_SETS)}, not {name!r}: default tray icon")
    return f"{APP_ID}-{name}", None


class Tray:
    def __init__(self, connection, direct, session, quit, icon=f"{APP_ID}-default", icon_path="",
                 run=run_detached, which=shutil.which, module=has_module):
        """connection: the session bus (tray, notifications); session: session.Session; quit(): end;
        icon, icon_path: the tray icon (StatusNotifierItem); run(argv), which(name), module(name): to start
        the GUI."""
        self.quit, self.run, self.which, self.module = quit, run, which, module
        self.settings_monitor = self.settings_pending = None
        self.icon_problem = None
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="keyboard")
        self.notifications = Notifications(connection, TITLE, notification_icon())
        self.item = StatusNotifierItem(connection, "mekatronik-agent", APP, icon, icon_path)
        self.agent = Agent(self.notify, self.background, self.later, session.locked, changed=self.refresh)
        self.source = (DirectSource if direct else ServiceSource)(Handler(self))
        self.refresh()

    def close(self):
        if self.settings_monitor is not None:
            self.settings_monitor.cancel()
        self.item.close()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def watch_settings(self):
        """The tray icon follows settings.toml (written by the GUI, or by hand) without a restart."""
        self.settings_monitor = Gio.File.new_for_path(str(settings.settings_path())).monitor_file(
            Gio.FileMonitorFlags.NONE, None)
        self.settings_monitor.connect("changed", lambda *_: self._settings_changed())

    def _settings_changed(self):
        if self.settings_pending:
            self.settings_pending()
        self.settings_pending = self.later(SETTINGS_REST_MS, self.reload_settings)

    def reload_settings(self):
        self.settings_pending = None
        icon, problem = tray_icon()
        self.item.set_icon(icon)
        if problem and problem != self.icon_problem:
            self.notify(TITLE, problem)
        self.icon_problem = problem

    def notify(self, title, text, kind=None):
        log.info("%s", text)
        self.notifications.show(title, text, kind)

    def background(self, fn, done):
        """fn() in the worker thread (one at a time, in order), then done(result, error) in the main loop."""
        def finished(future):
            error = future.exception()
            GLib.idle_add(once, done, None if error else future.result(), error)
        self.pool.submit(fn).add_done_callback(finished)

    def later(self, ms, fn):
        source = GLib.timeout_source_new(ms)
        source.set_callback(lambda *_: once(fn))
        source.attach(GLib.MainContext.default())
        return lambda: source.is_destroyed() or source.destroy()

    def menu(self):
        """The menu entries: for each keyboard its profiles and modes, a check mark on those known active."""
        agent = self.agent
        ports = sorted(agent.keyboards)
        items = [Item("configure", "Configure", self.configure), Item("after configure", separator=True)]
        if not ports:
            items.append(Item("none", "No keyboard", enabled=False))
        for port in ports:
            if len(ports) > 1:
                items.append(Item(f"heading {port}", f"Keyboard on port {port}", enabled=False))
            items += [Item(f"profile {port} {slot}", f"Profile {slot}",
                           lambda port=port, slot=slot: self.select(port, slot),
                           radio=True, checked=agent.active.get(port) == slot) for slot in PROFILES]
            items.append(Item(f"after profiles {port}", separator=True))
            items += [Item(f"mode {port} {mode}", f"{mode.capitalize()} mode",
                           lambda port=port, mode=mode: self.set_mode(port, mode),
                           radio=True, checked=agent.modes.get(port) == mode) for mode in MODES]
            items.append(Item(f"after modes {port}", separator=True))
        if not ports:
            items.append(Item("after none", separator=True))
        items.append(Item("quit", "Quit", self.quit))
        return items

    def refresh(self, port=None):
        """The menu and the tooltip again (a keyboard added or removed, a slot or mode changed; a refused
        choice: its check mark goes back)."""
        agent = self.agent
        ports = sorted(agent.keyboards)
        self.item.set_menu(self.menu())
        self.item.set_tooltip("\n".join(
            f"{'' if len(ports) == 1 else p + ': '}profile {agent.active.get(p, '?')}, "
            f"{agent.modes.get(p, 'mode unknown')}" for p in ports) or "no keyboard")

    def configure(self):
        """The GUI, a program of its own (another package; a second start shows the window already open): the
        program installed, else the module next to this one (run from the source tree), as the GUI starts
        the agent."""
        gui = self.which(GUI)
        if gui is not None:
            argv = [gui]
        elif self.module("mekatronik.gui") and self.module("PySide6"):
            argv = [sys.executable, "-m", "mekatronik.gui"]
        else:
            self.notify(TITLE, f"The configuration program is not installed: install the package {GUI_PACKAGE}")
            return
        try:
            self.run(argv)
        except OSError as e:
            self.notify(TITLE, f"Configure: cannot run {argv[0]}: {e.strerror or e}")

    def select(self, port, slot):
        self.source.select(port, slot, lambda error: self.answered(f"Profile {slot}", error))

    def set_mode(self, port, mode):
        self.source.set_mode(port, mode, lambda error: self.answered(f"{mode.capitalize()} mode", error))

    def answered(self, what, error):
        if error:
            self.notify(TITLE, f"{what}: {error}")
        self.refresh()


class Handler:
    """Source events to the agent, and the menu kept up to date."""

    def __init__(self, tray):
        self.tray = tray

    def added(self, keyboard):
        self.tray.agent.added(keyboard)
        self.tray.refresh()

    def removed(self, port):
        self.tray.agent.removed(port)
        self.tray.refresh()

    def event(self, port, kind, value, slot=None):
        self.tray.agent.event(port, kind, value, slot)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mekatronik-agent", description="Tray icon, notifications and launch keys "
                                                                         "of the MEKA G-Unit keyboard.")
    ap.add_argument("--direct", action="store_true", help="without the service (development; refused while it runs)")
    ap.add_argument("--verbose", action="store_true", help="log the events")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(name)s: %(message)s")
    try:
        connection = session_bus()
    except GLib.Error as e:
        print(f"mekatronik-agent: no D-Bus session bus: {e.message}", file=sys.stderr)
        return 1
    if not own_name(connection, BUS_NAME):
        print("mekatronik-agent: already running in this session", file=sys.stderr)
        notify_now(connection, TITLE, notification_icon(), TITLE, "Mekatronik Agent is already running: its icon is in the tray")
        return 0
    loop = GLib.MainLoop()
    for number in (signal.SIGINT, signal.SIGTERM):   # Ctrl+C; the end of the desktop session
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, lambda: once(loop.quit))
    own = session.Session()
    icon, problem = tray_icon()
    tray = Tray(connection, args.direct, own, loop.quit, icon, str(SOURCE_ICONS) if SOURCE_ICONS.is_dir() else "")
    tray.icon_problem = problem
    if problem:
        tray.notify(TITLE, problem)
    tray.watch_settings()
    try:
        tray.source.start()
    except DeviceError as e:
        print(f"mekatronik-agent: {e}", file=sys.stderr)
        tray.close()
        return 1
    own.watch_active(lambda: (tray.source.subscribe(), tray.agent.session_active()))
    loop.run()
    tray.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
