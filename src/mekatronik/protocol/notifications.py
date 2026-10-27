"""Events the keyboard reports on its HID interfaces (protocol docs: device-to-host/81, 82).

Interface 0 (boot keyboard report, 8 bytes): a fake key code in byte 2 for profile, mode and
backlight changes. Byte 0 holds the modifiers held at that moment (Normal mode): an Instant Shift press
is a profile code with its left modifier there (`02 00 f2`), its release the next profile code (`00 00 f1`,
back to the slot before). In Game mode the modifiers go to interface 2: the ISS press reads `00 00 f3`,
like a profile key. Interface 1 (consumer report, 4 bytes): `fd kk` for launch key number kk.
"""
from dataclasses import dataclass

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
        return Notification("launch", report[1])
    return None
