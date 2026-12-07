"""Profile and set files (TOML, read and written with tomlkit, which keeps the user's comments).

Profile:                                  Set:
    schema = 1                                schema = 1
    name = "Gaming"                           name = "Home"
    [iss]          leftshift = 2              [slots]   1 = "work"  2 = "gaming.toml"  3 = "photo"
    [keys]         T1 = { macro = "ab" }      [iss]     1 = { leftshift = 2, leftctrl = 3 }
    [remap]        scrolllock = "leftctrl"    [lights]  keys = 2  logo = "off"  (zones not given: as they are)
    [macros.ab]    events = "a 50ms b"  (or text = "..." + layout = "it")

Problems are collected in a Report (errors with the line when it can be found), so a check lists
them all at once. `text` is turned into key events when the file is read.
"""
import re
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from mekatronik import layouts
from mekatronik.model import lights
from mekatronik.model.events import EventSyntaxError, format_events, parse_events
from mekatronik.model.keys import (POSITIONS, KeyNameError, key_name, parse_key, parse_remap_target, parse_target,
                                   remap_target_name, usage_name)
from mekatronik.model.keytable import USAGE_TO_CODE
from mekatronik.model.profile import (ISS_NEXT, ISS_NONE, ISS_PREV, REPEAT_ONCE, Launch, Macro, MacroRef, Press,
                                      Profile, ProfileSet, Release, SingleKey)
from mekatronik.model.validate import Report

SCHEMA = 1
PROFILE_FIELDS = {"schema", "name", "iss", "keys", "remap", "macros"}
SET_FIELDS = {"schema", "name", "slots", "iss", "lights"}
KEY_FUNCTIONS = ("macro", "key", "launch")
MACRO_FIELDS = {"events", "text", "layout"}
SHIFT = parse_target("leftshift")
ALTGR = parse_target("rightalt")

# Linux code -> usage for the keys the keyboard has (the lowest usage for a shared code)
CODE_TO_USAGE = {}
for _usage in sorted(POSITIONS):
    if _usage in USAGE_TO_CODE:
        CODE_TO_USAGE.setdefault(USAGE_TO_CODE[_usage], _usage)


class FileError(Exception):
    """The file cannot be read at all (missing, not TOML)."""


class _Located:
    """Finds the line of a key in the TOML text, for the messages."""

    def __init__(self, source, text):
        self.source, self.lines = source, text.splitlines()

    def line(self, section, key=None):
        parts = r"\s*\.\s*".join(rf'"?{re.escape(p)}"?' for p in section.split("."))
        header = re.compile(rf"^\s*\[\s*{parts}\s*\]")
        start = next((i for i, l in enumerate(self.lines) if header.match(l)), None)
        if start is None or key is None:
            return None if start is None else start + 1
        item = re.compile(rf'^\s*["\']?{re.escape(key)}["\']?\s*=')
        for i in range(start + 1, len(self.lines)):
            if self.lines[i].lstrip().startswith("["):
                break
            if item.match(self.lines[i]):
                return i + 1
        return None

    def at(self, section, key=None):
        n = self.line(section, key)
        where = f"[{section}]" + (f" {key}" if key is not None else "")
        return f"{self.source}:{n}: {where}" if n else f"{self.source}: {where}"


def _parse(text, source):
    try:
        return tomlkit.parse(text).unwrap()
    except TOMLKitError as e:
        raise FileError(f"{source}: not a valid TOML file: {e}") from None


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise FileError(f"{path}: {e.strerror}") from None
    except UnicodeDecodeError:
        raise FileError(f"{path}: not UTF-8 text") from None


def _check_header(data, fields, loc, report):
    for field in data:
        if field not in fields:
            report.error(f"{loc.source}: unknown field {field!r}")
    if data.get("schema") != SCHEMA:
        report.error(f"{loc.source}: need 'schema = {SCHEMA}' (found {data.get('schema')!r})")


def _table(data, field, loc, report):
    value = data.get(field, {})
    if not isinstance(value, dict):
        report.error(f"{loc.source}: '{field}' must be a table")
        return {}
    return value


class _Texts:
    """Layouts opened while reading, one per name."""

    def __init__(self):
        self.layouts = {}

    def events(self, text, layout_name):
        layout = self.layouts.get(layout_name)
        if layout is None:
            layout = self.layouts[layout_name] = layouts.load(layout_name, CODE_TO_USAGE)
        strokes, missing = layout.strokes(text)
        events = []
        for code, shift, altgr in strokes:
            mods = ([ALTGR] if altgr else []) + ([SHIFT] if shift else [])
            usage = CODE_TO_USAGE[code]
            events += [Press(m) for m in mods] + [Press(usage), Release(usage)] + [Release(m) for m in reversed(mods)]
        return events, missing


