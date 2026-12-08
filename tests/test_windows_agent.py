"""The Windows agent's parts: `04` polling (profile and backlight changes, the tool's own writes not taken
for keys), media keys, launch commands, the typing's interface, and the Windows source of keyboards
(on Windows only: it needs winreg)."""
import errno
import sys
import threading

import pytest
import usb.core

from fake_keyboard import Clock, FakeKeyboard
from mekatronik.model.tracker import Tracker
from mekatronik.protocol import requests as rq
from mekatronik.protocol.notifications import Notification, status_notes
from mekatronik.transport import direct
from mekatronik.transport.poller import Poller, Watched

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def watched(fake=None):
    clock = Clock()
    keyboard = direct.Keyboard(fake or FakeKeyboard(), sleep=clock.sleep, clock=clock)
    keyboard.open()
    return Watched(keyboard, threading.Lock())


def test_status_notes():
    before = rq.Status(3, (3, 3, 3), 1)
    assert status_notes(before, before) == []
    assert status_notes(before, rq.Status(3, (3, 3, 3), 2)) == [Notification("profile", 2)]
    assert status_notes(before, rq.Status(4, (4, 4, 4), 1)) == [Notification("backlight", 4)]
    assert status_notes(before, rq.Status(3, (1, 1, 1), 1)) == [Notification("backlight", 3)]   # zones alone


def test_first_poll_is_the_base():
    w = watched()
    assert w.poll() == []
    assert w.poll() == []


def test_backlight_key_and_profile_key():
    w = watched()
    w.poll()
    w._keyboard.dev.status[1] = 4
    w._keyboard.dev.status[4:7] = b"\x04\x04\x04"
    assert w.poll() == [(Notification("backlight", 4), None)]
    w._keyboard.dev.active = 2
    assert w.poll() == [(Notification("profile", 2), 2)]
    assert w.poll() == []


def test_own_writes_are_not_keys():
    """Lights and a profile chosen by the program: `04` read again after them, nothing to tell."""
    w = watched()
    w.poll()
    w.set_lights((rq.LIGHT_OFF, 1, 2, rq.LIGHT_PULSE))
    w.select(3)
    assert w.poll() == []


def test_launch_slot_from_the_report():
    """`04` keeps the active slot during an Instant Shift (tried): the launch report's own slot tells it
    (slots written by this tool); without one, the active slot."""
    tracker = Tracker()
    tracker.reset(1)
    assert tracker.feed(Notification("launch", 4, slot=2))[0].values == (2, 4)
    assert tracker.feed(Notification("launch", 4))[0].values == (1, 4)


def test_holding_during_suspend():
    w = watched()
    w.poll()
    w.holding = True
    w._keyboard.dev.status[1] = 0           # power-on lights after resume
    assert w.poll() == []
    w.holding = False
    assert w.poll() == []                  # a new first read
    assert w.last.backlight == 0


def test_poller_reports_and_stops():
    w = watched()
    got, done = [], threading.Event()

    def notes(found):
        got.extend(found)
        done.set()
    poller = Poller(w, notes, lambda why: None, interval=0.01)
    poller.start()
    while w.last is None:
        pass
    w._keyboard.dev.active = 2
    assert done.wait(2)
    poller.stop()
    poller.join(2)
    assert got[0][0] == Notification("profile", 2)


def test_poller_gives_up_on_a_dead_keyboard():
    fake = FakeKeyboard()
    w = watched(fake)
    w._keyboard.sleep = lambda s: None
    t = [0.0]

    def clock():
        t[0] += 1
        return t[0]
    w._keyboard.clock = clock
    failed = threading.Event()
    fake.errno = errno.EPIPE
    poller = Poller(w, lambda n: None, lambda why: failed.set(), interval=0.01)
    poller.start()
    assert failed.wait(5)


