"""The user's settings, settings.toml in the configuration directory (storage/paths.py), written by hand
or by the GUI (which keeps the comments). A missing file or setting means the default.

    [agent]
    launch_when_locked = true    # run launch keys while the screen is locked (default false)
    icons = "electronic1"        # the tray icon: default, darktheme, brighttheme, electronic1
    mode_from_typing = true      # Windows: the mode as the typing shows it (default false)
    [keyboard]                   # the GUI's (the CLI has its own options)
    layout = "it"                # key legends and text macros; "" = the desktop's
    share = "auto"               # identical macros share their data: auto, always, never
    verify = true                # read a slot back after writing it
    launch_slot_in_key = true    # launch keys also hold their slot (also the CLI's default; see below)
    active_after = "kept"        # after a write: "kept" (the slot that was active) or "written"
    lights_at_once = false       # send light changes without Apply...
    lights_delay_ms = 600        # ...once they stop changing for this long

launch_slot_in_key: Windows drops the Instant Shift notifications, so the agent cannot tell which
slot a launch key was pressed in; with the slot written in the key's data (protocol/tables.launch_data)
the keyboard reports it. Default on for Windows; Linux knows the slot without it (useful there only for
a keyboard also used on Windows). The vendor software writes the key number alone and runs the
programs of its own profile files, never the commands of this tool; launch keys written with the slot
have not been tried with it. Reading a slot accepts both forms.
"""
import sys

import tomlkit
from tomlkit.exceptions import TOMLKitError

from mekatronik.storage import files, paths
from mekatronik.storage.profiles import FileError

DEFAULTS = {
    "agent": {"launch_when_locked": False, "icons": "default", "mode_from_typing": False},
    "keyboard": {"layout": "", "share": "auto", "verify": True, "active_after": "kept", "lights_at_once": False,
                 "lights_delay_ms": 600, "launch_slot_in_key": sys.platform == "win32"},
}


def settings_path():
    return paths.config_dir() / "settings.toml"


def _load():
    """The settings document (empty when there is no file)."""
    path = settings_path()
    try:
        return tomlkit.parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return tomlkit.document()
    except (OSError, UnicodeDecodeError) as e:
        raise FileError(f"{path}: {e}") from None
    except TOMLKitError as e:
        raise FileError(f"{path}: not a valid TOML file: {e}") from None


def _table(doc, section):
    table = doc.get(section, {})
    if not isinstance(table, dict):
        raise FileError(f"{settings_path()}: [{section}] is not a table")
    return table


def get(section, name):
    """A setting's value, else its default; FileError for a file that cannot be read or a value of
    another type than the default's."""
    default = DEFAULTS[section][name]
    value = _table(_load(), section).get(name, default)
    value = value.unwrap() if hasattr(value, "unwrap") else value
    if type(value) is not type(default):
        raise FileError(f"{settings_path()}: {section}.{name} must be {type(default).__name__}, not {value!r}")
    return value


def set(section, name, value):   # noqa: A001 (the counterpart of get)
    """Change one setting, keeping the rest of the file and its comments."""
    default = DEFAULTS[section][name]
    if type(value) is not type(default):
        raise TypeError(f"{section}.{name} must be {type(default).__name__}, not {value!r}")
    doc = _load()
    if section not in doc:
        doc.add(section, tomlkit.table())
    _table(doc, section)[name] = value
    files.write_atomic(settings_path(), tomlkit.dumps(doc))
