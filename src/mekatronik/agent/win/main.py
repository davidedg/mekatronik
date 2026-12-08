"""mekatronik-agent on Windows: the tray icon of the MEKA G-Unit, its notifications, media and launch keys,
lights sent again when the keyboard has forgotten them. The only program that holds the keyboard
while it runs (WinUSB on interface 1 lets one process have it). One per session: a second start tells
the first, which says where its icon is.

Tray as Windows programs have it: a click (left or right) opens the menu, Configure first; profile and
backlight changes on an on-screen display (osd), other messages as toasts. Logs in %LOCALAPPDATA%\\Mekatronik\\agent.log.

    mekatronik-agent [--verbose] [--autostart on|off]
"""
import argparse
import faulthandler
import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCursor, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from mekatronik import version
from mekatronik.agent.core import Agent
from mekatronik.agent.win import elevation, launch, session, toasts, trayicon
from mekatronik.agent.win.osd import Osd
from mekatronik.agent.win.pipeserver import PipeService
from mekatronik.agent.win.media import MediaKeys
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import paths, settings
from mekatronik.storage import winstartup as autostart
from mekatronik.storage.profiles import FileError
from mekatronik.transport import DeviceError, windriver
from mekatronik.transport.winsources import WinDirectSource

log = logging.getLogger("mekatronik-agent")
TITLE = "MEKA G-Unit"
APP = "Mekatronik"
MODES = ("normal", "game")
ICON_SETS = ("default", "darktheme", "brighttheme", "electronic1")
TOAST_MS = 4000
STATE_KINDS = ("profile", "mode", "backlight")     # the on-screen display; other messages are toasts


ICON_ROOTS = (paths.icons_dir(),)


def icon_file(name, size=256):
    """The PNG file of an icon at one size, or None."""
    return next((path for root in ICON_ROOTS if (path := root / f"{size}x{size}" / "apps" / f"{name}.png").is_file()),
                None)


def icon(name):
    """A QIcon of every size of an icon set (PNG files named APP or APP-<set>)."""
    result = QIcon()
    for root in ICON_ROOTS:
        if not root.is_dir():
            continue
        for path in sorted(root.glob(f"*/apps/{name}.png")):
            result.addFile(str(path))
        if not result.isNull():
            break
    return result


def tray_icon():
    try:
        chosen = settings.get("agent", "icons")
    except FileError as e:
        return icon(f"{APP}-electronic1"), str(e)
    problem = None
    if chosen not in ICON_SETS:
        chosen, problem = "default", f"agent.icons must be one of {', '.join(ICON_SETS)}, not {chosen!r}"
    found = icon(f"{APP}-{chosen}")
    return (found if not found.isNull() else icon(APP)), problem


class Bridge(QObject):
    """fn(*args) in the main thread, from any thread."""
    call = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.call.connect(lambda fn, args: fn(*args), Qt.ConnectionType.QueuedConnection)

    def post(self, fn, *args):
        self.call.emit(fn, args)