# --- media keys and launch commands (no Windows call) ---------------------------------------------------
def test_media_changes():
    media = pytest.importorskip("mekatronik.agent.win.media")
    held, keys = media.changes(set(), bytes.fromhex("e9 00 00 00"))
    assert keys == [(0xAF, False)] and held == {0xE9}
    held, keys = media.changes(held, bytes.fromhex("e9 00 cd 00"))
    assert keys == [(0xB3, False)]
    held, keys = media.changes(held, bytes(4))
    assert sorted(keys) == [(0xAF, True), (0xB3, True)] and held == set()
    sent = []
    keys = media.MediaKeys(send=lambda vk, up: sent.append((vk, up)))
    keys.feed(bytes.fromhex("e2 00 00 00"))
    keys.feed(bytes(4))
    assert sent == [(0xAD, False), (0xAD, True)]



def test_volume_keys_repeat_while_held():
    """One report while a volume key is held: repeated at the keyboard's speed; mute is not."""
    import time
    media = pytest.importorskip("mekatronik.agent.win.media")
    sent = []
    keys = media.MediaKeys(send=lambda vk, up: sent.append((vk, up)), timing=lambda: (0.05, 0.02))
    keys.feed(bytes.fromhex("e9 00 00 00"))
    time.sleep(0.15)
    keys.feed(bytes(4))
    count = len(sent)
    time.sleep(0.08)
    assert sent[0] == (0xAF, False) and sent[-1] == (0xAF, True) and count == len(sent)
    assert sum(1 for k in sent if k == (0xAF, False)) >= 3
    sent.clear()
    keys.feed(bytes.fromhex("e2 00 00 00"))
    time.sleep(0.1)
    keys.feed(bytes(4))
    assert sent == [(0xAD, False), (0xAD, True)]

def test_launch_command_line():
    from mekatronik.agent.win import launch
    assert launch.command_line('  "C:\\Program Files\\App\\app.exe" --x  ') == '"C:\\Program Files\\App\\app.exe" --x'
    with pytest.raises(ValueError):
        launch.command_line("   ")
    started, opened = [], []

    def popen(line, **kw):
        started.append(line)
        if "doc" in line:
            e = OSError("not a program")
            e.winerror = 193
            raise e
    launch.run("notepad.exe C:\\a.txt", popen=popen, startfile=opened.append)
    launch.run('"C:\\doc.pdf"', popen=popen, startfile=opened.append)
    assert started == ["notepad.exe C:\\a.txt", '"C:\\doc.pdf"'] and opened == ["C:\\doc.pdf"]
    with pytest.raises(OSError):
        e = OSError("other")
        e.winerror = 1450
        launch.run("x", popen=lambda *a, **k: (_ for _ in ()).throw(e), startfile=opened.append)


def test_agent_passes_the_command_line_on(tmp_path, monkeypatch):
    """With Windows' parse the core runs the line as kept (no POSIX splitting)."""
    from mekatronik.agent.core import Agent
    from mekatronik.agent.win import launch
    from mekatronik.storage import state
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    ran = []
    agent = Agent(lambda *a, **k: None, lambda fn, done: done(fn(), None), lambda ms, fn: (lambda: None),
                  lambda: False, run=ran.append, parse=launch.command_line)
    state.record("1-3", 1, "ok", profile="p", launch={13: '"C:\\Program Files\\x.exe" a\\b'})
    agent.event("1-3", "launch", 13, slot=1)
    assert ran == ['"C:\\Program Files\\x.exe" a\\b']


def test_mode_of_device():
    session = pytest.importorskip("mekatronik.agent.win.session")
    base = "\\\\?\\HID#VID_060B&PID_5253&MI_0{}#7&1b2c&0&0000#{{884b96c3-56ef-11d1-bc8c-00a0c91405dd}}"
    assert session.mode_of_device(base.format(0)) == "normal"
    assert session.mode_of_device(base.format(2)) == "game"
    assert session.mode_of_device(base.format(1)) is None
    assert session.mode_of_device("\\\\?\\HID#VID_046D&PID_C31C&MI_00#x") is None