def text_events(text, layout_name):
    """A text typed with a layout of the system -> (events, characters it cannot type); LayoutError."""
    return _Texts().events(text, layout_name)


def _read_iss(table, section, loc, report, absolute_only=False):
    iss = {}
    for name, target in table.items():
        try:
            modifier = parse_target(name)
        except KeyNameError as e:
            report.error(f"{loc.at(section, name)}: {e}")
            continue
        if modifier in iss:
            report.error(f"{loc.at(section, name)}: {usage_name(modifier)} given twice")
        ok = type(target) is int or (target == ISS_NONE if absolute_only else target in (ISS_NEXT, ISS_PREV))
        if not ok:
            want = "a slot 1-3 or 'none'" if absolute_only else "a slot 1-3, 'next' or 'prev'"
            report.error(f"{loc.at(section, name)}: {target!r}, need {want}")
            continue
        iss[modifier] = target
    return iss


def loads_profile(text, source="<profile>", texts=None):
    """Profile file text -> (Profile, Report). FileError if it is not TOML."""
    data = _parse(text, source)
    loc, report = _Located(source, text), Report()
    _check_header(data, PROFILE_FIELDS, loc, report)
    name = data.get("name", Path(source).stem)
    profile = Profile(str(name))
    texts = texts or _Texts()

    for macro_name, spec in _table(data, "macros", loc, report).items():
        section = f"macros.{macro_name}"
        if not isinstance(spec, dict):
            report.error(f"{loc.at('macros', macro_name)}: a macro is a table with 'events' or 'text'")
            continue
        for field in spec:
            if field not in MACRO_FIELDS:
                report.error(f"{loc.at(section, field)}: unknown field")
        if ("events" in spec) == ("text" in spec):
            report.error(f"{loc.at(section)}: give either 'events' or 'text'")
            continue
        if "events" in spec:
            try:
                profile.macros[macro_name] = Macro(parse_events(str(spec["events"])))
            except EventSyntaxError as e:
                report.error(f"{loc.at(section, 'events')}: {e}")
            continue
        layout = spec.get("layout")
        if not layout:
            report.error(f"{loc.at(section, 'text')}: 'text' needs 'layout' (e.g. layout = \"us\")")
            continue
        try:
            events, missing = texts.events(str(spec["text"]), str(layout))
        except layouts.LayoutError as e:
            report.error(f"{loc.at(section, 'layout')}: {e}")
            continue
        profile.macros[macro_name] = Macro(events, str(spec["text"]), str(layout), missing)

    for key_text, spec in _table(data, "keys", loc, report).items():
        where = loc.at("keys", key_text)
        try:
            key = parse_key(key_text)
        except KeyNameError as e:
            report.error(f"{where}: {e}")
            continue
        if key in profile.keys:
            report.error(f"{where}: {key_name(key)} given twice")
            continue
        if not isinstance(spec, dict) or sum(f in spec for f in KEY_FUNCTIONS) != 1:
            report.error(f"{where}: need one of {{ macro = ... }}, {{ key = ... }}, {{ launch = ... }}")
            continue
        extra = set(spec) - set(KEY_FUNCTIONS) - ({"repeat"} if "macro" in spec else set())
        if extra:
            report.error(f"{where}: unknown field {sorted(extra)[0]!r}")
        if "macro" in spec:
            repeat = spec.get("repeat", REPEAT_ONCE)
            if type(repeat) is not int and not isinstance(repeat, str):
                report.error(f"{where}: repeat {repeat!r}")
                continue
            profile.keys[key] = MacroRef(str(spec["macro"]), repeat)
        elif "key" in spec:
            try:
                profile.keys[key] = SingleKey(parse_target(str(spec["key"])))
            except KeyNameError as e:
                report.error(f"{where}: {e}")
        else:
            profile.keys[key] = Launch(str(spec["launch"]))

    for key_text, target in _table(data, "remap", loc, report).items():
        where = loc.at("remap", key_text)
        try:
            key = parse_key(key_text)
            usage = parse_remap_target(str(target))
        except KeyNameError as e:
            report.error(f"{where}: {e}")
            continue
        if key in profile.remaps:
            report.error(f"{where}: {key_name(key)} given twice")
        profile.remaps[key] = usage

    profile.iss = _read_iss(_table(data, "iss", loc, report), "iss", loc, report)
    return profile, report


