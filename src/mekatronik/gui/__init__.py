"""mekatronik-gui: the configuration program (PySide6). It talks to the keyboard through the service on
Linux, the agent on Windows (or directly with --direct, for development) and changes the user's files
in place.

The program of each system is chosen before it is imported: Linux's imports GLib."""
import sys


def run(argv=None):
    if sys.platform == "win32":
        from mekatronik.gui.winmain import main as program
    else:
        from mekatronik.gui.main import main as program
    return program(argv)
