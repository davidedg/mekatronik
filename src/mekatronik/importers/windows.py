"""Import of the Windows vendor software's files (a copy of %APPDATA%\\Thermaltake\\MEKA, protocol docs:
formats/vendor-files.md): Profile0.prof to Profile2.prof -> profiles for slots 1 to 3, with notes on
what was translated or could not be carried over. Config.config gives the lights of the set and notes
(active profile, mode); the macro library only a note.

Key codes: a recorded macro event holds the Windows virtual key of the key, as the key of a US
keyboard. A table of LAYOUTS turns it into the key that was pressed: "us" (the vendor table, the
comma as the comma key: Windows wrote 85, the keypad comma), "it" (observed on an Italian keyboard).
Code 00 is no key (ISO <, Menu, keypad 5 without Num Lock): Windows wrote 66, which Linux reports as
KEY_POWER, so the event is dropped. Keys picked on the software's drawing (remaps, single keys,
T13-T20) are US keys whatever the layout, with codes of their own for keypad Enter (74) and Menu
(00); the software places a remap by the number of its section, the key's number on the drawing.
Windows records AltGr as left Ctrl + right Alt; on Linux that is a shortcut, so the left Ctrl of
those pairs is dropped (fix_altgr).
"""
import configparser
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from mekatronik.model import lights
from mekatronik.model.keys import KeyNameError, TKey, key_name, parse_key, usage_name
from mekatronik.model.profile import (REPEAT_HOLD, REPEAT_ONCE, REPEAT_TOGGLE, Delay, Launch, Macro, MacroRef,
                                      Press, Profile, Release, SingleKey)
from mekatronik.model.validate import GAME_MODE_LAST_USAGE, MODIFIERS
from mekatronik.protocol import tables as tb

ENCODING = "cp1252"  # the files are ANSI
PROFILE_FILES = ("Profile0.prof", "Profile1.prof", "Profile2.prof")
CONFIG_FILE = "Config.config"
LIBRARY_DIR = "Macro Setting"

# vendor code -> HID usage the Windows software wrote (formats/vendor-files.md, 102 codes)
WRITTEN = {
    0x00: 0x66, 0x10: 0x35, 0x11: 0x1e, 0x12: 0x14, 0x13: 0x2b, 0x14: 0x04, 0x15: 0x29, 0x16: 0x1d, 0x18: 0x3a,
    0x19: 0x1f, 0x1A: 0x1a, 0x1B: 0x39, 0x1C: 0x16, 0x1E: 0x1b, 0x20: 0x3b, 0x21: 0x20, 0x22: 0x08, 0x23: 0x3c,
    0x24: 0x07, 0x25: 0x3d, 0x26: 0x06, 0x28: 0x22, 0x29: 0x21, 0x2A: 0x15, 0x2B: 0x17, 0x2C: 0x09, 0x2D: 0x0a,
    0x2E: 0x19, 0x2F: 0x05, 0x30: 0x23, 0x31: 0x24, 0x32: 0x18, 0x33: 0x1c, 0x34: 0x0d, 0x35: 0x0b, 0x36: 0x10,
    0x37: 0x11, 0x38: 0x2e, 0x39: 0x25, 0x3A: 0x0c, 0x3B: 0x30, 0x3C: 0x0e, 0x3D: 0x3f, 0x3E: 0x85, 0x40: 0x41,
    0x41: 0x26, 0x42: 0x12, 0x43: 0x40, 0x44: 0x0f, 0x46: 0x37, 0x48: 0x2d, 0x49: 0x27, 0x4A: 0x13, 0x4B: 0x2f,
    0x4C: 0x33, 0x4D: 0x34, 0x4F: 0x38, 0x50: 0x42, 0x51: 0x43, 0x53: 0x2a, 0x54: 0x31, 0x55: 0x3e, 0x56: 0x28,
    0x57: 0x2c, 0x58: 0x49, 0x59: 0x45, 0x5A: 0x60, 0x5B: 0x5d, 0x5C: 0x5a, 0x5D: 0x62, 0x5E: 0x54, 0x5F: 0x4f,
    0x60: 0x4c, 0x61: 0x44, 0x62: 0x5f, 0x63: 0x5c, 0x64: 0x59, 0x66: 0x53, 0x67: 0x51, 0x68: 0x4b, 0x69: 0x4e,
    0x6A: 0x61, 0x6B: 0x5e, 0x6C: 0x5b, 0x6D: 0x63, 0x6E: 0x55, 0x6F: 0x56, 0x70: 0x4a, 0x71: 0x4d, 0x72: 0x57,
    0x75: 0x52, 0x76: 0x48, 0x77: 0x50, 0x79: 0x47, 0x7A: 0x46, 0x7D: 0xe2, 0x7F: 0xe6, 0x83: 0xe1, 0x86: 0xe5,
    0x88: 0xe0, 0x8E: 0xe4, 0x9C: 0xe3,
}
NO_KEY = 0x00
US = {code: usage for code, usage in WRITTEN.items() if code != NO_KEY} | {0x3E: 0x36}
# the key the keyboard sent while recording, Windows layout Italian (formats/vendor-files.md: \ ' ì è + ò à ù , . -)
IT = US | {0x10: 0x33, 0x38: 0x30, 0x3B: 0x2e, 0x48: 0x38, 0x4B: 0x2d, 0x4C: 0x2f, 0x4F: 0x32, 0x54: 0x35}
LAYOUTS = {"us": US, "it": IT}
# the punctuation keys, whose virtual key depends on the Windows layout
OEM_CODES = frozenset({0x10, 0x38, 0x3B, 0x3E, 0x46, 0x48, 0x4B, 0x4C, 0x4D, 0x4F, 0x54})

