"""Changing profile and set files in place (the GUI): the tomlkit document of the file is changed entry by
entry, so the user's comments, order and spelling stay; the text is read back before it is saved, and
saved through a temporary file. Files are created, duplicated, renamed and deleted here too: a renamed
profile is followed by the sets and the state file that name it.

Keys are model keys (TKey, StdKey), functions model objects (MacroRef, SingleKey, Launch), usages ints.
"""
import copy
import re
from pathlib import Path

import tomlkit

from mekatronik.model import lights
from mekatronik.model.events import format_events
from mekatronik.model.keys import KeyNameError, key_name, parse_key, parse_target, remap_target_name, usage_name
from mekatronik.model.profile import REPEAT_ONCE, Launch, MacroRef, SingleKey
from mekatronik.storage import files, paths, state, template
from mekatronik.storage.profiles import FileError, _parse, loads_profile, loads_set, read_text


def unique(name, taken):
    """name, else name-2, name-3, ... (as a file manager names copies; a copy of name-2 is name-3, but
    photo-2023 stays photo-2023-2 unless photo exists)."""
    stripped = re.sub(r"-\d+$", "", name)
    base = stripped if name in taken and stripped in taken else name
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


class _Document:
    def __init__(self, path):
        self.path = Path(path)
        text = read_text(self.path)
        _parse(text, str(self.path))     # FileError when it is not TOML
        self.doc = tomlkit.parse(text)

    def text(self):
        return tomlkit.dumps(self.doc)

    def _table(self, name, super_table=False):
        if name not in self.doc:
            self.doc.add(name, tomlkit.table(is_super_table=super_table))
        return self.doc[name]

    def _drop_if_empty(self, name):
        """A table left with nothing, not even a comment, goes."""
        if name in self.doc and not self.doc[name] and not self.doc[name].as_string().strip():
            del self.doc[name]

    def save(self):
        """Written when the text still reads (its findings are the caller's to show): -> the report."""
        report = self.check()[1]
        files.write_atomic(self.path, self.text())
        return report


def _inline(fields):
    """An inline table spelled as people write them: { macro = "a", repeat = 3 }."""
    body = ", ".join(f"{name} = {tomlkit.item(value).as_string()}" for name, value in fields)
    return tomlkit.parse(f"x = {{ {body} }}")["x"]


def _entry(table, key):
    """The name under which a table gives a key (any spelling the file uses), or None."""
    for name in table:
        try:
            if parse_key(name) == key:
                return name
        except KeyNameError:
            continue
    return None


def _target_entry(table, usage):
    for name in table:
        try:
            if parse_target(name) == usage:
                return name
        except KeyNameError:
            continue
    return None


