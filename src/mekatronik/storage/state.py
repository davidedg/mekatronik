"""The state file, $XDG_CONFIG_HOME/mekatronik/state.toml: what this tool wrote to each slot of each
keyboard, and the current lights of each. Keyboards are told apart by USB port (they have no serial
number); while only one is connected, it takes the newest entries kept under any port (follow), so that
moving it to another port keeps its lights and launch commands. Only the tool writes it: the CLI, the GUI
and the agent, each change under a lock (state.toml.lock) from reading to replacing the file, so that
none loses another's change.

    schema = 1
    [keyboards."1-1.3".slots.2]
    status = "ok"            # verified; "written": not verified; "incomplete": a write did not end
    profile = "Gaming"       # the name in the profile file
    file = "/home/me/.config/mekatronik/profiles/gaming.toml"
    set = "Home"             # when written by apply-set
    time = 2026-10-24T13:00:00
    launch = { 3 = "konsole" }   # launch keys of the slot: key number -> command (run by the computer)
    [keyboards."1-1.3".lights]   # the current lights, sent again when the keyboard forgot them
    wasd = 3                 # wasd, arrows, keypad: "off", 0-3 or "pulse"; logo: "pulse" or "off"
    arrows = "pulse"
    keypad = "off"
    logo = "off"
    time = 2026-10-25T10:00:00
    source = "light"         # "light", "set NAME", "backlight key"
"""
import contextlib
import copy
import datetime
import fcntl
from pathlib import Path

import tomlkit
from tomlkit.exceptions import TOMLKitError

from mekatronik.protocol import requests as rq
from mekatronik.storage import files, paths
from mekatronik.storage.profiles import FileError

SCHEMA = 1


def state_path():
    return paths.config_dir() / "state.toml"


def load():
    path = state_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return tomlkit.document()
    except (OSError, UnicodeDecodeError) as e:
        raise FileError(f"{path}: {e}") from None
    try:
        return tomlkit.parse(text)
    except TOMLKitError as e:
        raise FileError(f"{path}: not a valid TOML file: {e}") from None


def slot(port, number):
    """What the state file says of a slot: a dict, or None."""
    entry = load().get("keyboards", {}).get(port, {}).get("slots", {}).get(str(number))
    return entry.unwrap() if entry is not None else None


def lights(port):
    """The current lights kept for a keyboard: {"lights": (wasd, arrows, keypad, logo), "time", "source"},
    or None (never set by this tool, or not valid)."""
    return _lights(load(), port)


def _lights(doc, port):
    entry = doc.get("keyboards", {}).get(port, {}).get("lights")
    if entry is None:
        return None
    entry = entry.unwrap()
    try:
        zones = tuple(entry[zone] for zone in rq.LIGHT_ZONES)
        rq.light_requests(zones)
    except (KeyError, ValueError):
        return None
    return {"lights": zones, "time": entry.get("time"), "source": str(entry.get("source", ""))}


def _keyboard(doc, port):
    doc.setdefault("schema", SCHEMA)
    keyboards = doc.setdefault("keyboards", tomlkit.table(is_super_table=True))
    return keyboards.setdefault(port, tomlkit.table(is_super_table=True))


@contextlib.contextmanager
def _changing():
    """The state file to change: loaded under the lock, written when the block ends without error and
    changed it."""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        doc = load()
        before = doc.as_string()
        yield doc
        if doc.as_string() != before:
            _save(doc)


def _save(doc):
    files.write_atomic(state_path(), tomlkit.dumps(doc))


def _items(keyboard):
    """(key, entry) of what is kept for a keyboard: ("lights",), ("slots", "N")."""
    if "lights" in keyboard:
        yield ("lights",), keyboard["lights"]
    for number, entry in keyboard.get("slots", {}).items():
        yield ("slots", number), entry


def _time(entry):
    time = entry.get("time")
    return time if isinstance(time, datetime.datetime) else datetime.datetime.min


def _newer(doc, port):
    """{key: entry} kept under other ports that is newer than port's own (or that port lacks)."""
    keyboards = doc.get("keyboards", {})
    newest = dict(_items(keyboards.get(port, {})))
    taken = {}
    for other, keyboard in keyboards.items():
        if other != port:
            for key, entry in _items(keyboard):
                if key not in newest or _time(entry) > _time(newest[key]):
                    newest[key] = taken[key] = entry
    return taken


def follow(port):
    """The keyboard on port is the only one connected: its lights and each slot take the newest entry kept
    under any port (copied under port; the others stay) -> what was taken: "lights", "slot N"."""
    if not _newer(load(), port):
        return []
    with _changing() as doc:
        taken = _newer(doc, port)
        keyboard = _keyboard(doc, port)
        for key, entry in sorted(taken.items()):
            if key == ("lights",):
                keyboard["lights"] = copy.deepcopy(entry)
            else:
                keyboard.setdefault("slots", tomlkit.table(is_super_table=True))[key[1]] = copy.deepcopy(entry)
    return [" ".join(key).replace("slots", "slot") for key in sorted(taken)]


ANY = object()


def record_lights(port, zones, source, only_if=ANY):
    """Replace the current lights kept for a keyboard: (wasd, arrows, keypad, logo). With only_if (what
    lights() gave before), only when the kept lights are still those: False when another program
    changed them meanwhile, and nothing is written."""
    entry = tomlkit.table()
    for zone, value in zip(rq.LIGHT_ZONES, zones):
        entry[zone] = value
    entry["time"] = datetime.datetime.now().replace(microsecond=0)
    entry["source"] = source
    with _changing() as doc:
        if only_if is not ANY and _lights(doc, port) != only_if:
            return False
        _keyboard(doc, port)["lights"] = entry
    return True


def record(port, number, status, profile=None, file=None, set_name=None, launch=None):
    """Replace what the state file says of a slot."""
    entry = tomlkit.table()
    entry["status"] = status
    for key, value in (("profile", profile), ("file", file), ("set", set_name)):
        if value is not None:
            entry[key] = str(value)
    entry["time"] = datetime.datetime.now().replace(microsecond=0)
    if launch:
        table = tomlkit.inline_table()
        table.update({str(k): v for k, v in sorted(launch.items())})
        entry["launch"] = table
    with _changing() as doc:
        _keyboard(doc, port).setdefault("slots", tomlkit.table(is_super_table=True))[str(number)] = entry


def restore(port, number, entry):
    """Put back what slot() said of a slot before (None: nothing)."""
    with _changing() as doc:
        slots = _keyboard(doc, port).setdefault("slots", tomlkit.table(is_super_table=True))
        if entry is None:
            slots.pop(str(number), None)
        else:
            table = tomlkit.table()
            table.update(entry)
            slots[str(number)] = table


def rename_file(old, new, name):
    """A profile file renamed: the slot entries that name it follow (file and profile name)."""
    old, new = str(Path(old).resolve()), str(Path(new).resolve())
    if not any(entry.get("file") == old for keyboard in load().get("keyboards", {}).values()
               for entry in keyboard.get("slots", {}).values()):
        return
    with _changing() as doc:
        for keyboard in doc.get("keyboards", {}).values():
            for entry in keyboard.get("slots", {}).values():
                if entry.get("file") == old:
                    entry["file"] = new
                    entry["profile"] = name
