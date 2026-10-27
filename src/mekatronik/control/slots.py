"""What a slot of the keyboard holds: which of the user's profiles it is (by its readback), and whether
it still holds what this tool wrote there (the state file). Shared by the CLI and the GUI; the wording
of the reports is theirs."""
from dataclasses import dataclass, field

from mekatronik.model import identify
from mekatronik.model.codec import decode_image
from mekatronik.model.profile import Profile
from mekatronik.model.validate import check_profile
from mekatronik.protocol import tables as tb
from mekatronik.storage import paths
from mekatronik.storage.profiles import FileError, load_profile
from mekatronik.transport import DeviceError

ERASED, INVALID, UNRECOGNISED, READ = "erased", "invalid", "unrecognised", "read"


@dataclass
class Content:
    """A slot as read: state ERASED (index all ff), INVALID (not an index), UNRECOGNISED (error says why)
    or READ, with the profile decoded from it, the candidates identical to it and else the closest."""
    read: object
    state: str
    error: str = ""
    profile: Profile | None = None
    exact: list = field(default_factory=list)   # [(path, profile)]
    closest: tuple | None = None                # (path, profile, identify.Match)

    @property
    def total(self):
        """Bytes of macro data in the slot's index."""
        return tb.decode_index(self.read.index)[0]


@dataclass
class Written:
    """What the state file says of a slot, against the slot as read."""
    entry: dict
    incomplete: bool    # a write did not end
    differs: bool       # the slot or the profile file changed since it was written
    verified: bool


def candidates():
    """The profiles of the profiles directory that can be written: [(path, profile)]."""
    found = []
    for path in sorted(paths.profiles_dir().glob("*.toml")):
        try:
            profile, report = load_profile(path)
        except FileError:
            continue
        if not report.errors:
            found.append((path, profile))
    return found


def identify_slot(read, found):
    """What a read slot holds, among the found profiles (candidates())."""
    if read.image is None:
        return Content(read, ERASED if read.erased else INVALID)
    try:
        profile = decode_image(read.image, "", read.slot)
        exact, best = [], None
        for path, candidate in found:
            if check_profile(candidate, slot=read.slot, iss={})[0].errors:
                continue
            match = identify.compare(read.image, candidate, read.slot)
            if match.exact:
                exact.append((path, candidate))
            elif match.same and (best is None or match.same / match.total > best[2].same / best[2].total):
                best = (path, candidate, match)
    except ValueError as e:
        return Content(read, UNRECOGNISED, str(e))
    return Content(read, READ, profile=profile, exact=exact, closest=best)


def unreadable(content):
    """Why a slot with no image is not read further."""
    if content.state == ERASED:
        return "never written (index all ff): its T keys play the erased memory"
    return f"index not valid (starts {content.read.index[:5].hex(' ')}), not read further"


def written(read, entry):
    """The state file's entry of a slot against the slot as read."""
    if entry["status"] == "incomplete":
        return Written(entry, True, False, False)
    profile = Profile("empty") if "file" not in entry and entry.get("profile") == "empty" else None
    if "file" in entry:
        try:
            profile, report = load_profile(entry["file"])
            profile = None if report.errors else profile
        except FileError:
            profile = None
    try:
        same = profile is not None and read.image is not None and identify.compare(read.image, profile, read.slot).exact
    except (ValueError, KeyError):
        same = False
    return Written(entry, False, profile is not None and not same, entry["status"] == "ok")


def read_profile(keyboard, slot, name):
    """The profile held by a slot (import from the keyboard); DeviceError when it cannot be read."""
    read = keyboard.read_slot(slot)
    if read.image is None:
        raise DeviceError(f"slot {slot}: {unreadable(Content(read, ERASED if read.erased else INVALID))}")
    try:
        return decode_image(read.image, name, slot)
    except ValueError as e:
        raise DeviceError(f"slot {slot}: content not recognised ({e})") from None