class ProfileDocument(_Document):
    def check(self):
        """-> (Profile, Report) of the text as it is now."""
        return loads_profile(self.text(), str(self.path))

    @property
    def name(self):
        return str(self.doc.get("name", self.path.stem))

    # keys

    def set_function(self, key, function):
        """A key's function (MacroRef, SingleKey, Launch), or None: the key does its own. A function and a
        remap of the same key exclude each other: the remap goes."""
        keys = self._table("keys")
        old = _entry(keys, key)
        if function is None:
            if old is not None:
                del keys[old]
            return
        self.set_remap(key, None)
        if isinstance(function, MacroRef):
            fields = [("macro", function.name)] + ([("repeat", function.repeat)]
                                                    if function.repeat != REPEAT_ONCE else [])
        elif isinstance(function, SingleKey):
            fields = [("key", usage_name(function.usage))]
        elif isinstance(function, Launch):
            fields = [("launch", function.command or "")]
        else:
            raise TypeError(function)
        keys[old if old is not None else key_name(key)] = _inline(fields)

    def set_remap(self, key, usage):
        """What a key types in Game mode (0: nothing), or None: its own key. Drops the key's function."""
        if usage is None:
            if "remap" in self.doc:
                old = _entry(self.doc["remap"], key)
                if old is not None:
                    del self.doc["remap"][old]
                self._drop_if_empty("remap")
            return
        if "keys" in self.doc:
            old = _entry(self.doc["keys"], key)
            if old is not None:
                del self.doc["keys"][old]
        remap = self._table("remap")
        old = _entry(remap, key)
        remap[old if old is not None else key_name(key)] = remap_target_name(usage)

    def set_iss(self, modifier, target):
        """Instant Shift of a left modifier: a slot, "next", "prev", or None."""
        table = self._table("iss")
        old = _target_entry(table, modifier)
        if target is None:
            if old is not None:
                del table[old]
            self._drop_if_empty("iss")
            return
        table[old if old is not None else usage_name(modifier)] = target

    # macros

    def macro_names(self):
        return list(self.doc.get("macros", {}))

    def _macro_users(self, name):
        keys = self.doc.get("keys", {})
        return [k for k, spec in keys.items() if isinstance(spec, dict) and spec.get("macro") == name]

    def add_macro(self, name, events=()):
        """A new macro (name made unique) -> its name."""
        macros = self._table("macros", super_table=True)
        name = unique(name, set(macros))
        table = tomlkit.table()
        table.add("events", format_events(list(events)))
        macros[name] = table
        return name

    def set_events(self, name, events):
        table = self.doc["macros"][name]
        for field in ("text", "layout"):
            if field in table:
                del table[field]
        table["events"] = format_events(list(events))

    def set_text(self, name, text, layout):
        table = self.doc["macros"][name]
        if "events" in table:
            del table["events"]
        table["text"] = text
        table["layout"] = layout

    def duplicate_macro(self, name):
        macros = self.doc["macros"]
        new = unique(name, set(macros))
        macros[new] = copy.deepcopy(macros[name])
        return new

    def rename_macro(self, old, new):
        """-> the name given (unique); the keys that run the macro follow."""
        macros = self.doc["macros"]
        if new == old:
            return old
        new = unique(new, set(macros) - {old})
        items = [(name, macros[name]) for name in list(macros)]
        for name, _ in items:
            del macros[name]
        for name, table in items:
            macros[new if name == old else name] = table
        for key in self._macro_users(old):
            self.doc["keys"][key]["macro"] = new
        return new

    def delete_macro(self, name):
        """-> the keys that ran it, which now do their own function."""
        users = self._macro_users(name)
        for key in users:
            del self.doc["keys"][key]
        del self.doc["macros"][name]
        self._drop_if_empty("macros")
        return users

    def copy_macros(self, other):
        """All the macros of another ProfileDocument, appended -> {their name: name here}."""
        given = {}
        for name, table in other.doc.get("macros", {}).items():
            macros = self._table("macros", super_table=True)
            new = unique(name, set(macros))
            macros[new] = copy.deepcopy(table)
            given[name] = new
        return given


class SetDocument(_Document):
    def check(self):
        """-> (ProfileSet, Report) of the text as it is now."""
        return loads_set(self.text(), str(self.path))

    @property
    def name(self):
        return str(self.doc.get("name", self.path.stem))

    def set_slot(self, slot, ref):
        """The profile of a slot (a reference: a name or a file), or None: the empty profile."""
        table = self._table("slots")
        if ref is not None:
            table[str(slot)] = ref
        elif str(slot) in table:
            del table[str(slot)]

    def set_iss(self, slot, modifier, target):
        """The set's Instant Shift of a left modifier for a slot: an absolute slot, "none" (reaches no slot), or
        None: as in the profile."""
        iss = self._table("iss", super_table=True)
        entry = iss.get(str(slot))
        if entry is None:
            if target is None:
                self._drop_if_empty("iss")
                return
            entry = iss[str(slot)] = tomlkit.inline_table()
        old = _target_entry(entry, modifier)
        if target is None:
            if old is not None:
                del entry[old]
        else:
            entry[old if old is not None else usage_name(modifier)] = target
        if not entry:
            del iss[str(slot)]
        self._drop_if_empty("iss")

    def set_light(self, zone, value):
        """A zone's light ("off", 0-3, "pulse"), or None: left as it is when the set is applied."""
        table = self._table("lights")
        if "keys" in table:     # `keys = N` stands for the three key zones: spelled out first
            value_all = table["keys"]
            del table["keys"]
            for z in lights.ZONES[:3]:
                if z not in table:
                    table[z] = value_all
        if value is None:
            if zone in table:
                del table[zone]
        else:
            lights.check(zone, value)
            table[zone] = value
        self._drop_if_empty("lights")


