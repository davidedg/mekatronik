"""Who may call the service: logind session on the keyboard's seat, then polkit (dbusmock templates)."""
import os
import subprocess
import time

import pytest

pytest.importorskip("gi")
if os.getuid() == 0:
    pytest.skip("the service lets root through: run the tests as a user", allow_module_level=True)
dbusmock = pytest.importorskip("dbusmock")
import dbus  # noqa: E402

from fake_keyboard import FakeKeyboard  # noqa: E402
from mekatronik.service.auth import Authoriser  # noqa: E402
from mekatronik.transport import NotAuthorized  # noqa: E402
from mekatronik.transport import dbus as client  # noqa: E402
from service_harness import FakeDevices, ServiceThread  # noqa: E402
from test_transport import A2, image_of  # noqa: E402

LOGIN = "org.freedesktop.login1.Manager"
SESSION = "/org/freedesktop/login1/session/"


@pytest.fixture(scope="module")
def system_bus():
    dbusmock.DBusTestCase.start_system_bus()
    yield os.environ["DBUS_SYSTEM_BUS_ADDRESS"]
    dbusmock.DBusTestCase.tearDownClass()


@pytest.fixture
def world(system_bus, monkeypatch):
    """logind with session 4 (seat0, active) of this user, polkit allowing what the test says, and the
    service on the same bus with the real Authoriser."""
    from gi.repository import Gio
    monkeypatch.setenv("MEKATRONIK_BUS", "system")
    processes, service = [], None
    try:
        logind, logind_obj = dbusmock.DBusTestCase.spawn_server_template("logind", {}, stdout=subprocess.DEVNULL)
        processes.append(logind)
        polkit, polkit_obj = dbusmock.DBusTestCase.spawn_server_template("polkitd", {}, stdout=subprocess.DEVNULL)
        processes.append(polkit)
        mock = dbus.Interface(logind_obj, dbusmock.MOCK_IFACE)
        bus = dbus.bus.BusConnection(system_bus)
        uid = os.getuid()
        mock.AddSession("4", "seat0", dbus.UInt32(uid), "me", True)
        mock.AddSession("7", "seat1", dbus.UInt32(uid), "me", True)
        mock.AddSession("9", "seat9", dbus.UInt32(uid), "me", True)     # ssh: made seatless below
        # Properties.Set: UpdateProperties of python-dbusmock 0.34 (Debian 13) cannot pass a struct on
        dbus.Interface(bus.get_object("org.freedesktop.login1", f"{SESSION}9"), dbus.PROPERTIES_IFACE).Set(
            "org.freedesktop.login1.Session", "Seat", dbus.Struct(("", dbus.ObjectPath("/"))))
        mock.AddMethod(LOGIN, "GetSessionByPID", "u", "o", f'ret = "{SESSION}4"')
        mock.AddMethod(LOGIN, "GetUserByPID", "u", "o", f'ret = "/org/freedesktop/login1/user/{uid}"')
        polkit_mock = dbus.Interface(polkit_obj, dbusmock.MOCK_IFACE)
        polkit_mock.SetAllowed([f"io.github.davidedg.mekatronik.{a}" for a in ("status", "read", "control", "monitor")])
        fake = FakeKeyboard({1: image_of(A2)}, active=1)
        devices = FakeDevices({"1-1.3": fake})
        system = Gio.DBusConnection.new_for_address_sync(
            system_bus, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        service = ServiceThread(system_bus, devices, Authoriser(system, system))
        yield {"fake": fake, "devices": devices, "logind": mock, "polkit": polkit_mock, "bus": bus, "uid": uid}
    finally:
        if service:
            service.stop()
        for process in processes:
            process.terminate()
            process.wait()


def session_of_pid(world, number):
    world["logind"].AddMethod(LOGIN, "GetSessionByPID", "u", "o", f'ret = "{SESSION}{number}"')


def set_active(world, number, active):
    obj = world["bus"].get_object("org.freedesktop.login1", f"{SESSION}{number}")
    dbus.Interface(obj, dbusmock.MOCK_IFACE).UpdateProperties("org.freedesktop.login1.Session", {"Active": active})


def keyboard():
    keyboards = client.find()
    assert [k.port for k in keyboards] == ["1-1.3"]
    keyboards[0].open()
    return keyboards[0]


def test_active_session_on_the_seat(world):
    kb = keyboard()
    assert kb.active_profile() == 1 and kb.read_slot(1).image
    kb.select(1)
    with pytest.raises(NotAuthorized, match="io.github.davidedg.mekatronik.write"):   # polkit says no
        kb.write_slot(2, image_of(A2), 1)
    world["polkit"].SetAllowed(["io.github.davidedg.mekatronik.status"])
    sent = len(world["fake"].requests)
    with pytest.raises(NotAuthorized, match="mekatronik.read"):
        kb.read_slot(1)
    assert len(world["fake"].requests) == sent      # refused before anything reaches the keyboard


def test_inactive_session(world):
    kb = keyboard()
    set_active(world, 4, False)
    with pytest.raises(NotAuthorized, match="active session on seat seat0"):
        kb.active_profile()
    set_active(world, 4, True)
    assert kb.active_profile() == 1


def test_other_seat_sees_no_keyboard(world):
    kb = keyboard()
    session_of_pid(world, 7)          # active, but on seat1: the keyboard is on seat0
    assert client.find() == []
    with pytest.raises(NotAuthorized, match="seat0"):
        kb.active_profile()


def test_no_seat_refused(world):
    session_of_pid(world, 9)          # ssh: a session without a seat
    with pytest.raises(NotAuthorized, match="active session on a seat"):
        client.find()


def test_outside_any_session_uses_the_display_session(world):
    """Plasma starts the programs outside the login session: the user's display session counts."""
    world["logind"].AddMethod(LOGIN, "GetSessionByPID", "u", "o",
                              'raise dbus.exceptions.DBusException("no session", '
                              'name="org.freedesktop.login1.NoSessionForPID")')
    user = world["bus"].get_object("org.freedesktop.login1", f"/org/freedesktop/login1/user/{world['uid']}")
    dbus.Interface(user, dbus.PROPERTIES_IFACE).Set("org.freedesktop.login1.User", "Display",
                                                    dbus.Struct(("4", dbus.ObjectPath(f"{SESSION}4"))))
    assert keyboard().active_profile() == 1
    dbus.Interface(user, dbus.PROPERTIES_IFACE).Set("org.freedesktop.login1.User", "Display",
                                                    dbus.Struct(("", dbus.ObjectPath("/"))))
    with pytest.raises(NotAuthorized, match="no graphical or console session"):
        client.find()


def test_notifications_stop_while_the_session_is_inactive(world):
    """A user switch: the session of the subscriber is no longer the active one, it hears nothing."""
    import threading
    kb = keyboard()
    got = []

    def listen():
        for note in client.notifications(kb):
            got.append((note.kind, note.value))
            if len(got) == 2:
                return
    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    time.sleep(0.5)
    devices = world["devices"]
    devices.send("1-1.3", 0, "00 00 f8 00 00 00 00 00")
    time.sleep(0.3)
    set_active(world, 4, False)
    devices.send("1-1.3", 0, "00 00 fa 00 00 00 00 00")       # not heard
    time.sleep(0.3)
    set_active(world, 4, True)
    devices.send("1-1.3", 0, "00 00 f9 00 00 00 00 00")
    thread.join(5)
    assert got == [("mode", "game"), ("mode", "normal")]
