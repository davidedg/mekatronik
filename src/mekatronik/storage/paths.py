"""Where profile and set files live: on Linux $XDG_CONFIG_HOME/mekatronik/{profiles,sets}/ (~/.config by
default), on Windows %APPDATA%\\Mekatronik\\{profiles,sets} (XDG_CONFIG_HOME, when set, counts there too:
the tests use it)."""
import os
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "mekatronik"
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Mekatronik"
    return Path.home() / ".config" / "mekatronik"


def icons_dir():
    """The icon folders (hicolor: <size>x<size>/apps/Mekatronik*.png) of the Windows program and of a run
    from the source tree: inside the installed package (PyInstaller), else the tree's linux/icons."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "icons" / "hicolor"
    return Path(__file__).resolve().parents[3] / "linux" / "icons" / "hicolor"


def shown(*parts):
    """A directory of the tool as the help texts show it: ~/.config/mekatronik/profiles,
    %APPDATA%\\Mekatronik\\profiles."""
    if WINDOWS:
        return "\\".join(["%APPDATA%\\Mekatronik", *parts])
    return "/".join(["~/.config/mekatronik", *parts])


def profiles_dir():
    return config_dir() / "profiles"


def sets_dir():
    return config_dir() / "sets"


def find(ref, *dirs):
    """A file argument: an existing path, else a bare name (no directory) looked up in dirs, with or
    without '.toml'. None when nothing matches."""
    path = Path(ref).expanduser()
    if path.is_file():
        return path
    if Path(ref).name != ref:
        return None
    for d in dirs:
        for candidate in (d / ref, d / f"{ref}.toml"):
            if candidate.is_file():
                return candidate
    return None


def set_member(set_path, ref):
    """A profile of a set: next to the set file, else in the profiles directory."""
    return find(str(Path(set_path).parent / ref)) or find(ref, profiles_dir())