def test_tray_entry_path():
    trayicon = pytest.importorskip("mekatronik.agent.win.trayicon")
    folders = {"{6D809377-6AF0-444B-8957-A3773F02200E}": "C:\\Program Files"}.get
    assert trayicon.expand("{6D809377-6AF0-444B-8957-A3773F02200E}\\Python313\\pythonw.exe", folders).replace(
        "/", "\\") == "C:\\Program Files\\Python313\\pythonw.exe"
    assert trayicon.expand("C:\\x\\a.exe", folders) == "C:\\x\\a.exe"
    assert trayicon.expand("{00000000-0000-0000-0000-000000000000}\\a.exe", lambda g: None).startswith("{0000")


@windows_only
def test_session_info_layout():
    """WTSINFOEXW: Level, then the union at offset 8 (64-bit members); SessionFlags 8 bytes into it."""
    session = pytest.importorskip("mekatronik.agent.win.session")
    assert session._WTSINFOEX.Data.offset == 8
    assert session._WTSINFOEX_LEVEL1.SessionFlags.offset == 8

# --- the Windows source (winreg, cfgmgr32) ---------------------------------------------------------------
class FakeReader:
    def __init__(self, dev, port, on_report, on_end):
        self.on_report, self.on_end = on_report, on_end
        self.stopped = False
        self.done = threading.Event()

    def start(self):
        if getattr(self, "refuse", None):
            raise usb.core.USBError("Access denied", errno=errno.EACCES)

    def stop(self):
        self.stopped = True
        self.done.set()
        self.on_end(None)

    def join(self, timeout=None):
        pass


class Events:
    def __init__(self):
        self.calls = []

    def added(self, keyboard):
        self.calls.append(("added", keyboard.port))

    def removed(self, port):
        self.calls.append(("removed", port))

    def event(self, port, kind, value, slot=None):
        self.calls.append((kind, value, slot))

    def mode_known(self, port, mode):
        self.calls.append(("mode known", mode))


@windows_only
def test_source_follows_the_keyboards(monkeypatch):
    from mekatronik.transport import winsources
    monkeypatch.setattr(winsources, "Reader", FakeReader)
    monkeypatch.setattr(winsources, "SETTLE_S", 0)
    present = [direct.Keyboard(FakeKeyboard())]
    events = Events()
    source = winsources.WinDirectSource(events, lambda fn, *a: fn(*a), find=lambda: list(present),
                                        driver_nodes=lambda: [], notifications=None)
    port = present[0].port
    source._look()
    assert events.calls == [("added", port)]
    entry = source.keyboards[port]
    entry.poller.stop()
    source._report(port, entry, bytes.fromhex("fd 0d 00 00"))
    assert events.calls[-1] == ("launch", 13, 1)
    source.mode_seen("game")                 # the first typing seen: found out, not changed
    source.mode_seen("game")
    source.mode_seen("normal")
    assert events.calls[-2:] == [("mode known", "game"), ("mode", "normal", None)]
    present.clear()
    source._look()
    assert events.calls[-1] == ("removed", port) and not source.keyboards


@windows_only
def test_source_tries_again_a_keyboard_that_went_away(monkeypatch):
    # seen on the VM (2026-12-06): plugged into a new port, the bind task changed IF1's driver while the
    # agent opened it (request failed, No such device); the port stayed and was never tried again
    from mekatronik.transport import winsources
    monkeypatch.setattr(winsources, "Reader", FakeReader)
    keyboard = direct.Keyboard(FakeKeyboard())
    failures = [usb.core.USBError("No such device (it may have been disconnected)", errno=errno.ENODEV),
                usb.core.USBError("Pipe error", errno=errno.EPIPE)]
    real_open = keyboard.open

    def flaky_open():
        if failures:
            raise failures.pop(0)
        real_open()
    keyboard.open = flaky_open
    events = Events()
    source = winsources.WinDirectSource(events, lambda fn, *a: fn(*a), find=lambda: [keyboard],
                                        driver_nodes=lambda: [], notifications=None)
    source._look()
    assert keyboard.port in source._busy and not events.calls          # tried again every RETRY_S
    source._look()
    assert keyboard.port in source._failed and not events.calls        # another error: waits...
    source._look()
    assert not events.calls
    source._device_changed()                                           # ...for a device notification
    source._look()
    assert events.calls == [("added", keyboard.port)]
    source.keyboards[keyboard.port].poller.stop()


