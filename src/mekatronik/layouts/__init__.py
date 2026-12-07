"""Text <-> keys through the keyboard layouts of the system: libxkbcommon on Linux (xkb.py), the layout
DLLs on Windows (windows.py), with the same rules (base.py).

Files name a layout by its xkb name ("it", "de(nodeadkeys)"), or a Windows layout with no xkb equivalent
by its KLID ("0000041A"): klids.py maps the two, so a profile written on one system works on the other.
"""
import sys

from mekatronik.layouts import klids
from mekatronik.layouts.base import FORMS, LayoutError, is_keypad  # noqa: F401

WINDOWS = sys.platform == "win32"

if WINDOWS:
    from mekatronik.layouts import windows as _backend
else:
    from mekatronik.layouts import xkb as _backend


def available():
    return _backend.available()


def load(name, codes):
    """The layout a file names, limited to the given Linux key codes; LayoutError."""
    if WINDOWS:
        return _backend.Layout(klids.to_klid(name), codes)
    return _backend.Layout(klids.to_xkb(name), codes)


def names():
    """[(name as files write it, description)]: on Windows the user's layouts first, then the others."""
    if not WINDOWS:
        return _backend.names()
    mine = _backend.user_klids()
    others = sorted((k for k in _backend.system_klids() if k not in mine), key=_backend.display_name)
    return [(klids.file_name(k), _backend.display_name(k)) for k in mine + others]


def system_layout():
    """The name of the layout the user types with on Windows; None on Linux (the GUI asks the desktop)."""
    return klids.file_name(_backend.active_klid()) if WINDOWS else None
