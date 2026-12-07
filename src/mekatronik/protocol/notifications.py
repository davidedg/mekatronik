"""Events the keyboard reports on its HID interfaces (protocol docs: device-to-host/81, 82).

Interface 0 (boot keyboard report, 8 bytes): a fake key code in byte 2 for profile, mode and
backlight changes. Byte 0 holds the modifiers held at that moment (Normal mode): an Instant Shift press
is a profile code with its left modifier there (`02 00 f2`), its release the next profile code (`00 00 f1`,
back to the slot before). In Game mode the modifiers go to interface 2: the ISS press reads `00 00 f3`,
like a profile key. Interface 1 (consumer report, 4 bytes): `fd nn` for a launch key, nn the number byte
written in the slot: the key number, and the slot when this tool wrote it (protocol/tables.launch_data).
"""
from dataclasses import dataclass

from mekatronik.protocol.tables import launch_number

PROFILE_CODES = {0xF1: 1, 0xF2: 2, 0xF3: 3}
MODE_CODES = {0xF8: "game", 0xF9: "normal"}
BACKLIGHT_CODES = {0xFA + level: level for level in range(5)}
LAUNCH_USAGE_LOW = 0xFD


LEFT_MODIFIERS = 0x07  # left Ctrl, Shift, Alt: the Instant Shift keys


@dataclass(frozen=True)
class Notification:
    kind: str           # "profile", "mode", "backlight", "launch"
    value: int | str    # profile 1-3, "game"/"normal", level 0-4, key number 1-20
    modifiers: int = 0  # byte 0 of a profile report (Normal mode)
    slot: int | None = None   # launch: the slot the key belongs to, when its report says it

    @property
    def instant_shift(self):
        """A profile report sent while a left modifier is held: an Instant Shift press."""
        return self.kind == "profile" and bool(self.modifiers & LEFT_MODIFIERS)


def parse_boot_report(report):
    """A notification from an interface 0 report, or None for an ordinary key report."""
    if len(report) < 3:
        return None
    code = report[2]
    if code in PROFILE_CODES:
        return Notification("profile", PROFILE_CODES[code], report[0])
    if code in MODE_CODES:
        return Notification("mode", MODE_CODES[code])
    if code in BACKLIGHT_CODES:
        return Notification("backlight", BACKLIGHT_CODES[code])
    return None


def parse_consumer_report(report):
    """A launch notification from an interface 1 report, or None (media keys, release)."""
    if len(report) >= 2 and report[0] == LAUNCH_USAGE_LOW and report[1]:
        key, slot = launch_number(report[1])
        return Notification("launch", key, slot=slot)
    return None


def status_notes(before, after):
    """The notifications a change of the `04` status means, where the reports of interface 0 cannot be read
    (Windows: kbdhid drops the fake key codes). before, after: requests.Status. The profile byte changes
    with the active slot; the backlight key changes the level byte and the three zones (Game mode leaves
    no trace: no mode notification). The tool's own `31` and `14` change them too: compare only reads
    taken after the tool's last write (transport/poller.py)."""
    notes = []
    if after.profile != before.profile:
        notes.append(Notification("profile", after.profile))
    if after.backlight != before.backlight or after.zones != before.zones:
        notes.append(Notification("backlight", after.backlight))
    return notes
