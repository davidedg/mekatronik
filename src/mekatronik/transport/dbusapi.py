"""The D-Bus interface of the service (mekatronikd), shared by the service and its client: names,
introspection, error names, and the conversion of the values (tables travel as bytes).

There are no D-Bus properties: their change signal is broadcast, and nothing about the keyboard is sent
to every process on the bus. Signals go to subscribers only (unicast).
"""
from gi.repository import GLib

from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb
from mekatronik.transport import Busy, DeviceError, NotAnswering, NotAuthorized, UnsupportedFirmware
from mekatronik.transport.common import SlotRead

NAME = "io.github.davidedg.Mekatronik1"
MANAGER_PATH = "/io/github/davidedg/Mekatronik1"
KEYBOARD_PATH = MANAGER_PATH + "/keyboard/"
MANAGER = NAME + ".Manager"
KEYBOARD = NAME + ".Keyboard"
ERROR = NAME + ".Error."

XML = f"""<node>
  <interface name="{MANAGER}">
    <method name="ListKeyboards"><arg type="a(os)" direction="out"/></method>
    <method name="Subscribe"/>
    <method name="Unsubscribe"/>
    <signal name="KeyboardAdded"><arg type="o"/><arg type="s"/></signal>
    <signal name="KeyboardRemoved"><arg type="o"/><arg type="s"/></signal>
  </interface>
  <interface name="{KEYBOARD}">
    <method name="Info"><arg type="s" direction="out"/><arg type="s" direction="out"/>
      <arg type="s" direction="out"/></method>
    <method name="ActiveSlot"><arg type="y" direction="out"/></method>
    <method name="Mode"><arg type="s" direction="out"/></method>
    <method name="Status"><arg type="y" direction="out"/><arg type="ay" direction="out"/>
      <arg type="y" direction="out"/></method>
    <method name="ReadIndex"><arg type="y" direction="in"/><arg type="ay" direction="out"/></method>
    <method name="ReadSlot"><arg type="y" direction="in"/><arg type="ay" direction="out"/>
      <arg type="b" direction="out"/><arg type="ay" direction="out"/><arg type="ay" direction="out"/>
      <arg type="ay" direction="out"/></method>
    <method name="WriteSlot"><arg type="y" direction="in"/><arg type="ay" direction="in"/>
      <arg type="ay" direction="in"/><arg type="ay" direction="in"/><arg type="ay" direction="in"/>
      <arg type="q" direction="in"/><arg type="y" direction="in"/><arg type="as" direction="out"/></method>
    <method name="Select"><arg type="y" direction="in"/></method>
    <method name="SetMode"><arg type="s" direction="in"/></method>
    <method name="SetLights"><arg type="as" direction="in"/><arg type="as" direction="out"/></method>
    <method name="Answers"><arg type="b" direction="out"/></method>
    <signal name="Profile"><arg type="y"/></signal>
    <signal name="Mode"><arg type="s"/></signal>
    <signal name="Backlight"><arg type="y"/></signal>
    <signal name="Launch"><arg type="y"/><arg type="y"/></signal>
  </interface>
</node>"""

# polkit action of each method (Unsubscribe needs none)
ACTION_PREFIX = "io.github.davidedg.mekatronik."
ACTIONS = {
    "ListKeyboards": "status", "Info": "status", "ActiveSlot": "status", "Mode": "status", "Status": "status",
    "ReadIndex": "status", "Answers": "status",
    "ReadSlot": "read",
    "WriteSlot": "write",
    "Select": "control", "SetMode": "control", "SetLights": "control",
    "Subscribe": "monitor",
}

# error name -> exception raised by the client; ValueError: the service refused the values
ERRORS = {"Device": DeviceError, "Busy": Busy, "NotAnswering": NotAnswering,
          "UnsupportedFirmware": UnsupportedFirmware, "NotAuthorized": NotAuthorized,
          "AuthorizationFailed": NotAuthorized, "Invalid": ValueError}
MODES = {"normal": rq.MODE_NORMAL, "game": rq.MODE_GAME}


def error_name(exception):
    """The D-Bus error name for an exception raised while serving a call."""
    for name in ("Busy", "NotAnswering", "UnsupportedFirmware", "NotAuthorized"):
        if isinstance(exception, ERRORS[name]):
            return ERROR + name
    if isinstance(exception, ValueError):
        return ERROR + "Invalid"
    return ERROR + "Device"


def exception_of(name, message):
    """The exception the client raises for a D-Bus error, or None when it is not one of the service's."""
    if not name.startswith(ERROR):
        return None
    return ERRORS.get(name[len(ERROR):], DeviceError)(message)


def keyboard_path(port):
    """Object path of the keyboard on a USB port: letters and digits kept, anything else _xx (hex)."""
    return KEYBOARD_PATH + "p" + "".join(c if c.isascii() and c.isalnum() else f"_{ord(c):02x}" for c in port)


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


def variant(signature, *values):
    return GLib.Variant(f"({signature})", values)
