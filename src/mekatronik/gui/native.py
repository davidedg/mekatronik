"""The parts of the GUI that differ between systems, chosen before they are imported: session (the
desktop session: single window, the agent, start at login, layout) is GLib's on Linux, Qt's and the
registry's on Windows (winsession.py)."""
import sys

WINDOWS = sys.platform == "win32"

if WINDOWS:
    from mekatronik.gui import winsession as session  # noqa: F401
else:
    from mekatronik.gui import session  # noqa: F401