# vendor codes of the keys picked on the drawing (keypad Enter: a recorded one is stored as Enter)
DRAWN = US | {0x74: 0x58}

# The keys of the software's drawing (US, 104 keys) by number, row by row: Mappinkey of T13-T20,
# and the number of a remap section. Seen: F11 11, F12 12 (Mappinkey); Scroll Lock 14, Pause 15,
# Insert 30, Tab 37, Q 38, keypad + 57, Caps Lock 58, Enter 70, keypad 6 73, Up 86, keypad Enter 90,
# Space 94, Menu 97, keypad 0 102 (remaps).
DRAWING = bytes.fromhex(
    "29 3a 3b 3c 3d 3e 3f 40 41 42 43 44 45 46 47 48"
    " 35 1e 1f 20 21 22 23 24 25 26 27 2d 2e 2a 49 4a 4b 53 54 55 56"
    " 2b 14 1a 08 15 17 1c 18 0c 12 13 2f 30 31 4c 4d 4e 5f 60 61 57"
    " 39 04 16 07 09 0a 0b 0d 0e 0f 33 34 28 5c 5d 5e"
    " e1 1d 1b 06 19 05 11 10 36 37 38 e5 52 59 5a 5b 58"
    " e0 e3 e2 2c e6 e7 65 e4 50 51 4f 62 63")

ISS_CODES = {0: 0xE1, 1: 0xE0, 2: 0xE2}  # PREKEY / NEXTKEY: Shift, Ctrl, Alt
ISS_NONE = 255
FUN_NONE, FUN_SINGLE_KEY, FUN_LAUNCH, FUN_MACRO = 0, 16, 17, 32
REPEATS = {1: REPEAT_ONCE, 2: REPEAT_HOLD, 3: REPEAT_TOGGLE}
REPEAT_TIMES = 4
MAPPINKEY_NONE = 255
ITEM_DELAY, ITEM_ACTION = 0xFF, 0xEE
LEFTCTRL, LEFTALT, RIGHTCTRL, RIGHTALT = 0xE0, 0xE2, 0xE4, 0xE6
CTRLS, ALTS = (LEFTCTRL, RIGHTCTRL), (LEFTALT, RIGHTALT)


class VendorFileError(Exception):
    """The directory cannot be imported at all."""


@dataclass
class ImportedProfile:
    slot: int
    profile: Profile
    notes: list = field(default_factory=list)


@dataclass
class WindowsImport:
    profiles: list = field(default_factory=list)  # ImportedProfile for slots 1-3
    notes: list = field(default_factory=list)     # about the whole directory
    lights: dict | None = None                    # zone 0-3 -> light, for the set


def _find(directory, name):
    """A file of the directory, whatever the case of its name (copied from Windows)."""
    for path in directory.iterdir():
        if path.name.lower() == name.lower():
            return path
    return None


def read_ini(path):
    ini = configparser.RawConfigParser(strict=False, delimiters=("=",), comment_prefixes=(";",))
    ini.read_string(path.read_bytes().decode(ENCODING, errors="replace"), str(path))
    return ini


def _int(section, option, default=0):
    try:
        return int(section.get(option, default))
    except ValueError:
        return default


def drawing_key(number):
    """The standard key of number n on the software's drawing, None if the keyboard has none."""
    return drawing_usage_key(DRAWING[number]) if 0 <= number < len(DRAWING) else None


def drawing_usage_key(usage):
    try:
        return parse_key(usage_name(usage))
    except KeyNameError:
        return None