class Tray:
    def __init__(self, app):
        self.app = app
        self.bridge = Bridge()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="keyboard")
        self.timers = set()
        self.returning = set()     # ports given up for another user's session: their backlight key was not ours
        self.unbound_nodes = []
        self.pipe = None
        try:
            self.toasts = toasts.Toasts(APP, icon_file(APP))
        except (OSError, ImportError) as e:
            log.warning("toasts: %s (balloons instead)", e)
            self.toasts = None
        self.agent = Agent(self.notify, self.background, self.later, session.locked, run=launch.run,
                           changed=lambda port: self.refresh(), parse=launch.command_line)
        self.source = WinDirectSource(Handler(self), self.bridge.post, media=MediaKeys().feed, unbound=self.unbound)
        self.window = session.SessionWindow(
            on_away=self.away, on_back=self.back, on_suspend=lambda: self.source.hold(True), on_resume=self.resumed,
            on_activate=lambda: self.notify(TITLE, "Mekatronik Agent is already running: its icon is in the tray"),
            on_mode=self.source.mode_seen)
        self.icon = QSystemTrayIcon()
        tray, problem = tray_icon()
        self.icon.setIcon(tray)
        self.osd = Osd(icon(APP))
        self.menu = QMenu()
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self.refresh()
        self.icon.show()
        trayicon.show_at_first_start(self.later)
        if problem:
            self.notify(TITLE, problem)
        self.watch_typing()

    def start(self):
        try:
            self.pipe = PipeService(self.source, quit=self.app.quit)
            self.pipe.start()
        except OSError as e:
            log.warning("the pipe for the CLI and the configuration program: %s", e)
            self.notify(TITLE, f"The configuration program and the command line cannot reach this agent: {e}")
        self.source.start()

    def close(self):
        self.window.watch_typing(False)
        if self.pipe:
            self.pipe.close()
        self.source.close()
        self.icon.hide()
        self.pool.shutdown(wait=False, cancel_futures=True)

    # --- what the core needs -----------------------------------------------------------------------
    def notify(self, title, text, kind=None):
        log.info("%s", text)
        if kind in STATE_KINDS:
            self.osd.show_text(title, text)
            return
        if self.toasts:
            try:
                self.toasts.show(title, text)
                return
            except OSError as e:
                log.warning("toast not shown: %s", e)
        self.icon.showMessage(title, text, self.icon.icon(), TOAST_MS)

    def background(self, fn, done):
        def finished(future):
            error = future.exception()
            self.bridge.post(done, None if error else future.result(), error)
        self.pool.submit(fn).add_done_callback(finished)

    def later(self, ms, fn):
        timer = QTimer()
        timer.setSingleShot(True)
        self.timers.add(timer)

        def fire():
            self.timers.discard(timer)
            fn()
        timer.timeout.connect(fire)
        timer.start(ms)

        def cancel():
            timer.stop()
            self.timers.discard(timer)
        return cancel

    # --- session -----------------------------------------------------------------------------------
    def away(self):
        log.info("this session left the console: keyboards given up")
        self.returning |= set(self.agent.keyboards)
        self.source.release()

    def back(self):
        log.info("this session has the console again")
        self.source.resume()

    def resumed(self):
        self.source.hold(False)
        self.agent.session_active()     # the keyboard may have lost power: its lights again

    def watch_typing(self):
        try:
            on = settings.get("agent", "mode_from_typing")
        except FileError as e:
            log.warning("%s", e)
            on = False
        self.window.watch_typing(on)

    # --- menu --------------------------------------------------------------------------------------
    def _activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:     # left click: the same menu
            self.menu.popup(QCursor.pos())

    def refresh(self):
        agent = self.agent
        ports = sorted(agent.keyboards)
        self.menu.clear()
        self.menu.addAction("Configure", self.configure)
        if self.unbound_nodes:
            self.menu.addAction("Set up the keyboard on this USB port…", self.repair)
        self.menu.addSeparator()
        if not ports:
            self.menu.addAction("No keyboard").setEnabled(False)
        for port in ports:
            if len(ports) > 1:
                self.menu.addAction(f"Keyboard on port {port}").setEnabled(False)
            for choices, current, label, choose in (
                    (PROFILES, agent.active.get(port), lambda s: f"Profile {s}", self.select),
                    (MODES, agent.modes.get(port), lambda m: f"{m.capitalize()} mode", self.set_mode)):
                group = QActionGroup(self.menu)
                for choice in choices:
                    action = QAction(label(choice), self.menu, checkable=True, checked=current == choice)
                    action.triggered.connect(lambda _=False, p=port, c=choice, f=choose: f(p, c))
                    group.addAction(action)
                    self.menu.addAction(action)
                self.menu.addSeparator()
        if not ports:
            self.menu.addSeparator()
        self.menu.addAction("Quit", self.app.quit)
        # Windows shows nothing but this text on hover: the program's name goes first
        states = [f"{'' if len(ports) == 1 else p + ': '}profile {agent.active.get(p, '?')}, "
                  f"{agent.modes.get(p, 'mode unknown')}" for p in ports] or ["no keyboard"]
        self.icon.setToolTip(f"{APP}: {states[0]}" if len(states) == 1 else "\n".join([APP, *states]))

    def configure(self):
        exe = Path(sys.executable)
        argv = ([str(exe.with_name("mekatronik-gui.exe"))] if getattr(sys, "frozen", False)
                else [str(exe), "-m", "mekatronik.gui"])
        try:
            subprocess.Popen(argv, close_fds=True)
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

    # --- driver ------------------------------------------------------------------------------------
    def unbound(self, nodes):
        self.unbound_nodes = nodes
        self.refresh()
        self.notify(TITLE, "The keyboard is on a USB port where Mekatronik is not set up yet: choose "
                           "\"Set up the keyboard on this USB port\" in the menu of this icon")

    def repair(self):
        def run():
            return windriver.run_elevated("driver", "--repair")

        def done(code, error):
            if error:
                self.notify(TITLE, f"Keyboard not set up: {error}")
                return
            self.unbound_nodes = []
            self.refresh()
            if code:
                self.notify(TITLE, f"Keyboard not set up: {windriver.failure(code)}")
            self.source.scan()
        self.background(run, done)