@windows_only
def test_source_reports_a_port_without_winusb(monkeypatch):
    from mekatronik.transport import windriver, winsources
    node = windriver.Node("USB\\VID_060B&PID_5253&MI_01\\8&1", "HidUsb", "Port_#0002.Hub_#0004", True)
    told = []
    now = [100.0]
    monkeypatch.setattr(winsources.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: True)
    source = winsources.WinDirectSource(Events(), lambda fn, *a: fn(*a), find=lambda: [],
                                        driver_nodes=lambda: [node], unbound=told.append, notifications=None)
    source._look()
    assert told == []                       # the bind task may still bind it
    now[0] += winsources.UNBOUND_WAIT_S
    source._look()
    source._look()
    assert told == [[node]]
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: False)      # no bind task: told at once
    told.clear()
    source = winsources.WinDirectSource(Events(), lambda fn, *a: fn(*a), find=lambda: [],
                                        driver_nodes=lambda: [node], unbound=told.append, notifications=None)
    source._look()
    assert told == [[node]]


# --- on-screen display ---------------------------------------------------
def test_osd_replaces_its_text(qtbot):
    from PySide6.QtGui import QIcon
    from mekatronik.agent.win.osd import Osd
    osd = Osd(QIcon())
    qtbot.addWidget(osd)
    osd.show_text("MEKA G-Unit", "Profile 2")
    osd.show_text("MEKA G-Unit", "Profile 3")
    assert osd.isVisible() and osd.text == "Profile 3" and osd.timer.isActive()
    osd.grab()                                                        # paints
    osd.timer.timeout.emit()
    assert not osd.isVisible()


@windows_only
def test_winusb_driver_chosen_by_id():
    """The generic driver of winusb.inf is chosen by its hardware ID: its name is translated (seen on an Italian
    Windows, 2026-12-07: no 'WinUsb Device' in the list, the keyboard was not set up)."""
    import ctypes
    from mekatronik.transport import windriver
    italian = [("Dispositivo WinUsb", "USB\\MS_COMP_WINUSB"), ("Dispositivo ADB", "USB\\Class_FF&SubClass_42")]
    assert windriver.pick_driver(italian) == 0
    assert windriver.pick_driver(list(reversed(italian))) == 1
    assert windriver.pick_driver([("Other", ""), ("WinUsb Device", "")]) == 1        # no ID read: by the name
    assert windriver.pick_driver([("Other", "USB\\X")]) is None and windriver.pick_driver([]) is None
    assert ctypes.sizeof(windriver._DRVDETAIL) == 1584                               # what SetupAPI checks (x64)


@windows_only
def test_agent_does_not_stay_elevated(monkeypatch):
    from mekatronik.agent.win import elevation, main
    started = []
    monkeypatch.setattr(main, "_logging", lambda verbose: None)
    monkeypatch.setattr(main.session, "first_instance", lambda: pytest.fail("the elevated agent went on"))
    monkeypatch.setattr(elevation, "system", lambda: False)
    monkeypatch.setattr(elevation, "desktop", lambda: True)
    monkeypatch.setattr(elevation, "elevated", lambda: True)
    monkeypatch.setattr(elevation, "start_as_desktop_user", lambda command: started.append(command))
    assert main.main(["--verbose"]) == 0
    assert started == [elevation.own_command("--as-user", "--verbose")]

    def no_desktop(command):
        raise OSError("no desktop in this session")
    monkeypatch.setattr(elevation, "start_as_desktop_user", no_desktop)
    assert main.main([]) == 1
    monkeypatch.setattr(elevation, "system", lambda: True)       # SYSTEM: never, also when told --as-user
    assert main.main(["--as-user"]) == 1
    monkeypatch.setattr(elevation, "system", lambda: False)
    monkeypatch.setattr(elevation, "desktop", lambda: False)     # a service, ssh
    assert main.main(["--as-user"]) == 1


@windows_only
def test_elevation_is_read():
    from mekatronik.agent.win import elevation
    assert isinstance(elevation.elevated(), bool)
    assert elevation.system() is False
    assert isinstance(elevation.desktop(), bool)
