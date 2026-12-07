"""The agent's pipe: the messages (everywhere), and on Windows the whole way: client -> pipe -> the agent's
service -> the fake keyboard, the signals to a subscriber, errors, a client of another pipe name."""
import sys
import threading
import time
import uuid

import pytest

from fake_keyboard import Clock, FakeKeyboard
from mekatronik.model.codec import build_image
from mekatronik.model.profile import Profile
from mekatronik.transport import DeviceError, direct, winpipe

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def test_messages():
    message = {"id": 3, "method": "WriteSlot", "port": "2-6", "args": [1, b"\x00\xff", (1, 2), "x"]}
    line = winpipe.encode(message)
    assert line.endswith(b"\n") and b"\n" not in line[:-1]
    assert winpipe.decode(line[:-1]) == {"id": 3, "method": "WriteSlot", "port": "2-6",
                                         "args": [1, b"\x00\xff", [1, 2], "x"]}
    with pytest.raises(ValueError):
        winpipe.decode(b"[1, 2]")
    with pytest.raises(ValueError):
        winpipe.decode(b"{not json")


class Recorder:
    def __init__(self):
        self.calls = []

    def added(self, keyboard):
        self.calls.append(("added", keyboard.port))

    def removed(self, port):
        self.calls.append(("removed", port))

    def event(self, port, kind, value, slot=None):
        self.calls.append((kind, value))

    def mode_known(self, port, mode):
        pass


@pytest.fixture
def agent(monkeypatch):
    """The agent's side on a pipe of its own: a WinDirectSource on a fake keyboard, the PipeService."""
    from mekatronik.agent.win.pipeserver import PipeService
    from mekatronik.transport import pipeclient, winsources
    from test_windows_agent import FakeReader
    monkeypatch.setattr(winsources, "Reader", FakeReader)
    clock = Clock()
    keyboard = direct.Keyboard(FakeKeyboard(), sleep=clock.sleep, clock=clock)
    main = []                               # the "main thread": run what is posted when the test asks

    def post(fn, *args):
        main.append((fn, args))
    recorder = Recorder()
    source = winsources.WinDirectSource(recorder, post, find=lambda: [keyboard], driver_nodes=lambda: [],
                                        notifications=None)
    source._look()

    def run_posted():
        while main:
            fn, args = main.pop(0)
            fn(*args)
    run_posted()                            # added
    source.keyboards[keyboard.port].poller.stop()
    quits = []
    name = winpipe.PREFIX + "test." + uuid.uuid4().hex
    service = PipeService(source, quit=lambda: quits.append(True),
                          server=lambda serve: winpipe.Server(serve, name=name))
    service.start()
    monkeypatch.setattr(pipeclient, "NAME", name)
    yield pipeclient, source, service, keyboard, run_posted, quits
    service.close()


@windows_only
def test_calls_through_the_pipe(agent):
    pipeclient, source, service, keyboard, run_posted, quits = agent
    assert pipeclient.running()
    found = pipeclient.find()
    assert [k.port for k in found] == [keyboard.port]
    client = found[0]
    assert client.open() == keyboard.firmware and client.via == "service"
    assert client.active_profile() == 1
    assert client.status() == keyboard.status()
    image = build_image(Profile("empty"), 2, iss={})[0]
    client.write_slot(2, image, 1)
    assert client.verify_slot(2, image) == []
    client.set_lights((1, 2, 3, "pulse"))
    assert client.verify_lights((1, 2, 3, "pulse")) == []
    with pytest.raises(ValueError):
        client.select(7)
    other = pipeclient.Keyboard(client.connection, "9-9")
    with pytest.raises(DeviceError, match="unplugged"):
        other.active_profile()
    pipeclient.quit_agent()
    run_posted()
    assert quits == [True]


