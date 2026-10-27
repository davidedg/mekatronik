"""Where profile and set files live: $XDG_CONFIG_HOME/mekatronik/{profiles,sets}/ (~/.config by default)."""
import os
from pathlib import Path


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "mekatronik"


def profiles_dir():
    return config_dir() / "profiles"


def sets_dir():
    return config_dir() / "sets"


def find(ref, *dirs):
    """A file argument: an existing path, else a bare name (no '/') looked up in dirs, with or
    without '.toml'. None when nothing matches."""
    path = Path(ref).expanduser()
    if path.is_file():
        return path
    if "/" in ref:
        return None
    for d in dirs:
        for candidate in (d / ref, d / f"{ref}.toml"):
            if candidate.is_file():
                return candidate
    return None


def set_member(set_path, ref):
    """A profile of a set: next to the set file, else in the profiles directory."""
    return find(str(Path(set_path).parent / ref)) or find(ref, profiles_dir())
