"""Characters <-> keys in a keyboard layout of the system, through libxkbcommon (ctypes).

Method of src/gui/hwtextxkb.cpp in ckb-next-ddg (https://github.com/davidedg/ckb-next-ddg,
GPL-2.0): for every key, press left Shift and/or right Alt in an xkb state and read the character
the key makes. A character is typed with the first form found, in this order: alone, Shift, AltGr
(right Alt), AltGr + Shift; keys of the main block before the keypad. So the form with the fewest
modifiers wins, and a layout whose right Alt is not AltGr has no third level. Dead keys make no character: what only a dead key makes is not typeable.
Keys are Linux input codes (an xkb keycode is the Linux code + 8).
"""
import ctypes
import re
from pathlib import Path

EVDEV_OFFSET = 8
KEY_LEFTSHIFT = 42
KEY_RIGHTALT = 100
KEY_DOWN = 1
LOG_LEVEL_CRITICAL = 10
FORMS = ((False, False), (True, False), (False, True), (True, True))  # (shift, altgr)
RULES = (Path("/usr/share/X11/xkb/rules/evdev.lst"), Path("/usr/share/xkeyboard-config-2/rules/evdev.lst"))


class LayoutError(Exception):
    pass


class _RuleNames(ctypes.Structure):
    _fields_ = [(name, ctypes.c_char_p) for name in ("rules", "model", "layout", "variant", "options")]


_lib = None


def _load():
    global _lib
    if _lib is None:
        try:
            lib = ctypes.CDLL("libxkbcommon.so.0")
        except OSError as e:
            raise LayoutError(f"libxkbcommon is needed for keyboard layouts: {e}") from None
        p, u32 = ctypes.c_void_p, ctypes.c_uint32
        for name, res, args in [
            ("xkb_context_new", p, [ctypes.c_int]),
            ("xkb_context_set_log_level", None, [p, ctypes.c_int]),
            ("xkb_keymap_new_from_names", p, [p, ctypes.POINTER(_RuleNames), ctypes.c_int]),
            ("xkb_keymap_min_keycode", u32, [p]),
            ("xkb_keymap_max_keycode", u32, [p]),
            ("xkb_state_new", p, [p]),
            ("xkb_state_update_key", ctypes.c_int, [p, u32, ctypes.c_int]),
            ("xkb_state_key_get_utf32", u32, [p, u32]),
            ("xkb_state_unref", None, [p]),
            ("xkb_keymap_unref", None, [p]),
            ("xkb_context_unref", None, [p]),
        ]:
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
        _lib = lib
    return _lib


def available():
    try:
        _load()
        return True
    except LayoutError:
        return False


def names(rules=None):
    """The layouts of the system and their variants: [(name, description)], e.g. ("it", "Italian"),
    ("de(nodeadkeys)", "German (no dead keys)"); [] when the list of xkeyboard-config is not found."""
    path = rules or next((p for p in RULES if p.is_file()), None)
    if path is None:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out, section = [], None
    for line in lines:
        if line.startswith("!"):
            section = line[1:].strip()
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        if section == "layout":
            out.append((parts[0], parts[1].strip()))
        elif section == "variant" and ":" in parts[1]:
            layout, description = parts[1].split(":", 1)
            out.append((f"{layout.strip()}({parts[0]})", description.strip()))
    return out


def is_keypad(code):
    return code == 55 or 71 <= code <= 83 or code in (96, 98, 117, 121)


def split_name(name):
    """'it' or 'de(nodeadkeys)' -> (layout, variant)."""
    m = re.fullmatch(r"\s*([\w-]+)\s*(?:\(\s*([\w-]+)\s*\))?\s*", name)
    if not m:
        raise LayoutError(f"bad layout name {name!r}, write e.g. 'it' or 'de(nodeadkeys)'")
    return m.group(1), m.group(2) or ""


class Layout:
    """A layout of the system, limited to the given Linux key codes (the keys the keyboard has)."""

    def __init__(self, name, codes):
        lib = _load()
        layout, variant = split_name(name)
        self.name = name
        self._ctx = lib.xkb_context_new(0)
        if not self._ctx:
            raise LayoutError("cannot create an xkb context")
        lib.xkb_context_set_log_level(self._ctx, LOG_LEVEL_CRITICAL)
        names = _RuleNames(b"evdev", b"pc105", layout.encode(), variant.encode(), b"")
        self._keymap = lib.xkb_keymap_new_from_names(self._ctx, ctypes.byref(names), 0)
        if not self._keymap:
            lib.xkb_context_unref(self._ctx)
            raise LayoutError(f"layout {name!r} not found in the system")
        lo, hi = lib.xkb_keymap_min_keycode(self._keymap), lib.xkb_keymap_max_keycode(self._keymap)
        codes = {c for c in codes if lo <= c + EVDEV_OFFSET <= hi and c not in (KEY_LEFTSHIFT, KEY_RIGHTALT)}
        self._table = {}
        for keypad in (False, True):
            for shift, altgr in FORMS:
                for code in sorted(c for c in codes if is_keypad(c) == keypad):
                    char = self.character(code, shift, altgr)
                    if char and char not in self._table:
                        self._table[char] = (code, shift, altgr)

    def __del__(self):
        lib = _lib
        if lib is not None and getattr(self, "_keymap", None):
            lib.xkb_keymap_unref(self._keymap)
            lib.xkb_context_unref(self._ctx)
            self._keymap = None

    def character(self, code, shift=False, altgr=False):
        """The character the key makes with these modifiers, '' if none; Enter gives '\\n'."""
        lib = _lib
        state = lib.xkb_state_new(self._keymap)
        if not state:
            return ""
        try:
            if altgr:
                lib.xkb_state_update_key(state, KEY_RIGHTALT + EVDEV_OFFSET, KEY_DOWN)
            if shift:
                lib.xkb_state_update_key(state, KEY_LEFTSHIFT + EVDEV_OFFSET, KEY_DOWN)
            c = lib.xkb_state_key_get_utf32(state, code + EVDEV_OFFSET)
        finally:
            lib.xkb_state_unref(state)
        if c == 0x0D:
            return "\n"
        if c == 0x09:
            return "\t"
        return "" if c < 0x20 or c == 0x7F else chr(c)

    def strokes(self, text):
        """Text -> ([(code, shift, altgr), ...], characters that cannot be typed, each once)."""
        out, missing = [], ""
        for char in text.replace("\r\n", "\n"):
            stroke = self._table.get(char)
            if stroke:
                out.append(stroke)
            elif char not in missing:
                missing += char
        return out, missing
