"""mekatronik-gui: one window per desktop session."""
import argparse
import logging
import signal
import sys

from gi.repository import GLib
from PySide6.QtWidgets import QApplication, QMessageBox

from mekatronik import version
from mekatronik.gui import session
from mekatronik.gui.device import Devices
from mekatronik.gui.window import Window, app_icon
from mekatronik.transport import DeviceError
from mekatronik.transport import dbus as client

SIZE = (1200, 760)    # fits a 1366x768 screen with a panel


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mekatronik-gui", description="Configure the MEKA G-Unit keyboard.")
    ap.add_argument("--direct", action="store_true", help="without the service (development; refused while it runs)")
    ap.add_argument("--verbose", action="store_true", help="log what happens")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(name)s: %(message)s")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Mekatronik")
    app.setDesktopFileName("Mekatronik")
    app.setWindowIcon(app_icon())                  # every window, the dialogs too
    signal.signal(signal.SIGINT, signal.SIG_DFL)   # Ctrl+C in a terminal ends it
    try:
        connection = session.session_bus()
    except GLib.Error as e:
        print(f"mekatronik-gui: no D-Bus session bus: {e.message}", file=sys.stderr)
        return 1
    holder = {}
    instance = session.Instance(connection, lambda: holder["window"].activate() if "window" in holder else None)
    if not instance.own():
        session.activate_first(connection)
        print("mekatronik-gui: already running in this session: its window was raised", file=sys.stderr)
        return 0
    devices = Devices(args.direct)
    window = holder["window"] = Window(devices, connection, args.direct)
    if not args.direct and not client.available():
        window.problem = "The service mekatronikd is not available: is the package mekatronik-common installed?"
    try:
        devices.start()
    except DeviceError as e:
        window.problem = str(e)
    window.keyboards_changed()
    window.resize(*SIZE)
    window.show()
    if window.problem:
        QMessageBox.warning(window, "Mekatronik", window.problem)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
