"""The MEKA G-Unit as drawn: every key with its place in key units (Italian ISO, the unit the program was
made with), its name in profile files (None for the keys the firmware keeps: mode, profiles, media,
volume, backlight, logo), and its legend; the legends of the main block come from a keyboard layout.

T1-T12 in two columns on the left; a strip of small keys on top (mode from the middle of T7 to Esc, P1
over Esc, media from Pause to between Vol- and Mute), volume and backlight over the keypad.
"""
from dataclasses import dataclass

from mekatronik.model.keys import NAME_TO_USAGES
from mekatronik.model.keytable import USAGE_TO_CODE

T, STD, FIXED, LOGO = "t", "std", "fixed", "logo"
LIGHT_ZONES = {"wasd": ("w", "a", "s", "d", "leftshift", "leftctrl", "space"),
               "arrows": ("up", "left", "down", "right"),
               "keypad": ("kp8", "kp4", "kp2", "kp6"),
               "logo": ("logo",)}


@dataclass(frozen=True)
class Key:
    id: str              # the name in profile files (T1, leftctrl, ...) or, for a fixed key, a name of ours
    legend: str          # "" when the layout gives it
    x: float
    y: float
    w: float = 1.0
    h: float = 1.0
    kind: str = STD
    iso_enter: bool = False

    @property
    def programmable(self):
        return self.kind in (T, STD)


def _keys():
    keys = []

    def add(id, legend, x, y, w=1.0, h=1.0, kind=STD, iso_enter=False):
        keys.append(Key(id, legend, x, y, w, h, kind, iso_enter))

    for i, y in enumerate((0.85, 1.85, 3.05, 4.05, 5.25, 6.25)):
        add(f"T{i + 1}", f"T{i + 1}", 0, y, kind=T)
        add(f"T{i + 7}", f"T{i + 7}", 1.1, y, kind=T)
    x0 = 2.5
    nx, kx = x0 + 15.25, x0 + 18.5
    add("mode", "Game", 1.5, 0, 0.9, 0.55, FIXED)
    for i in range(3):
        add(f"p{i + 1}", f"P{i + 1}", x0 + i, 0, 0.9, 0.55, FIXED)
    add("logo", "Tt", x0 + 9.2, -0.05, 1.6, 0.65, LOGO)
    prev, stop = nx + 2, kx + 2 - 0.45
    for i, name in enumerate(("Prev", "Play", "Next", "Stop")):
        add(name.lower(), name, prev + i * (stop - prev) / 3, 0, 0.9, 0.55, FIXED)
    y = 0.85
    add("esc", "Esc", x0, y)
    for i in range(12):
        add(f"f{i + 1}", f"F{i + 1}", x0 + 2 + i + (i // 4) * 0.5, y)
    for i, (id, name) in enumerate((("sysrq", "PrtSc"), ("scrolllock", "ScrLk"), ("pause", "Pause"))):
        add(id, name, nx + i, y)
    for i, name in enumerate(("Vol+", "Vol−", "Mute", "Light")):
        add(f"media{i}", name, kx + i, y, kind=FIXED)
    letters = [(c, "", 1.0) for c in "qwertyuiop"], [(c, "", 1.0) for c in "asdfghjkl"], [(c, "", 1.0) for c in "zxcvbnm"]
    rows = [
        [("grave", "", 1.0), *((str(n), "", 1.0) for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0)), ("minus", "", 1.0),
         ("equal", "", 1.0), ("backspace", "Backspace", 2.0)],
        [("tab", "Tab", 1.5), *letters[0], ("leftbrace", "", 1.0), ("rightbrace", "", 1.0)],
        [("capslock", "Caps Lock", 1.75), *letters[1], ("semicolon", "", 1.0), ("apostrophe", "", 1.0),
         ("backslash", "", 1.0)],
        [("leftshift", "Shift", 1.25), ("102nd", "", 1.0), *letters[2], ("comma", "", 1.0), ("dot", "", 1.0),
         ("slash", "", 1.0), ("rightshift", "Shift", 2.75)],
        # no right Win on the Italian unit; the space from C to just past the start of "."; AltGr ends
        # under "-"; Menu square, the two Ctrl equal
        [("leftctrl", "Ctrl", 1.75), ("leftmeta", "Win", 1.25), ("leftalt", "Alt", 1.25), ("space", "Space", 6.25),
         ("rightalt", "AltGr", 1.75), ("compose", "Menu", 1.0), ("rightctrl", "Ctrl", 1.75)],
    ]
    for r, items in enumerate(rows):
        x, y = x0, 2.25 + r
        for id, legend, w in items:
            add(id, legend, x, y, w)
            x += w
    add("enter", "Enter", x0 + 13.5, 3.25, iso_enter=True)
    for i, (id, name) in enumerate((("insert", "Ins"), ("home", "Home"), ("pageup", "PgUp"))):
        add(id, name, nx + i, 2.25)
    for i, (id, name) in enumerate((("delete", "Del"), ("end", "End"), ("pagedown", "PgDn"))):
        add(id, name, nx + i, 3.25)
    add("up", "↑", nx + 1, 5.25)
    for i, (id, name) in enumerate((("left", "←"), ("down", "↓"), ("right", "→"))):
        add(id, name, nx + i, 6.25)
    for i, (id, name) in enumerate((("numlock", "Num"), ("kpslash", "/"), ("kpasterisk", "*"), ("kpminus", "-"))):
        add(id, name, kx + i, 2.25)
    for r, names in enumerate(("789", "456", "123")):
        for i, name in enumerate(names):
            add(f"kp{name}", name, kx + i, 3.25 + r)
    add("kpplus", "+", kx + 3, 3.25, h=2)
    add("kpenter", "Enter", kx + 3, 5.25, h=2)
    add("kp0", "0", kx, 6.25, w=2)
    add("kpdot", ".", kx + 2, 6.25)
    return tuple(keys)


KEYS = _keys()
BY_ID = {key.id: key for key in KEYS}
TOP = min(k.y for k in KEYS)
WIDTH = max(k.x + k.w for k in KEYS)
HEIGHT = max(k.y + k.h for k in KEYS) - TOP


def code(key):
    """The Linux key code of a key of the main block, or None."""
    usages = NAME_TO_USAGES.get(key.id)
    return USAGE_TO_CODE.get(usages[0]) if usages else None


def legends(layout):
    """{key id: legend} of the keys whose legend the layout gives (layout: a layout of layouts.load(), or None
    for the US legends). Letters upper case; other characters as the layout makes them (è stays è)."""
    out = {}
    for key in KEYS:
        if key.legend:
            continue
        char = layout.character(code(key)) if layout is not None and code(key) is not None else ""
        if not char.strip():
            char = US.get(key.id, key.id)
        out[key.id] = char.upper() if char.isascii() and char.isalpha() else char
    return out


US = {"grave": "`", "minus": "-", "equal": "=", "leftbrace": "[", "rightbrace": "]", "semicolon": ";",
      "apostrophe": "'", "backslash": "\\", "102nd": "<", "comma": ",", "dot": ".", "slash": "/",
      **{c: c.upper() for c in "abcdefghijklmnopqrstuvwxyz"}, **{str(n): str(n) for n in range(10)}}
