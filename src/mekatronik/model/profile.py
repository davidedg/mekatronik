"""The profile model: what a profile file says, independent of the slot it is written to."""
from dataclasses import dataclass, field

REPEAT_ONCE = "once"
REPEAT_HOLD = "hold"      # while the key is held
REPEAT_TOGGLE = "toggle"  # until the key is pressed again
ISS_NEXT = "next"         # Instant Shift target relative to the slot: p+1
ISS_PREV = "prev"         # p+2, which is p-1 with three slots
ISS_MODIFIERS = (0xE0, 0xE1, 0xE2)  # left Ctrl, Shift, Alt: the only ones the firmware takes
ISS_NONE = "none"         # in a set: the modifier reaches no slot, whatever the profile says


@dataclass(frozen=True)
class Press:
    usage: int


@dataclass(frozen=True)
class Release:
    usage: int


@dataclass(frozen=True)
class Delay:
    ms: int


@dataclass
class Macro:
    events: list
    text: str | None = None          # the source of the events when the file gives a text
    layout: str | None = None
    untypeable: str = ""             # characters of the text the layout cannot type
    truncated: bool = False          # read back: the data went on beyond what could be read


@dataclass(frozen=True)
class MacroRef:
    name: str
    repeat: str | int = REPEAT_ONCE  # once, hold, toggle or a count of times


@dataclass(frozen=True)
class SingleKey:
    usage: int


@dataclass(frozen=True)
class Launch:
    command: str | None              # None: read back from the keyboard, the command is host-side


@dataclass
class Profile:
    name: str
    keys: dict = field(default_factory=dict)     # TKey | StdKey -> MacroRef | SingleKey | Launch, file order
    remaps: dict = field(default_factory=dict)   # StdKey -> HID usage it types (Game mode)
    iss: dict = field(default_factory=dict)      # modifier usage -> slot 1-3, ISS_NEXT or ISS_PREV
    macros: dict = field(default_factory=dict)   # name -> Macro
    unknown: frozenset = frozenset()             # read back: parts the keyboard does not return


def merged_iss(own, changes):
    """A profile's Instant Shift with the changes of a set for its slot (None: no changes): a modifier the
    set gives replaces the profile's, ISS_NONE turns it off, the others stay."""
    if not changes:
        return None
    out = dict(own)
    for modifier, target in changes.items():
        if target == ISS_NONE:
            out.pop(modifier, None)
        else:
            out[modifier] = target
    return out


@dataclass
class ProfileSet:
    name: str
    slots: dict = field(default_factory=dict)    # slot 1-3 -> profile file reference
    iss: dict | None = None                      # slot -> {modifier usage: slot or ISS_NONE}, over the profile's
    lights: dict | None = None                   # zone 0-3 -> light; the zones not given stay as they are
