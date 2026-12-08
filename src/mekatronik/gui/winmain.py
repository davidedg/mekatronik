"""mekatronik-gui on Windows: one window per user, the keyboards through the agent (its pipe), or
directly with --direct (development; refused while the agent runs). A keyboard on a USB port where
WinUSB was never set up shows a banner whose button sets it up (UAC prompt: mekatronik driver --repair):
at once, or after UNBOUND_WAIT_S of "setting it up" when the installer's bind task is there.
"""
import argparse
import logging
import signal
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from mekatronik import version
from mekatronik.gui import winsession as session
from mekatronik.gui.device import Devices
from mekatronik.gui.window import Window, app_icon
from mekatronik.transport import DeviceError, pipeclient, windriver

SIZE = (1200, 760)
DRIVER_CHECK_MS = 1000       # one check takes under a millisecond; the bind task may be done in 5 s
UNBOUND_WAIT_S = 15          # the optional task of new ports took 2 s when tried; slack for a busy machine


class DriverWatch:
    """The banner while a keyboard has stayed without WinUSB for UNBOUND_WAIT_S."""

    def __init__(self, window, devices):
        self.window, self.devices = window, devices
        self.since = {}
        window.repair = self.repair
        self.timer = QTimer()
        self.timer.timeout.connect(self.check)
        self.timer.start(DRIVER_CHECK_MS)
        self.check()

    def check(self):
        try:
            unbound = [n for n in windriver.nodes() if n.present and not n.bound]
        except (OSError, DeviceError) as e:
            logging.getLogger("mekatronik").info("drivers not read: %s", e)
            return
        now = time.monotonic()
        self.since = {n.instance: self.since.get(n.instance, now) for n in unbound}
        wait = UNBOUND_WAIT_S if unbound and windriver.binds_new_ports() else 0
        if not unbound:
            state = None
        elif any(now - t >= wait for t in self.since.values()):
            state = "unbound"
        else:
            state = "waiting"
        self.window.show_driver(state)

    def repair(self):
        def run():
            return windriver.run_elevated("driver", "--repair")

        def done(code, error):
            if error:
                QMessageBox.warning(self.window, "Mekatronik", f"The keyboard was not set up: {error}")
            elif code:
                QMessageBox.warning(self.window, "Mekatronik",
                                    f"The keyboard was not set up: {windriver.failure(code)}")
            self.since = {}
            self.check()
            scan = getattr(self.devices.source, "scan", None)
            if scan:
                scan()
        self.devices.background(run, done)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mekatronik-gui", description="Configure the MEKA G-Unit keyboard.")
    ap.add_argument("--direct", action="store_true", help="without the agent (development; refused while it runs)")
    ap.add_argument("--verbose", action="store_true", help="log what happens")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(name)s: %(message)s")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Mekatronik")
    app.setWindowIcon(app_icon())
    holder = {}
    instance = session.Instance(lambda: holder["window"].activate() if "window" in holder else None)
    if not instance.own():
        session.activate_first()
        print("mekatronik-gui: already running: its window was raised", file=sys.stderr)
        return 0
    if windriver.vendor_driver():
        QMessageBox.critical(None, "Mekatronik", windriver.VENDOR_MESSAGE)
        return 1
    if args.direct and pipeclient.running():
        QMessageBox.warning(None, "Mekatronik", "Mekatronik Agent is running: quit it first (its tray menu), "
                                                "or start the configuration program without --direct.")
        return 2
    devices = Devices(args.direct)
    window = holder["window"] = Window(devices, None, args.direct)
    try:
        devices.start()
    except DeviceError as e:
        window.problem = str(e)
    holder["drivers"] = DriverWatch(window, devices)
    window.keyboards_changed()
    window.resize(*SIZE)
    window.show()
    if window.problem:
        QMessageBox.warning(window, "Mekatronik", window.problem)
    # Ctrl+C in a console: Python sees the signal only when it runs (a timer wakes it)
    signal.signal(signal.SIGINT, lambda *a: app.quit())
    wake = QTimer()
    wake.timeout.connect(lambda: None)
    wake.start(200)
    code = app.exec()
    instance.close()
    return code