# files

def _write_new(path, text):
    if path.exists():
        raise FileError(f"{path}: already exists")
    files.write_atomic(path, text)
    return path


def _free_path(directory, name):
    """A file name for name not taken in directory: name.toml, name-2.toml, ..."""
    taken = {p.stem for p in directory.glob("*.toml")} if directory.is_dir() else set()
    stem = unique(name, taken)
    return directory / f"{stem}.toml", stem


def new_profile(name, directory=None):
    """The commented template under a free file name -> its path."""
    path, stem = _free_path(directory or paths.profiles_dir(), name)
    return _write_new(path, template.render(stem, str(path)))


def new_set(name, slots, directory=None, set_lights=None):
    """A set of profile references ({slot: ref}; a slot not given gets the empty profile) and its lights
    (zone 0-3 -> light) -> its path."""
    path, stem = _free_path(directory or paths.sets_dir(), name)
    doc = tomlkit.document()
    doc.add("schema", 1)
    doc.add("name", stem)
    table = tomlkit.table()
    for slot in (1, 2, 3):
        if slot in slots:
            table.add(str(slot), slots[slot])
    doc.add("slots", table)
    if set_lights:
        table = tomlkit.table()
        for zone, value in sorted(set_lights.items()):
            table.add(lights.ZONES[zone], value)
        doc.add("lights", table)
    return _write_new(path, tomlkit.dumps(doc))


def write_profile_text(name, text, directory=None):
    """A profile given as text (read from a slot, imported) under a free file name -> its path."""
    path, stem = _free_path(directory or paths.profiles_dir(), name)
    doc = tomlkit.parse(text)
    doc["name"] = stem
    return _write_new(path, tomlkit.dumps(doc))


def duplicate(path):
    """A copy next to it, named name-2 (file and `name`) -> its path."""
    path = Path(path)
    new, stem = _free_path(path.parent, path.stem)
    doc = tomlkit.parse(read_text(path))
    doc["name"] = stem
    return _write_new(new, tomlkit.dumps(doc))


def _refers(set_path, ref, target):
    found = paths.set_member(set_path, ref)
    return found is not None and found.resolve() == target.resolve()


def rename(path, name, profile=True):
    """New `name` and file name (made unique) -> the new path. A profile's sets and state entries follow."""
    path = Path(path)
    if "/" in name or name.startswith(".") or not name.strip():
        raise FileError(f"{name!r}: give a plain name")
    taken = {p.stem for p in path.parent.glob("*.toml")} - {path.stem}
    stem = unique(name, taken)
    new = path.with_name(f"{stem}.toml")
    doc = tomlkit.parse(read_text(path))
    doc["name"] = stem
    referring = []
    if profile and paths.sets_dir().is_dir():
        for set_path in sorted(paths.sets_dir().glob("*.toml")):
            try:
                sdoc = SetDocument(set_path)
            except FileError:
                continue
            slots = sdoc.doc.get("slots", {})
            changed = False
            for slot, ref in list(slots.items()):
                if isinstance(ref, str) and _refers(set_path, ref, path):
                    slots[slot] = f"{stem}.toml" if ref.endswith(".toml") else stem
                    changed = True
            if changed:
                referring.append(sdoc)
    files.write_atomic(new, tomlkit.dumps(doc))
    if new != path:
        path.unlink()
    for sdoc in referring:
        files.write_atomic(sdoc.path, sdoc.text())
    if profile:
        state.rename_file(path, new, stem)
    return new


def delete(path):
    Path(path).unlink()