def fix_altgr(events):
    """Left Ctrl + right Alt as Windows records AltGr -> right Alt. -> (events, presses, releases dropped).
    A left Ctrl press right before (0 ms) a right Alt press is dropped, and so is a left Ctrl
    release right before a right Alt release unless a kept press holds left Ctrl."""
    out, held, presses, releases, i = [], 0, 0, 0, 0
    while i < len(events):
        ev = events[i]
        if ev in (Press(LEFTCTRL), Release(LEFTCTRL)):
            down = isinstance(ev, Press)
            j = i + 1 + (i + 1 < len(events) and events[i + 1] == Delay(0))
            partner = Press(RIGHTALT) if down else Release(RIGHTALT)
            if j < len(events) and events[j] == partner and (down or held == 0):
                presses += down
                releases += not down
                i = j
                continue
            held = held + 1 if down else max(held - 1, 0)
        out.append(ev)
        i += 1
    return out, presses, releases


def merge_delays(events):
    """Adjacent delays (left by dropped events) -> one, as the encoder writes them."""
    out = []
    for ev in events:
        if isinstance(ev, Delay) and out and isinstance(out[-1], Delay):
            out[-1] = Delay(out[-1].ms + ev.ms)
        else:
            out.append(ev)
    return out


def ctrl_alt_presses(events):
    """Keys pressed while a Ctrl and an Alt are held (AltGr on Windows, a shortcut on Linux)."""
    held, found = set(), []
    for ev in events:
        if isinstance(ev, Press):
            if ev.usage not in MODIFIERS and held & set(CTRLS) and held & set(ALTS):
                found.append(ev.usage)
            held.add(ev.usage)
        elif isinstance(ev, Release):
            held.discard(ev.usage)
    return found