@windows_only
def test_signals_to_subscribers(agent):
    pipeclient, source, service, keyboard, run_posted, quits = agent
    got, ended = [], threading.Event()
    stop = pipeclient.signals(lambda name, port, args: got.append((name, port, args)), lambda why: ended.set())
    time.sleep(0.3)                      # subscribed
    client = pipeclient.find()[0]
    client.open()
    client.select(2)
    run_posted()                         # the tracker in the main thread: Profile 2 -> the agent's handler
    service.event(keyboard.port, "profile", 2)      # as the agent's Handler passes it on
    service.event(keyboard.port, "launch", 4, 2)
    deadline = time.monotonic() + 3
    while len(got) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert got[:2] == [("Profile", keyboard.port, [2]), ("Launch", keyboard.port, [2, 4])]
    stop()
    assert not ended.is_set()


@windows_only
def test_no_agent():
    from mekatronik.transport import pipeclient
    name = winpipe.PREFIX + "none." + uuid.uuid4().hex
    old, pipeclient.NAME = pipeclient.NAME, name
    try:
        assert not pipeclient.running()
        with pytest.raises(DeviceError, match="not running"):
            pipeclient.find()
    finally:
        pipeclient.NAME = old


@windows_only
def test_name_taken():
    name = winpipe.PREFIX + "taken." + uuid.uuid4().hex
    first = winpipe.Server(lambda channel: None, name=name)
    try:
        with pytest.raises(OSError, match="already served"):
            winpipe.Server(lambda channel: None, name=name)
    finally:
        first.close()


@windows_only
def test_gui_through_the_agent(agent, qtbot, tmp_path, monkeypatch):
    # the configuration program on Windows: the keyboards from the agent's pipe (PipeSource), read through it
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from mekatronik.gui.device import Devices
    from mekatronik.gui.window import Window
    pipeclient, source, service, keyboard, run_posted, quits = agent
    devices = Devices(False)
    window = Window(devices, None, False)
    qtbot.addWidget(window)
    devices.start()
    qtbot.waitUntil(lambda: keyboard.port in devices.keyboards, timeout=5000)
    qtbot.waitUntil(lambda: devices.keyboards[keyboard.port].read_at != "", timeout=10000)
    shown = devices.keyboards[keyboard.port]
    assert shown.firmware == keyboard.firmware and shown.active == 1 and not shown.error
    assert window.agent.running
    devices.select(keyboard.port, 2)
    qtbot.waitUntil(lambda: bool(_posted(run_posted)), timeout=3000)
    window.close()


def _posted(run_posted):
    run_posted()
    return True


@windows_only
def test_gui_without_the_agent(qtbot, tmp_path, monkeypatch):
    # no agent (conftest points the client at a pipe nobody serves): the window says so, not "not connected"
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from mekatronik.gui.device import Devices
    from mekatronik.gui.window import Window
    devices = Devices(False)
    window = Window(devices, None, False)
    qtbot.addWidget(window)
    assert window.through_agent and not window.agent_running
    assert window.port.text() == "keyboard not reachable"
    assert "Mekatronik Agent, which is not running" in window.keyboard_page.none.text()
    window.agent_changed(True)
    assert window.port.text() == "not connected"
    window.close()


@windows_only
def test_driver_banner(qtbot, tmp_path, monkeypatch):
    # a keyboard without WinUSB: "Set up…" at once, or first "setting it up" when the bind task is installed
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from mekatronik.gui import winmain
    from mekatronik.gui.device import Devices
    from mekatronik.gui.window import Window
    from mekatronik.transport import windriver
    node = windriver.Node("USB\\VID_060B&PID_5253&MI_01\\1", "HidUsb", "Port_#0001", True)
    monkeypatch.setattr(windriver, "nodes", lambda present_only=True: [node])
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: False)
    window = Window(Devices(False), None, False)
    qtbot.addWidget(window)
    watch = winmain.DriverWatch(window, window.devices)
    assert not window.driver_banner.isHidden() and not window.driver_button.isHidden()
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: True)
    watch.since = {}
    watch.check()
    assert "setting it up" in window.driver_text.text() and window.driver_button.isHidden()
    watch.since = {node.instance: watch.since[node.instance] - winmain.UNBOUND_WAIT_S}
    watch.check()
    assert not window.driver_button.isHidden()
    monkeypatch.setattr(windriver, "nodes", lambda present_only=True: [])
    watch.check()
    assert window.driver_banner.isHidden()
    watch.timer.stop()
    window.close()
