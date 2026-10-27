"""Key names in profile files <-> HID usages and positions of the key matrix.

Names are the Linux input names (`leftctrl`, `kp0`, `102nd`), case-insensitive, `KEY_` optional,
plus `T1`-`T12` and raw HID usages (`0x64`). The name -> usage step is the kernel's own mapping
(keytable.py), so a name means the key that Linux reports under that name.

Some names stand for more than one usage (`backslash` = 31 and 32: the kernel reports both as
KEY_BACKSLASH). As a target (remap, macro event) such a name is the lowest of its usages that
the keyboard has; as a key to program it is every matrix position with one of its usages, so
the ISO key (32) and the ANSI key (31) get the same function. A raw usage is always one key.
A remap target can also be `none` (usage 00: the key types nothing).
"""
import re
from dataclasses import dataclass

from mekatronik.model.keytable import CODE_NAMES, USAGE_TO_CODE
from mekatronik.protocol.tables import DEFAULT_MATRIX, T_KEYS, is_dedicated_code

USED_POSITIONS = 0x90
NO_KEY = "none"  # remap target 00


class KeyNameError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class TKey:
    """T1-T12, the dedicated macro keys."""
    number: int

    def __str__(self):
        return f"T{self.number}"


@dataclass(frozen=True, order=True)
class StdKey:
    """A standard key: the matrix positions it stands for (more than one only for a shared name)."""
    positions: tuple[int, ...]

    def __str__(self):
        return key_name(self)


def _positions_by_usage():
    out = {}
    for pos in range(USED_POSITIONS):
        code = DEFAULT_MATRIX[pos]
        if code and not is_dedicated_code(code):
            out.setdefault(code, []).append(pos)
    return {code: tuple(p) for code, p in out.items()}


POSITIONS = _positions_by_usage()          # default code -> matrix positions
NAME_TO_USAGES = {}                         # name -> usages, ascending
for _usage, _code in sorted(USAGE_TO_CODE.items()):
    for _name in CODE_NAMES[_code]:
        NAME_TO_USAGES.setdefault(_name, []).append(_usage)
NAME_TO_USAGES = {n: tuple(u) for n, u in NAME_TO_USAGES.items()}

_T_RE = re.compile(r"t(\d+)")
_RAW_RE = re.compile(r"0x([0-9a-f]{1,2})")


def _normal(name):
    name = name.strip().lower()
    return name[4:] if name.startswith("key_") else name


def _raw(name):
    m = _RAW_RE.fullmatch(name)
    return int(m.group(1), 16) if m else None


def _usages(name, text):
    usages = NAME_TO_USAGES.get(name)
    if usages is None:
        raise KeyNameError(f"unknown key name {text!r}")
    return usages


def parse_key(text):
    """A key to program: TKey for T1-T12, StdKey for a key of the matrix."""
    name = _normal(text)
    m = _T_RE.fullmatch(name)
    if m:
        number = int(m.group(1))
        if 1 <= number <= T_KEYS:
            return TKey(number)
        if number <= 20:
            raise KeyNameError(f"{text!r}: T13-T20 are assigned by the tool, name the key itself")
        raise KeyNameError(f"unknown key name {text!r}")
    raw = _raw(name)
    usages = (raw,) if raw is not None else _usages(name, text)
    if raw is not None and is_dedicated_code(raw):
        raise KeyNameError(f"{text!r} is a dedicated key, it cannot be changed")
    positions = tuple(sorted(p for u in usages for p in POSITIONS.get(u, ())))
    if not positions:
        raise KeyNameError(f"the keyboard has no key {text!r}")
    return StdKey(positions)


def parse_target(text):
    """A key code to type (remap target, macro event): its HID usage."""
    name = _normal(text)
    if _T_RE.fullmatch(name) and name not in NAME_TO_USAGES:
        raise KeyNameError(f"{text!r} is a macro key, not a key code")
    raw = _raw(name)
    if raw is not None:
        return raw
    usages = _usages(name, text)
    on_keyboard = [u for u in usages if u in POSITIONS]
    return (on_keyboard or usages)[0]


def parse_remap_target(text):
    """What a remapped key types: a key code, or 00 for `none`."""
    return 0 if _normal(text) == NO_KEY else parse_target(text)


def remap_target_name(usage):
    return NO_KEY if usage == 0 else usage_name(usage)


def usage_name(usage):
    """Canonical name of a usage, or `0x..` when no name gives back exactly this usage."""
    code = USAGE_TO_CODE.get(usage)
    if code is not None:
        name = CODE_NAMES[code][0]
        if parse_target(name) == usage:
            return name
    return f"0x{usage:02x}"


def key_name(key):
    if isinstance(key, TKey):
        return str(key)
    codes = sorted({DEFAULT_MATRIX[p] for p in key.positions})
    name = usage_name(codes[0])
    if not name.startswith("0x") and parse_key(name) == key:
        return name
    if len(codes) == 1 and POSITIONS.get(codes[0]) == key.positions:
        return f"0x{codes[0]:02x}"
    raise KeyNameError(f"no name for matrix positions {key.positions}")


def key_of_position(position):
    """The StdKey a file would name for this position (all positions of its shared name)."""
    code = DEFAULT_MATRIX[position]
    for name in CODE_NAMES.get(USAGE_TO_CODE.get(code), ()):
        key = parse_key(name)
        if position in key.positions:
            return key
    return StdKey((position,))
