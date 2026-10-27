"""The keyboards plugged in, from udev: a keyboard is there when its USB device and the hidraw nodes of
its interfaces 0 and 1 are (udev has applied the rules to them: the service may open them).

When the kernel resets the keyboard or configures it again (usbhid error recovery, `authorized` 0 then 1)
the USB device stays but its interfaces, and so the hidraw nodes, go and come back: the keyboard is
then reported removed, and added again once they are back (it may have lost its mode and lights)."""
import logging

import gi

gi.require_version("GUdev", "1.0")
from gi.repository import GUdev  # noqa: E402

import usb.core  # noqa: E402

from mekatronik.transport import direct, hidraw  # noqa: E402

log = logging.getLogger("mekatronik")
VENDOR, PRODUCT = f"{direct.VENDOR_ID:04x}", f"{direct.PRODUCT_ID:04x}"


def usb_parent(device):
    """The USB device (usb_device) a udev device belongs to, or None."""
    while device is not None:
        if device.get_subsystem() == "usb" and device.get_devtype() == "usb_device":
            return device
        device = device.get_parent()
    return None


def is_keyboard(device):
    return device is not None and device.get_sysfs_attr("idVendor") == VENDOR and \
        device.get_sysfs_attr("idProduct") == PRODUCT


class UdevDevices:
    def __init__(self, verbose=False):
        self.verbose = verbose
        self.client = None

    def start(self, added, removed):
        """Calls added(port, direct.Keyboard, seat) for the keyboards there and those plugged later, and
        removed(port), in the thread-default main context of the caller (the udev client is created there)."""
        self.added, self.removed = added, removed
        self.ports = set()
        self.client = GUdev.Client.new(["usb/usb_device", "hidraw"])
        self.client.connect("uevent", self._uevent)
        for device in self.client.query_by_subsystem("usb"):
            if device.get_devtype() == "usb_device" and is_keyboard(device):
                self._check(device)

    def stop(self):
        self.client = None

    def _uevent(self, client, action, device):
        parent = usb_parent(device)
        if parent is None:
            return
        port = parent.get_name()
        if action in ("remove", "unbind") and (device.get_subsystem() == "hidraw" or device is parent):
            if port in self.ports:
                self.ports.discard(port)
                self.removed(port)
            return
        if action in ("add", "change", "bind") and is_keyboard(parent):
            self._check(parent)

    def _check(self, device):
        """Announce a keyboard once its USB device and both hidraw nodes are there."""
        port = device.get_name()
        nodes = hidraw.nodes(port)
        if port in self.ports or set(nodes) != set(hidraw.PARSERS):
            return
        if not all(self._initialized(path) for path in nodes.values()):
            return   # in sysfs already, but udev has not applied its rules yet: its event comes later
        found = [d for d in usb.core.find(find_all=True, idVendor=direct.VENDOR_ID, idProduct=direct.PRODUCT_ID)
                 if direct.port_of(d) == port]
        if not found:
            return
        keyboard = direct.Keyboard(found[0])
        if self.verbose:
            keyboard.log = lambda line, port=port: log.debug("%s %s", port, line)
        self.ports.add(port)
        self.added(port, keyboard, device.get_property("ID_SEAT") or "seat0")

    def _initialized(self, path):
        device = self.client.query_by_device_file(str(path)) if self.client else None
        return device is not None and device.get_is_initialized()

    def open_reports(self, port):
        return hidraw.open_nodes(port)