def load_profile(path, texts=None):
    return loads_profile(read_text(path), str(path), texts)


def loads_set(text, source="<set>"):
    """Set file text -> (ProfileSet, Report): slot -> profile reference, and the set's ISS."""
    data = _parse(text, source)
    loc, report = _Located(source, text), Report()
    _check_header(data, SET_FIELDS, loc, report)
    pset = ProfileSet(str(data.get("name", Path(source).stem)))
    for slot, ref in _table(data, "slots", loc, report).items():
        if slot not in ("1", "2", "3") or not isinstance(ref, str):
            report.error(f"{loc.at('slots', slot)}: need 1, 2 or 3 = \"profile\"")
            continue
        pset.slots[int(slot)] = ref
    if "iss" in data:
        pset.iss = {}
        for slot, table in _table(data, "iss", loc, report).items():
            if slot not in ("1", "2", "3") or not isinstance(table, dict):
                report.error(f"{loc.at('iss', slot)}: need 1, 2 or 3 = {{ leftshift = 2, ... }}")
                continue
            pset.iss[int(slot)] = _read_iss(table, f"iss.{slot}", loc, report, absolute_only=True)
    if "lights" in data:
        items = list(_table(data, "lights", loc, report).items())
        bad = False
        for name, value in items:
            try:
                lights.check(name, value)
            except lights.LightError as e:
                report.error(f"{loc.at('lights', name)}: {e}")
                bad = True
        pset.lights = {} if bad else lights.parse(items)
    return pset, report


def load_set(path):
    return loads_set(read_text(path), str(path))


def is_set_text(text, source="<file>"):
    return "slots" in _parse(text, source)


def dump_set(pset):
    """ProfileSet -> TOML text (used for imported sets)."""
    doc = tomlkit.document()
    doc.add("schema", SCHEMA)
    doc.add("name", pset.name)
    slots = tomlkit.table()
    for slot, ref in sorted(pset.slots.items()):
        slots.add(str(slot), ref)
    doc.add("slots", slots)
    if pset.iss is not None:
        iss = tomlkit.table(is_super_table=True)
        for slot, targets in sorted(pset.iss.items()):
            table = tomlkit.inline_table()
            for modifier, target in targets.items():
                table.add(usage_name(modifier), target)
            iss.add(str(slot), table)
        doc.add("iss", iss)
    if pset.lights is not None:
        table = tomlkit.table()
        for zone, value in sorted(pset.lights.items()):
            table.add(lights.ZONES[zone], value)
        doc.add("lights", table)
    return tomlkit.dumps(doc)


def dump_profile(profile, notes=()):
    """Profile -> TOML text (used for profiles read from the keyboard or imported); notes become
    comments at the top."""
    doc = tomlkit.document()
    for note in notes:
        doc.add(tomlkit.comment(note))
    doc.add("schema", SCHEMA)
    doc.add("name", profile.name)
    if profile.unknown:
        doc.add(tomlkit.comment("not known (not stored on the keyboard or not readable): "
                                + ", ".join(sorted(profile.unknown))))
    if profile.iss:
        iss = tomlkit.table()
        for modifier, target in profile.iss.items():
            iss.add(usage_name(modifier), target)
        doc.add("iss", iss)
    keys = tomlkit.table()
    for key, function in profile.keys.items():
        spec = tomlkit.inline_table()
        if isinstance(function, MacroRef):
            spec.add("macro", function.name)
            if function.repeat != REPEAT_ONCE:
                spec.add("repeat", function.repeat)
        elif isinstance(function, SingleKey):
            spec.add("key", usage_name(function.usage))
        else:
            spec.add("launch", function.command or "")
        keys.add(key_name(key), spec)
    doc.add("keys", keys)
    if profile.remaps:
        remap = tomlkit.table()
        for key, usage in profile.remaps.items():
            remap.add(key_name(key), remap_target_name(usage))
        doc.add("remap", remap)
    if profile.macros:
        macros = tomlkit.table(is_super_table=True)
        for name, macro in profile.macros.items():
            table = tomlkit.table()
            if macro.text is not None:
                table.add("text", macro.text)
                table.add("layout", macro.layout)
            else:
                table.add("events", format_events(macro.events))
            if macro.truncated:
                table.add(tomlkit.comment("not readable: the profile has more than 4096 bytes of macro data"))
            macros.add(name, table)
        doc.add("macros", macros)
    return tomlkit.dumps(doc)
