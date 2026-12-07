"""The values of the calls to the program that owns the keyboards (the service mekatronikd on Linux, the
agent on Windows), checked and converted the same way for every channel (D-Bus, the agent's pipe): light
values as strings, profile images and reads as bytes, errors by kind. No GLib here.
"""
from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb
from mekatronik.transport import Busy, DeviceError, NotAnswering, NotAuthorized, UnsupportedFirmware
from mekatronik.transport.common import SlotRead

# error kind -> exception raised by the client; ValueError: the owner refused the values
ERRORS = {"Device": DeviceError, "Busy": Busy, "NotAnswering": NotAnswering,
          "UnsupportedFirmware": UnsupportedFirmware, "NotAuthorized": NotAuthorized,
          "AuthorizationFailed": NotAuthorized, "Invalid": ValueError}
MODES = {"normal": rq.MODE_NORMAL, "game": rq.MODE_GAME}


def error_kind(exception):
    """The kind of an exception raised while serving a call."""
    for name in ("Busy", "NotAnswering", "UnsupportedFirmware", "NotAuthorized"):
        if isinstance(exception, ERRORS[name]):
            return name
    if isinstance(exception, ValueError):
        return "Invalid"
    return "Device"


def exception_for(kind, message):
    """The exception the client raises for an error kind (DeviceError for an unknown one)."""
    return ERRORS.get(kind, DeviceError)(message)


def zones_out(zones):
    """Light values -> strings ("0".."3", "pulse", "off"), checked."""
    rq.light_requests(zones)
    return [str(value) for value in zones]


def zones_in(strings):
    """Strings -> light values, checked (ValueError)."""
    zones = tuple(int(s) if s in ("0", "1", "2", "3") else s for s in strings)
    rq.light_requests(zones)
    return zones


def mode_in(mode):
    if mode not in MODES:
        raise ValueError(f"mode {mode!r}: normal or game")
    return MODES[mode]


def slot_in(slot):
    if slot not in rq.PROFILES:
        raise ValueError(f"slot {slot}")
    return slot


def image_out(image):
    """A whole profile image -> the arguments of WriteSlot after the slot (matrix, index, data, keymap, iss)."""
    return (image.matrix, image.index, image.data, image.keymap or b"", image.iss if image.iss is not None else 0)


def image_in(matrix, index, data, keymap, iss):
    """WriteSlot arguments -> a whole profile image, checked as the direct transport writes it (ValueError)."""
    image = tb.DeviceImage(bytes(matrix), bytes(index), bytes(data), bytes(keymap), iss)
    total, _ = tb.decode_index(image.index)
    if len(image.data) != total or len(image.keymap) != tb.KEYMAP_SIZE:
        raise ValueError("not a whole profile image (data length or key map)")
    if total > tb.DATA_LIMIT:
        raise ValueError(f"{total} bytes of macro data, at most {tb.DATA_LIMIT}")
    return image


def status_out(status):
    """rq.Status -> Status reply values (backlight, zone levels, active profile)."""
    return (status.backlight, bytes(status.zones), status.profile)


def status_in(backlight, zones, profile):
    return rq.Status(backlight, tuple(zones), profile)


def read_out(read):
    """A SlotRead -> ReadSlot reply values."""
    if read.image is None:
        return (read.index, False, b"", b"", b"")
    return (read.index, True, read.image.matrix, read.image.data, read.image.keymap or b"")


def read_in(slot, index, valid, matrix, data, keymap):
    """ReadSlot reply values -> a SlotRead."""
    if not valid:
        return SlotRead(slot, bytes(index), None)
    return SlotRead(slot, bytes(index), tb.DeviceImage(bytes(matrix), bytes(index), bytes(data), bytes(keymap) or None))
