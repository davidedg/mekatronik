"""The udev source: keyboards announced once complete, removed when the device or a hidraw node goes."""
import pytest

pytest.importorskip("gi")
try:
    from mekatronik.transport import udev
except ValueError:          # no GUdev typelib
    pytest.skip("GUdev not installed", allow_module_level=True)

from fake_keyboard import FakeKeyboard  # noqa: E402


class Device:
    def __init__(self, subsystem, name, devtype=None, parent=None, attrs=None):
        self.subsystem, self.name, self.devtype, self.parent, self.attrs = subsystem, name, devtype, parent, attrs or {}

    def get_subsystem(self):
        return self.subsystem

    def get_devtype(self):
        return self.devtype

    def get_parent(self):
        return self.parent

    def get_name(self):
        return self.name

    def get_sysfs_attr(self, name):
        return self.attrs.get(name)

    def get_property(self, name):
        return None


def test_reset_is_a_removal_then_an_addition(monkeypatch):
    nodes = {}
    monkeypatch.setattr(udev.hidraw, "nodes", lambda port: dict(nodes))
    fake = FakeKeyboard(port=(2,))
    fake.bus = 2
    monkeypatch.setattr(udev.usb.core, "find", lambda **kw: [fake])
    events = []
    source = udev.UdevDevices()
    monkeypatch.setattr(source, "_initialized", lambda path: path not in pending)
    pending = set()
    source.added, source.removed, source.ports = (lambda port, kb, seat: events.append(("added", port, seat)),
                                                  lambda port: events.append(("removed", port)), set())
    usb_device = Device("usb", "2-2", "usb_device", attrs={"idVendor": "060b", "idProduct": "5253"})
    interface = Device("usb", "2-2:1.0", "usb_interface", parent=usb_device)
    hidraw0, hidraw1 = Device("hidraw", "hidraw1", parent=interface), Device("hidraw", "hidraw2", parent=interface)
    source._uevent(None, "add", usb_device)
    nodes[0] = "/dev/hidraw1"
    source._uevent(None, "add", hidraw0)
    assert events == []                                  # interface 1 not there yet
    nodes[1] = "/dev/hidraw2"
    pending.add("/dev/hidraw2")                          # in sysfs, rules not applied yet
    source._uevent(None, "change", usb_device)
    assert events == []
    pending.clear()
    source._uevent(None, "add", hidraw1)
    assert events == [("added", "2-2", "seat0")]
    source._uevent(None, "remove", hidraw0)              # reset: the interfaces go, the device stays
    source._uevent(None, "remove", hidraw1)
    assert events[1:] == [("removed", "2-2")]
    source._uevent(None, "add", hidraw0)
    source._uevent(None, "add", hidraw1)
    assert events[2:] == [("added", "2-2", "seat0")]
    source._uevent(None, "remove", usb_device)           # unplugged
    assert events[3:] == [("removed", "2-2")]
    other = Device("usb", "1-1", "usb_device", attrs={"idVendor": "046d", "idProduct": "c52b"})
    source._uevent(None, "add", other)
    assert len(events) == 4
