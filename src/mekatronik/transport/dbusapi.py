"""The D-Bus interface of the service (mekatronikd), shared by the service and its client: names,
introspection, error names; the values are converted by wire.py (tables travel as bytes).

There are no D-Bus properties: their change signal is broadcast, and nothing about the keyboard is sent
to every process on the bus. Signals go to subscribers only (unicast).
"""
from gi.repository import GLib

from mekatronik.transport import wire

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

ERRORS = wire.ERRORS
MODES = wire.MODES
zones_out, zones_in, mode_in, slot_in = wire.zones_out, wire.zones_in, wire.mode_in, wire.slot_in
image_out, image_in, status_out, status_in = wire.image_out, wire.image_in, wire.status_out, wire.status_in
read_out, read_in = wire.read_out, wire.read_in


def error_name(exception):
    """The D-Bus error name for an exception raised while serving a call."""
    return ERROR + wire.error_kind(exception)


def exception_of(name, message):
    """The exception the client raises for a D-Bus error, or None when it is not one of the service's."""
    if not name.startswith(ERROR):
        return None
    return wire.exception_for(name[len(ERROR):], message)


def keyboard_path(port):
    """Object path of the keyboard on a USB port: letters and digits kept, anything else _xx (hex)."""
    return KEYBOARD_PATH + "p" + "".join(c if c.isascii() and c.isalnum() else f"_{ord(c):02x}" for c in port)


def variant(signature, *values):
    return GLib.Variant(f"({signature})", values)
