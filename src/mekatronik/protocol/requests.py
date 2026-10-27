"""Vendor control requests on endpoint 0 (protocol docs: host-to-device/README.md).

Only the documented requests exist here: never send anything else, an unexpected request
already hung this firmware.
"""
from dataclasses import dataclass

REQUEST_TYPE_OUT = 0x40  # vendor request to the device, data from the host or none
REQUEST_TYPE_IN = 0xC0   # vendor request to the device, data from the device

SET_MODE = 0x02          # wValue: MODE_NORMAL or MODE_GAME
READ_STATUS = 0x04       # 8 bytes
READ_STATUS05 = 0x05     # 2 bytes, always 01 01
WRITE_INDEX = 0x10       # wIndex profile, 105 bytes
READ_INDEX = 0x11        # wIndex profile, 105 bytes
WRITE_DATA = 0x12        # wValue offset, wIndex profile, up to 4096 bytes
READ_DATA = 0x13         # wValue 0, wIndex profile, up to min(total, 4096) bytes
SELECT_PROFILE = 0x14    # wValue profile
READ_PROFILE = 0x15      # 1 byte
WRITE_KEYMAP = 0x16      # wIndex profile, 63 bytes
READ_KEYMAP = 0x17       # wIndex profile, 40 bytes; right for profile 1 only
WRITE_MATRIX = 0x18      # wIndex profile, 160 bytes
READ_MATRIX = 0x19       # wIndex profile, 160 bytes
SET_ISS = 0x1A           # wValue: Instant Shift keys of the active profile
READ_FIRMWARE = 0x20     # 16 bytes
SET_LIGHT = 0x31         # wValue level, wIndex zone

MODE_NORMAL = 0x0001
MODE_GAME = 0x0003

PROFILES = (1, 2, 3)

FIRMWARE_SIZE = 16       # reply of `20`
STATUS_SIZE = 8          # reply of `04`

FIRMWARE_ID_SIZE = 6     # bytes 0-5 of the `20` reply: product ID and firmware version
# Firmware this tool was tested with: bytes 0-5 of the `20` reply -> version. Any other firmware is
# refused. To try another one on your own risk, add its bytes here.
SUPPORTED_FIRMWARE = {
    bytes.fromhex("525330030135"): "1.35",
}


def firmware_version(reply):
    """The tested version for a `20` reply, or None when this firmware is not supported."""
    return SUPPORTED_FIRMWARE.get(bytes(reply[:FIRMWARE_ID_SIZE]))


LIGHT_ZONES = ("wasd", "arrows", "keypad", "logo")  # wIndex 0-3 of `31`
LIGHT_OFF, LIGHT_PULSE = "off", "pulse"
LIGHT_LEVELS = (0, 1, 2, 3)  # level 0 is dark, but follows the backlight key (off does not)
LOGO = 3
_OFF_FLAG = 0x80
_PULSE_VALUE = 0x0104


def light_request(zone, value):
    """(wValue, wIndex) of the `31` for a zone 0-3: zones 0-2 take off, a level 0-3 or pulse; the logo
    only pulse or off (a level leaves it dark). Off is wValue 0000 with wIndex 80 + zone."""
    if value == LIGHT_OFF:
        return 0x0000, _OFF_FLAG | zone
    if value == LIGHT_PULSE:
        return _PULSE_VALUE, zone
    if zone != LOGO and type(value) is int and value in LIGHT_LEVELS:
        return value, zone
    raise ValueError(f"light of {LIGHT_ZONES[zone]}: {value!r}")


def light_requests(zones):
    """The four `31` for (wasd, arrows, keypad, logo), in that order (as the Windows software)."""
    if len(zones) != len(LIGHT_ZONES):
        raise ValueError(f"{len(zones)} light zones, need {len(LIGHT_ZONES)}")
    return [light_request(zone, value) for zone, value in enumerate(zones)]


def is_light_request(wvalue, windex):
    """Is this one of the `31` forms light_request makes (the only ones this tool sends)?"""
    zone = windex & ~_OFF_FLAG
    if zone not in range(len(LIGHT_ZONES)):
        return False
    if windex & _OFF_FLAG:
        return wvalue == 0
    return wvalue == _PULSE_VALUE or (zone != LOGO and wvalue in LIGHT_LEVELS)


def status_levels(zones):
    """What `04` bytes 4-6 read for zones 0-2 set to these values: off reads 0, pulse 4."""
    return tuple(0 if v == LIGHT_OFF else 4 if v == LIGHT_PULSE else v for v in zones[:LOGO])


@dataclass(frozen=True)
class Status:
    backlight: int      # level 0-4 (4 = pulse): the backlight key's, or of the last `31` to a zone 0-2 on
    zones: tuple        # light level of zones 0-2 (WASD, arrows, keypad 8/4/2/6), 4 = pulse, 0 also when off;
                        # after power-on still the values from before, until the first `14`
    profile: int        # the active profile, 1-3


def parse_status(reply):
    """The 8-byte reply of `04`; bytes 0, 2 and 3 are not known (always 01 01 03)."""
    if len(reply) != STATUS_SIZE:
        raise ValueError(f"status of {len(reply)} bytes, need {STATUS_SIZE}")
    return Status(reply[1], tuple(reply[4:7]), reply[7])
