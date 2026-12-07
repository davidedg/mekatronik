"""Access to the keyboard: `direct` (pyusb control requests, hidraw notifications) talks to the
device from this process; `dbus` is the client of the service (mekatronikd), with the same methods.

DeviceError lives here so that callers can catch it without importing pyusb.
"""


class DeviceError(Exception):
    """The keyboard is missing, not accessible, not supported, or did not answer."""


class Gone(DeviceError):
    """The keyboard is not connected any more (unplugged, or taken away by a virtual machine on suspend)."""


class Busy(DeviceError):
    """A write refused (stall) or not stored within its limit: the slot can be written again."""


class NotAnswering(DeviceError):
    """No answer after a failure: most likely hung (unplug and plug back)."""



class UnsupportedFirmware(DeviceError):
    pass


class NotAuthorized(DeviceError):
    """The service refused the call (polkit, or not the active session of the keyboard's seat)."""
