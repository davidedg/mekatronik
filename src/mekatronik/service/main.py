"""mekatronikd: the system service that owns the keyboards (USB node and hidraw of interfaces 0 and 1)
and serves the CLI, the GUI and the agent on the D-Bus system bus.

    mekatronikd [--session] [--verbose] [--idle SECONDS]
"""
import argparse
import logging
import signal
import sys

from gi.repository import Gio, GLib

from mekatronik.service.auth import AllowAll, Authoriser
from mekatronik.service.server import Service
from mekatronik.transport import dbusapi as api
from mekatronik.transport.udev import UdevDevices

log = logging.getLogger("mekatronikd")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mekatronikd", description="Service of the MEKA G-Unit keyboard (D-Bus).")
    ap.add_argument("--session", action="store_true",
                    help="on the session bus, every caller allowed (development: needs the uaccess udev rule)")
    ap.add_argument("--verbose", action="store_true", help="log the requests sent to the keyboards")
    ap.add_argument("--idle", type=int, default=60, metavar="SECONDS",
                    help="exit after this long with no keyboard and no client (0: never; default 60)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s", stream=sys.stderr)

    loop = GLib.MainLoop()
    bus_type = Gio.BusType.SESSION if args.session else Gio.BusType.SYSTEM
    try:
        bus = Gio.bus_get_sync(bus_type)
    except GLib.Error as e:
        log.error("no D-Bus connection: %s", e.message)
        return 1
    authoriser = AllowAll() if args.session else Authoriser(bus, bus)
    service = Service(bus, authoriser, UdevDevices(args.verbose), args.idle, loop.quit)

    def lost(*_):
        log.error("the name %s is owned by another process (or not allowed): exiting", api.NAME)
        loop.quit()

    Gio.bus_own_name_on_connection(bus, api.NAME, Gio.BusNameOwnerFlags.NONE,
                                   lambda *_: log.info("serving %s", api.NAME), lost)
    for number in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, lambda *_: loop.quit() or False)
    loop.run()
    service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
