"""What the service passes on of the keyboard's notifications, and what it keeps of them.

Instant Shift (ISS) events are not passed on: they tell any subscriber when the left Shift/Ctrl/Alt
is pressed. The press is a profile report to the ISS slot, the release the next profile report, back
to the slot before; both are dropped. In Normal mode the press has the left modifier in byte 0; in Game
mode it has none (device capture), but `15` still answers the slot before (device test 2026-10-25),
while after a profile key it answers the new slot: the service reads `15` for each profile report.
The slot an ISS reaches is kept as the slot of the launch keys pressed meanwhile.
"""
from dataclasses import dataclass

UNKNOWN = "unknown"


@dataclass(frozen=True)
class Signal:
    name: str           # Profile, Mode, Backlight, Launch
    signature: str
    values: tuple


class Tracker:
    def __init__(self):
        self.reset(None)

    def reset(self, slot):
        """When the reports start to be read (again): what happened meanwhile was not seen."""
        self.base = slot        # the active slot (profile keys, `14`)
        self.shifted = None     # the slot an ISS key is holding, while held (Normal mode)
        self.mode = UNKNOWN

    def selected(self, slot):
        """The service made a slot active (`14`) -> signals."""
        changed = slot != self.base
        self.base, self.shifted = slot, None
        return [Signal("Profile", "y", (slot,))] if changed else []

    def mode_set(self, mode):
        changed = mode != self.mode
        self.mode = mode
        return [Signal("Mode", "s", (mode,))] if changed else []

    def feed(self, note, active=None):
        """A notification -> the signals to send (none for ISS events). active: `15` read after a profile
        report (None: not known)."""
        if note.kind == "profile":
            if note.instant_shift or (active is not None and active != note.value):
                self.shifted = note.value
                return []
            if self.shifted is not None:
                self.shifted = None
                if note.value == self.base:
                    return []
            if note.value == self.base:
                return []           # no change, nothing to tell
            self.base = note.value
            return [Signal("Profile", "y", (note.value,))]
        if note.kind == "mode":
            return self.mode_set(note.value)
        if note.kind == "backlight":
            return [Signal("Backlight", "y", (note.value,))]
        if note.kind == "launch":
            slot = note.slot or self.shifted or self.base or 0     # the report's own slot first
            return [Signal("Launch", "yy", (slot, note.value))]
        return []
