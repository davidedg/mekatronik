"""mekatronik-agent: tray icon, desktop notifications, launch keys, lights sent again.

The program of each system is chosen before it is imported: Linux's imports GLib, Windows' Qt."""
import sys


def run(argv=None):
    if sys.platform == "win32":
        from mekatronik.agent.win.main import main as program
    else:
        from mekatronik.agent.main import main as program
    return program(argv)