def macro_events(section, table, altgr=True):
    """A [MACROGn] section -> (events, notes)."""
    notes, lost = [], Counter()
    try:
        data = bytes.fromhex(section.get("macro", "").strip())
    except ValueError:
        return [], ["its items are not hexadecimal"]
    count = min(_int(section, "macrolength"), len(data) // 2)
    events, oem, unknown = [], set(), set()
    for i in range(count):
        code, arg = data[2 * i], data[2 * i + 1]
        if code == ITEM_DELAY:
            events.append(Delay(arg * tb.DELAY_UNIT_MS))
        elif code == ITEM_ACTION:
            lost["action"] += 1
        elif arg not in (0, 1):
            lost["state"] += 1
        elif code == NO_KEY and code not in table:
            lost["no_key"] += 1
        elif code not in table:
            unknown.add(code)
            lost["unknown"] += 1
        else:
            if code in OEM_CODES:
                oem.add(code)
            events.append(Press(table[code]) if arg else Release(table[code]))
    if lost["no_key"]:
        notes.append(f"events of a key Windows did not name dropped: {lost['no_key']} (code 00: the ISO key <, "
                     f"Menu or keypad 5 without Num Lock; Windows wrote 66, which Linux reads as the Power key)")
    if lost["unknown"]:
        codes = " ".join(f"{c:02x}" for c in sorted(unknown))
        notes.append(f"events of unknown key codes dropped: {lost['unknown']} ({codes})")
    if lost["action"]:
        notes.append(f"predefined actions dropped: {lost['action']}")
    if lost["state"]:
        notes.append(f"items neither press nor release dropped: {lost['state']}")
    if oem and table is US:
        keys = " ".join(usage_name(table[c]) for c in sorted(oem, key=table.get))
        notes.append(f"punctuation keys read as on a US layout ({keys}): if recorded on another Windows "
                     f"layout, import again with --layout")
    if altgr:
        events, presses, releases = fix_altgr(events)
        if presses or releases:
            notes.append(f"AltGr recorded by Windows as leftctrl + rightalt: leftctrl dropped "
                         f"(presses: {presses}, releases: {releases})")
    events = merge_delays(events)
    chords = ctrl_alt_presses(events)
    if chords:
        keys = " ".join(dict.fromkeys(usage_name(u) for u in chords))
        notes.append(f"keys pressed with Ctrl + Alt held: {len(chords)} ({keys}); Windows types them as with "
                     f"AltGr, on Linux Ctrl + Alt is a shortcut")
    return events, notes


def _add_macro(profile, name, events):
    """Name the macro: the same name and events -> the same macro, other events -> name-2, ..."""
    base, n = name, 1
    while name in profile.macros and profile.macros[name].events != events:
        n += 1
        name = f"{base}-{n}"
    profile.macros.setdefault(name, Macro(events))
    return name


def import_profile(ini, slot, name, table=US, altgr=True):
    """The sections of ProfileN.prof -> ImportedProfile for slot N + 1."""
    profile, notes = Profile(name), []
    sections = {s.upper(): ini[s] for s in ini.sections()}

    alternate = sections.get("ALTERNATE_PROFILE", {})
    others = [s for s in (1, 2, 3) if s != slot]  # PREKEY: the lower of the other slots, NEXTKEY: the higher
    for option, target in zip(("prekey", "nextkey"), others):
        code = _int(alternate, option, ISS_NONE)
        if code == ISS_NONE:
            continue
        modifier = ISS_CODES.get(code)
        if modifier is None:
            notes.append(f"Instant Shift to slot {target}: unknown modifier {code}, dropped")
        elif modifier in profile.iss:
            notes.append(f"Instant Shift: {usage_name(modifier)} given for both other slots, "
                         f"slot {target} dropped")
        else:
            profile.iss[modifier] = target

    remaps, read = {}, {}
    for number in range(tb.ENTRIES):
        button = sections.get(f"BUTTONCONFIG{number}")
        if button is None:
            continue
        function = _int(button, "funid", FUN_NONE)
        if function == FUN_NONE:
            continue
        label = f"T{number + 1}"
        if number < tb.T_KEYS:
            key = TKey(number + 1)
        else:
            mapping = _int(button, "mappinkey", MAPPINKEY_NONE)
            if mapping == MAPPINKEY_NONE:
                notes.append(f"{label}: no key chosen for it (Windows wrote a function that nothing plays), dropped")
                continue
            key = drawing_key(mapping)
            if key is None:
                notes.append(f"{label}: key number {mapping} of the Windows drawing, not on this keyboard, dropped")
                continue
            label = f"{label} ({key_name(key)})"
            if key in profile.keys or key in remaps:
                notes.append(f"{label}: the key has another function already, dropped")
                continue

        if function == FUN_MACRO:
            macro = sections.get(f"MACROG{number}", {})
            macro_name = str(macro.get("macroname", "")).strip() or key_name(key).lower()
            source = (macro_name, macro.get("macro", ""), macro.get("macrolength", ""))
            if source not in read:  # keys with the same macro: its notes once
                read[source] = macro_events(macro, table, altgr)
                notes += [f"macro {macro_name!r}: {n}" for n in read[source][1]]
            events = read[source][0]
            if not any(not isinstance(ev, Delay) for ev in events):
                notes.append(f"{label}: macro {macro_name!r} has no key events left, dropped")
                continue
            option = _int(macro, "repeatoption", 1)
            repeat = REPEATS.get(option)
            if option == REPEAT_TIMES:
                times = _int(macro, "repeattimes")
                repeat = REPEAT_ONCE if times == 1 else times if 1 <= times <= 255 else None
                if repeat is None:
                    notes.append(f"{label}: repeat {times} times, need 1-255: played once")
                    repeat = REPEAT_ONCE
            elif repeat is None:
                notes.append(f"{label}: unknown repeat option {option}: played once")
                repeat = REPEAT_ONCE
            profile.keys[key] = MacroRef(_add_macro(profile, macro_name, events), repeat)
        elif function == FUN_SINGLE_KEY:
            code = _int(button, "singlekey")
            usage = DRAWN.get(code)
            if usage is None:
                why = "no key chosen (Windows wrote 66, the Power key on Linux)" if code == NO_KEY else \
                    f"unknown key code {code:02x}"
                notes.append(f"{label}: single key with {why}, dropped")
            elif isinstance(key, TKey):
                profile.keys[key] = SingleKey(usage)
            elif usage > GAME_MODE_LAST_USAGE and usage not in MODIFIERS:
                notes.append(f"{label}: single key {usage_name(usage)} on a standard key, which works only "
                             f"as a remap, and remaps above 6f do not work: dropped")
            else:
                remaps[key] = usage
                notes.append(f"{label}: single key {usage_name(usage)} on a standard key, made a remap")
        elif function == FUN_LAUNCH:
            path = str(button.get("app path", "")).strip()
            if not path:
                notes.append(f"{label}: launch without a program, dropped")
                continue
            profile.keys[key] = Launch(path)
            notes.append(f"{label}: launches the Windows program {path}: change it to a Linux command")
        else:
            notes.append(f"{label}: unknown function {function}, dropped")

    for section_name, section in sections.items():
        if not section_name.startswith("MAXTRIXSWAPKEY") or _int(section, "ischanged") != 1:
            continue
        number, target = section_name[14:], DRAWN.get(_int(section, "asskey"))
        if number.isdigit() and int(number) < len(DRAWING):
            key = drawing_key(int(number))
        else:  # not seen: the key by its code
            current = DRAWN.get(_int(section, "curkey"))
            key = drawing_usage_key(current) if current is not None else None
        if key is None or target is None:
            notes.append(f"remap {number}: unknown key codes {_int(section, 'curkey')} -> "
                         f"{_int(section, 'asskey')}, dropped")
            continue
        where = f"remap {key_name(key)} -> {usage_name(target)}"
        if key in profile.keys:
            notes.append(f"{where}: the key has a function, dropped")
        elif target > GAME_MODE_LAST_USAGE and target not in MODIFIERS:
            notes.append(f"{where}: remaps above 6f do not work, dropped")
        else:
            if key in remaps and remaps[key] != target:
                notes.append(f"{where}: replaces {usage_name(remaps[key])}")
            remaps[key] = target
    profile.remaps = remaps
    return ImportedProfile(slot, profile, notes)


LIGHT_OPTIONS = ("wasdlight", "directlight", "numberlight", "tt")  # zones 0-3, 1 = on


def _lights(light):
    """[LIGHTOPTION] -> (lights or None, note). LIGHTSTYLE 0 is Pulse, 1-4 the levels I-IV, which its
    Light Option page sends as 0-3 (level I is dark); the logo is on (pulse) or off."""
    style = _int(light, "lightstyle", -1)
    if style not in range(5):
        known = f"LIGHTSTYLE {light['lightstyle']!r} not known" if "lightstyle" in light else "no LIGHTSTYLE"
        return None, f"lights on Windows: {known}, not imported"
    on = lights.PULSE if style == 0 else style - 1
    zones = tuple((on if zone < 3 else lights.PULSE) if _int(light, option) else lights.OFF
                  for zone, option in enumerate(LIGHT_OPTIONS))
    note = f"lights on Windows: {'pulse' if style == 0 else f'level {style}'}"
    if style == 1:
        note += " (level I lights nothing)"
    return dict(enumerate(zones)), f"{note}; in the set: {lights.describe(zones)}"


def _config(ini):
    """Config.config -> (notes, lights or None)."""
    notes, found = [], None
    if ini.has_section("CONFIG"):
        config = ini["CONFIG"]
        if "currentprofile" in config:
            active = _int(config, "currentprofile") + 1
            notes.append(f"active profile on Windows: slot {active} (mekatronik select {active})")
        if "mode" in config:
            mode = "game" if _int(config, "mode") == 1 else "normal"
            notes.append(f"mode on Windows: {mode} (not part of a profile: mekatronik mode {mode})")
    if ini.has_section("LIGHTOPTION"):
        found, note = _lights(ini["LIGHTOPTION"])
        notes.append(note)
    return notes, found


def import_dir(directory, layout="us", name="windows", table=None, altgr=True):
    """A copy of the vendor directory -> WindowsImport. table: vendor code -> usage for macro
    events (default LAYOUTS[layout]; WRITTEN gives the bytes Windows wrote, for the tests)."""
    directory = Path(directory)
    if not directory.is_dir():
        raise VendorFileError(f"{directory}: not a directory")
    if layout not in LAYOUTS:
        raise VendorFileError(f"no key table for the Windows layout {layout!r}; known: {', '.join(LAYOUTS)}")
    table = LAYOUTS[layout] if table is None else table
    files = [_find(directory, f) for f in PROFILE_FILES]
    if not any(files):
        raise VendorFileError(f"{directory}: no {', '.join(PROFILE_FILES)} (copy %APPDATA%\\Thermaltake\\MEKA)")
    result = WindowsImport()
    for slot, (path, file_name) in enumerate(zip(files, PROFILE_FILES), 1):
        profile_name = f"{name}-{slot}"
        if path is None:
            result.profiles.append(ImportedProfile(slot, Profile(profile_name), [f"{file_name} missing: empty"]))
            continue
        try:
            ini = read_ini(path)
        except (OSError, configparser.Error) as e:
            raise VendorFileError(f"{path}: cannot be read: {e}") from None
        result.profiles.append(import_profile(ini, slot, profile_name, table, altgr))

    config = _find(directory, CONFIG_FILE)
    if config is not None:
        try:
            notes, result.lights = _config(read_ini(config))
            result.notes += notes
        except (OSError, configparser.Error) as e:
            result.notes.append(f"{config.name}: cannot be read: {e}")
    library = _find(directory, LIBRARY_DIR)
    if library is not None and library.is_dir():
        names = sorted(p.stem for p in library.iterdir() if p.suffix.lower() == ".ini")
        if names:
            result.notes.append(f"macro library not imported (the macros given to keys are in the profiles): "
                                f"{', '.join(names)}")
    return result