class Handler:
    def __init__(self, tray):
        self.tray = tray

    def added(self, keyboard):
        key = keyboard.port not in self.tray.returning
        self.tray.returning.discard(keyboard.port)
        self.tray.agent.added(keyboard, key=key)
        self.tray.refresh()
        if self.tray.pipe:
            self.tray.pipe.added(keyboard.port)

    def removed(self, port):
        self.tray.agent.removed(port)
        self.tray.refresh()
        if self.tray.pipe:
            self.tray.pipe.removed(port)

    def event(self, port, kind, value, slot=None):
        self.tray.agent.event(port, kind, value, slot)
        if self.tray.pipe:
            self.tray.pipe.event(port, kind, value, slot)

    def mode_known(self, port, mode):
        self.tray.agent.mode_known(port, mode)


def _logging(verbose):
    level = logging.INFO if verbose else logging.WARNING
    handlers = []
    base = os.environ.get("LOCALAPPDATA")
    if base:
        folder = Path(base) / "Mekatronik"
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(folder / "agent.log", maxBytes=1_000_000, backupCount=1,
                                                             encoding="utf-8"))
        # windowed (no console): what would go to stderr goes to the log; a hard crash to crash.log
        global _crash_file
        _crash_file = open(folder / "crash.log", "a", encoding="utf-8")
        faulthandler.enable(_crash_file)
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=level, format="%(asctime)s %(name)s: %(message)s", handlers=handlers)
    sys.excepthook = lambda kind, value, tb: log.critical("uncaught", exc_info=(kind, value, tb))
    threading.excepthook = lambda a: log.critical("uncaught in thread %s", a.thread and a.thread.name,
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


_crash_file = None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mekatronik-agent", description="Tray icon, notifications, media and launch "
                                                                        "keys of the MEKA G-Unit keyboard.")
    ap.add_argument("--verbose", action="store_true", help="log the events")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    ap.add_argument("--autostart", choices=("on", "off"), help="start at sign-in or not, then exit")
    ap.add_argument("--as-user", action="store_true", help=argparse.SUPPRESS)    # started again by itself, below
    args = ap.parse_args(argv)
    _logging(args.verbose)
    if args.autostart:
        autostart.enable(args.autostart == "on")
        return 0
    if elevation.system() or not elevation.desktop():
        log.error("not started: no user's desktop here")
        return 1
    if not args.as_user and elevation.elevated():
        # e.g. started by the installer, itself run from an administrator's console
        try:
            elevation.start_as_desktop_user(elevation.own_command("--as-user", *["--verbose"] * args.verbose))
        except OSError as e:
            log.error("not started with administrator rights, and not as the desktop's user: %s", e)
            return 1
        log.warning("started with administrator rights: started again without, as the desktop's user")
        return 0
    if not session.first_instance():
        session.activate_first()
        return 0
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP)
    if windriver.vendor_driver():
        log.error("%s", windriver.VENDOR_MESSAGE)
        QMessageBox.critical(None, TITLE, windriver.VENDOR_MESSAGE)
        return 1
    if not QSystemTrayIcon.isSystemTrayAvailable():
        log.warning("no system tray")
    tray = Tray(app)
    try:
        autostart.first_start()
    except OSError as e:
        log.warning("start at sign-in not set: %s", e)
    try:
        tray.start()
    except DeviceError as e:
        tray.notify(TITLE, str(e))
    # Ctrl+C in a console: quit as the menu does (Python sees the signal only when it runs: a timer wakes it)
    signal.signal(signal.SIGINT, lambda *args: app.quit())
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(200)
    code = app.exec()
    tray.close()
    return code
