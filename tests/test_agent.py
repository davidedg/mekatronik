"""The agent: its logic (core), its source of events (the service), and the program itself."""
import errno
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fake_keyboard import Clock, FakeKeyboard
from mekatronik.agent.core import Agent
from mekatronik.storage import state
from mekatronik.transport import direct


class Recorder:
    def __init__(self):
        self.notes, self.ran, self.timers = [], [], []
        self.screen_locked = False

    def locked(self):
        return self.screen_locked

    def notify(self, title, text, kind=None):
        self.notes.append(text)

    def background(self, fn, done):
        try:
            result, error = fn(), None
        except Exception as e:  # noqa: BLE001 (as the thread pool reports it)
            result, error = None, e
        done(result, error)

    def later(self, ms, fn):
        timer = [ms, fn, True]
        self.timers.append(timer)
        return lambda: timer.__setitem__(2, False)

    def fire(self):
        timers, self.timers = self.timers, []
        for _, fn, live in timers:
            if live:
                fn()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    clock = Clock()
    keyboard = direct.Keyboard(FakeKeyboard(), sleep=clock.sleep, clock=clock)
    keyboard.open()
    recorder = Recorder()
    agent = Agent(recorder.notify, recorder.background, recorder.later, recorder.locked,
                        run=recorder.ran.append)
    return keyboard, recorder, agent


def lights_sent(keyboard):
    return [(r[1], r[2]) for r in keyboard.dev.requests if r[0] == 0x31]


def test_lights_sent_again(setup):
    keyboard, recorder, agent = setup
    agent.added(keyboard)
    assert lights_sent(keyboard) == []          # nothing kept: nothing sent
    state.record_lights(keyboard.port, (1, "off", "pulse", "off"), "light")
    agent.added(keyboard)                    # plugged again (it forgot the lights)
    assert lights_sent(keyboard) == [(1, 0), (0, 0x81), (0x104, 2), (0, 0x83)]
    keyboard.dev.requests.clear()
    agent.session_active()                   # back from another user's session
    assert len(lights_sent(keyboard)) == 4


def test_lights_not_sent_to_a_keyboard_gone(setup):
    # seen on Windows (2026-12-06): VMware took the keyboard away on suspend; the agent's restore at resume
    # failed with No such device and told the user; the removal and the arrival that follow are enough
    keyboard, recorder, agent = setup
    agent.added(keyboard)
    state.record_lights(keyboard.port, (1, "off", "pulse", "off"), "light")
    keyboard.dev.errno = errno.ENODEV
    agent.session_active()
    assert recorder.notes == []
    keyboard.failed, keyboard.dev.errno = False, errno.EPIPE    # any other failure is told
    agent.session_active()
    assert len(recorder.notes) == 1 and recorder.notes[0].startswith("Lights not sent")


def test_moved_keyboard_takes_the_lights_of_its_old_port(setup):
    keyboard, recorder, agent = setup
    state.record_lights("9-9", (1, "off", "pulse", "off"), "light")   # kept while it was on another port
    agent.added(keyboard)
    assert lights_sent(keyboard) == [(1, 0), (0, 0x81), (0x104, 2), (0, 0x83)]
    assert state.lights(keyboard.port)["lights"] == (1, "off", "pulse", "off")
    second = direct.Keyboard(FakeKeyboard(port=(1, 4)), sleep=keyboard.sleep, clock=keyboard.clock)
    second.open()
    state.record_lights("9-9", (2, 2, 2, "off"), "light")
    agent.added(second)                                           # not alone: nothing taken
    assert state.lights(second.port) is None and lights_sent(second) == []


def test_active_slot_and_mode_for_the_menu(setup):
    keyboard, recorder, _ = setup
    changed = []
    agent = Agent(recorder.notify, recorder.background, recorder.later, recorder.locked,
                        run=recorder.ran.append, changed=changed.append)
    agent.added(keyboard)
    assert agent.active == {keyboard.port: 1} and agent.modes == {} and changed == [keyboard.port]
    agent.event(keyboard.port, "mode", "game")
    agent.event(keyboard.port, "profile", 2)
    assert agent.active == {keyboard.port: 2} and agent.modes == {keyboard.port: "game"}
    agent.removed(keyboard.port)
    assert agent.active == {} and agent.modes == {}


def test_back_from_another_user_the_backlight_key_is_not_kept(setup):
    keyboard, recorder, agent = setup
    state.record_lights(keyboard.port, (1, "off", 1, "off"), "light")
    agent.added(keyboard)
    keyboard.dev.requests.clear()
    keyboard.dev.status[1], keyboard.dev.status[4:7] = 3, b"\x03\x00\x03"   # the other user's backlight key
    agent.session_active()
    assert lights_sent(keyboard) == [(1, 0), (0, 0x81), (1, 2), (0, 0x83)]
    assert state.lights(keyboard.port)["lights"] == (1, "off", 1, "off")


def test_backlight_key_kept_once_it_rests(setup):
    keyboard, recorder, agent = setup
    state.record_lights(keyboard.port, (1, "off", 1, "off"), "light")
    agent.added(keyboard)
    keyboard.dev.requests.clear()
    for level in (2, 3, 4, 0, 1):
        keyboard.dev.status[1], keyboard.dev.status[4:7] = level, bytes([level, 0, level])
        agent.event(keyboard.port, "backlight", level)
    assert recorder.notes[-1] == "Backlight 1" and len([t for t in recorder.timers if t[2]]) == 1
    keyboard.dev.status[1], keyboard.dev.status[4:7] = 2, b"\x02\x00\x02"
    recorder.fire()
    assert state.lights(keyboard.port)["lights"] == (2, "off", 2, "off")
    assert state.lights(keyboard.port)["source"] == "backlight key"
    assert lights_sent(keyboard) == [] and len([r for r in keyboard.dev.requests if r[0] == 0x04]) == 1


def test_launch(setup):
    keyboard, recorder, agent = setup
    state.record(keyboard.port, 3, "ok", profile="p", launch={13: "konsole --workdir '/tmp/a b'"})
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert recorder.ran == [["konsole", "--workdir", "/tmp/a b"]]
    agent.event(keyboard.port, "launch", 14, slot=3)
    assert "no command kept for launch key 14 of slot 3" in recorder.notes[-1]
    agent.event(keyboard.port, "launch", 13, slot=2)
    assert "of slot 2" in recorder.notes[-1] and len(recorder.ran) == 1


def test_no_launch_while_the_screen_is_locked(setup, tmp_path):
    keyboard, recorder, agent = setup
    state.record(keyboard.port, 3, "ok", profile="p", launch={13: "konsole"})
    recorder.screen_locked = True
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert recorder.ran == [] and recorder.notes == []   # nothing shown on the locked screen
    recorder.screen_locked = None                        # cannot tell: not run, and said why
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert recorder.ran == [] and "cannot tell whether the screen is locked" in recorder.notes[-1]
    settings = tmp_path / "mekatronik" / "settings.toml"
    settings.write_text("[agent]\nlaunch_when_locked = true\n")
    agent.event(keyboard.port, "launch", 13, slot=3)
    recorder.screen_locked = True
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert recorder.ran == [["konsole"], ["konsole"]]
    settings.write_text("[agent]\nlaunch_when_locked = \"yes\"\n")   # a mistake: the safe default
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert len(recorder.ran) == 2 and "launch_when_locked must be bool" in recorder.notes[-1]
    settings.write_text("[agent]\nlaunch_when_locked = false\n")
    recorder.screen_locked = False
    agent.event(keyboard.port, "launch", 13, slot=3)
    assert len(recorder.ran) == 3


def test_launch_failure_is_a_notification(setup, tmp_path):
    keyboard, recorder, _ = setup
    from mekatronik.agent.core import run_detached
    agent = Agent(recorder.notify, recorder.background, recorder.later, recorder.locked, run=run_detached)
    state.record(keyboard.port, 1, "ok", profile="p", launch={13: "C:\\Windows\\notepad.exe", 14: "'unclosed"})
    agent.event(keyboard.port, "launch", 13, slot=1)
    assert "cannot run 'C:\\\\Windows\\\\notepad.exe': No such file or directory" in recorder.notes[-1]
    agent.event(keyboard.port, "launch", 14, slot=1)
    assert "cannot run" in recorder.notes[-1]
    marker = tmp_path / "ran"
    state.record(keyboard.port, 1, "ok", profile="p", launch={13: f"touch {marker}"})
    agent.event(keyboard.port, "launch", 13, slot=1)
    for _ in range(100):
        if marker.exists():
            break
        time.sleep(0.02)
    assert marker.exists()


def test_profile_and_mode_notifications(setup):
    keyboard, recorder, agent = setup
    agent.event(keyboard.port, "profile", 2)
    agent.event(keyboard.port, "mode", "game")
    assert recorder.notes == ["Profile 2", "Game mode"]


# --- the source of events: the service on a private bus ---

gi = pytest.importorskip("gi")
from gi.repository import Gio, GLib  # noqa: E402

from service_harness import FakeDevices, ServiceThread  # noqa: E402
from mekatronik.transport import dbusapi as api  # noqa: E402


def pump(until, timeout=5):
    context, deadline = GLib.MainContext.default(), time.monotonic() + timeout
    while not until() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.005)
    return until()


@pytest.fixture
def bus(monkeypatch):
    test_bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    test_bus.up()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", test_bus.get_bus_address())
    monkeypatch.setenv("MEKATRONIK_BUS", "session")
    yield test_bus.get_bus_address()
    test_bus.down()


def test_service_source(bus):
    from mekatronik.transport.sources import ServiceSource

    class H:
        def __init__(self):
            self.ports, self.gone, self.events = [], [], []

        def added(self, keyboard):
            self.ports.append(keyboard.port)

        def removed(self, port):
            self.gone.append(port)

        def event(self, port, kind, value, slot=None):
            self.events.append((port, kind, value, slot))
    fake = FakeKeyboard(active=2)
    devices = FakeDevices({"1-1.3": fake})
    service = ServiceThread(bus, devices)
    handler = H()
    source = ServiceSource(handler)
    source.start()
    assert pump(lambda: handler.ports == ["1-1.3"])
    assert pump(lambda: "1-1.3" in devices.reports)      # subscribed: the reports are read
    time.sleep(0.2)
    devices.send("1-1.3", 1, "fd 0e 00 00")
    devices.send("1-1.3", 0, "00 00 f8 00 00 00 00 00")
    assert pump(lambda: len(handler.events) == 2)
    assert sorted(handler.events, key=repr) == [("1-1.3", "launch", 14, 2), ("1-1.3", "mode", "game", None)]
    # the menu: mode and profile, then the signals of the service
    answers = []
    source.set_mode("1-1.3", "normal", answers.append)
    source.select("1-1.3", 3, answers.append)
    assert pump(lambda: len(handler.events) == 4)
    assert answers == [None, None] and handler.events[2:] == [("1-1.3", "mode", "normal", None),
                                                              ("1-1.3", "profile", 3, None)]
    assert [r[:2] for r in fake.requests if r[0] in (0x02, 0x14)] == [(0x02, 1), (0x14, 3)]
    source.set_mode("1-1.3", "sport", answers.append)
    assert pump(lambda: len(answers) == 3) and "normal or game" in answers[2]
    del handler.events[2:]
    # a signal from another process, sent to the agent, is ignored
    spoofer = Gio.DBusConnection.new_for_address_sync(
        bus, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    spoofer.emit_signal(source.connection.get_unique_name(), api.keyboard_path("1-1.3"), api.KEYBOARD, "Launch",
                        GLib.Variant("(yy)", (1, 13)))
    spoofer.flush_sync(None)
    pump(lambda: False, 0.3)
    assert len(handler.events) == 2
    # the service stops and starts again: keyboards removed, then announced again
    service.stop()
    assert pump(lambda: handler.gone == ["1-1.3"])
    devices2 = FakeDevices({"1-1.3": FakeKeyboard(active=1)})
    service = ServiceThread(bus, devices2)
    assert pump(lambda: handler.ports == ["1-1.3", "1-1.3"])
    service.stop()


def test_agent_program_sends_the_lights(bus, tmp_path):
    """The program itself (on the test bus: no tray, no notification server): it subscribes and sends
    the kept lights."""
    config = tmp_path / "config"
    env = {**os.environ, "XDG_CONFIG_HOME": str(config), "PYTHONPATH": str(Path(__file__).parent.parent / "src")}
    os.environ["XDG_CONFIG_HOME"] = str(config)
    try:
        state.record_lights("1-1.3", (2, 2, 2, "off"), "light")
    finally:
        del os.environ["XDG_CONFIG_HOME"]
    fake = FakeKeyboard(active=1)
    fake.status[1], fake.status[4:7] = 2, b"\x02\x02\x02"   # as kept (else: the backlight key's level)
    service = ServiceThread(bus, FakeDevices({"1-1.3": fake}))
    process = subprocess.Popen([sys.executable, "-m", "mekatronik.agent", "--verbose"], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(300):
            if len([r for r in fake.requests if r[0] == 0x31]) == 4:
                break
            time.sleep(0.02)
        assert [(r[1], r[2]) for r in fake.requests if r[0] == 0x31] == [(2, 0), (2, 1), (2, 2), (0, 0x83)]
        # one per session: a second one (started again from the menu) leaves at once
        second = subprocess.run([sys.executable, "-m", "mekatronik.agent"], env=env, capture_output=True,
                                text=True, timeout=30)
        assert second.returncode == 0 and "already running" in second.stderr
        assert len([r for r in fake.requests if r[0] == 0x31]) == 4   # it sent nothing
    finally:
        process.terminate()
        output = process.communicate(timeout=10)[0]
        service.stop()
    assert "Traceback" not in output, output
    assert "no tray on this desktop" in output
    assert process.returncode == 0          # SIGTERM (the end of the session): a clean exit


DESKTOP_XML = """
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
  </interface>
  <interface name="org.freedesktop.Notifications">
    <method name="GetCapabilities"><arg type="as" direction="out"/></method>
    <method name="Notify">
      <arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
      <arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="as" direction="in"/>
      <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="out"/>
    </method>
  </interface>
</node>
"""


def connect(address):
    return Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)


def call(connection, name, path, interface, method, args=None, reply=None):
    """A call answered by this thread's main context (call_sync would wait for it)."""
    results = []
    connection.call(name, path, interface, method, args, GLib.VariantType(reply) if reply else None,
                    Gio.DBusCallFlags.NONE, 5000, None, lambda c, r: results.append(c.call_finish(r)))
    assert pump(lambda: results)
    return results[0]


class Desktop:
    """The desktop's side on the test bus: the tray (StatusNotifierWatcher) and the notification server."""

    def __init__(self, address):
        self.connection = connect(address)
        self.registered, self.notes, self.layouts, self.updates = [], [], [], []
        node = Gio.DBusNodeInfo.new_for_xml(DESKTOP_XML)
        self.connection.register_object("/StatusNotifierWatcher", node.interfaces[0], self._call, None, None)
        self.connection.register_object("/org/freedesktop/Notifications", node.interfaces[1], self._call, None, None)
        self.own("org.freedesktop.Notifications")
        self.own("org.kde.StatusNotifierWatcher")
        self.connection.signal_subscribe(None, "com.canonical.dbusmenu", "LayoutUpdated", "/MenuBar", None,
                                         Gio.DBusSignalFlags.NONE, lambda *args: self.layouts.append(args[5]))
        self.connection.signal_subscribe(None, "com.canonical.dbusmenu", "ItemsPropertiesUpdated", "/MenuBar", None,
                                         Gio.DBusSignalFlags.NONE,
                                         lambda *args: self.updates.append(dict(args[5].unpack()[0])))

    def own(self, name, method="RequestName"):
        args = GLib.Variant("(su)", (name, 4)) if method == "RequestName" else GLib.Variant("(s)", (name,))
        self.connection.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", method,
                                  args, None, Gio.DBusCallFlags.NONE, -1, None)

    def _call(self, connection, sender, path, interface, method, parameters, invocation):
        if method == "RegisterStatusNotifierItem":
            self.registered.append(parameters.unpack()[0])
            invocation.return_value(None)
        elif method == "GetCapabilities":
            invocation.return_value(GLib.Variant("(as)", (["body", "body-markup"],)))
        else:
            self.notes.append(parameters.unpack())   # a replacement keeps its id, as Plasma does
            invocation.return_value(GLib.Variant("(u)", (self.notes[-1][1] or len(self.notes),)))


def test_tray(bus):
    """The tray icon and its menu (StatusNotifierItem, dbusmenu) and the notifications, as the desktop sees
    them: profiles and modes with check marks of what is known; a refused choice goes back."""
    from mekatronik.agent import main as tray_main
    desktop = Desktop(bus)

    class Session:
        def locked(self):
            return False
    quit_called = []
    tray = tray_main.Tray(connect(bus), False, Session(), lambda: quit_called.append(True))
    name = tray.item.name
    assert pump(lambda: desktop.registered == [name])
    client = desktop.connection

    properties = call(client, name, "/StatusNotifierItem", "org.freedesktop.DBus.Properties", "GetAll",
                      GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)), "(a{sv})").unpack()[0]
    assert properties["ItemIsMenu"] is True and properties["Menu"] == "/MenuBar"
    assert properties["IconName"] == "Mekatronik-default"
    assert properties["ToolTip"][3] == "no keyboard" and properties["Title"] == properties["ToolTip"][2] == "Mekatronik"

    def layout():
        reply = call(client, name, "/MenuBar", "com.canonical.dbusmenu", "GetLayout",
                     GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
        root = reply.get_child_value(1)
        assert root.get_child_value(1).lookup_value("children-display", None).get_string() == "submenu"
        items = [(item_id, props) for item_id, props, _ in root.get_child_value(2).unpack()]
        # exact types of what the host reads (a wrong type is ignored silently)
        for child in range(root.get_child_value(2).n_children()):
            props = root.get_child_value(2).get_child_value(child).get_variant().get_child_value(1)
            state = props.lookup_value("toggle-state", None)
            assert state is None or state.get_type_string() == "i"
            enabled = props.lookup_value("enabled", None)
            assert enabled is None or enabled.get_type_string() == "b"
        return items

    before = layout()
    assert [p.get("label") for _, p in before] == ["Configure", None, "No keyboard", None, "Quit"]
    tray.agent.keyboards["1-1.3"] = object()
    tray.agent.active["1-1.3"] = 2
    tray.refresh()
    items = layout()
    # the host keeps an entry by its id (a separator stays one): ids are never given to another entry
    old_ids = {i: p.get("label") for i, p in before}
    assert all(old_ids.get(i, p.get("label")) == p.get("label") for i, p in items)
    labels = {p.get("label"): (i, p) for i, p in items}
    assert [p.get("label") for _, p in items if p.get("type") != "separator"] == [
        "Configure", "Profile 1", "Profile 2", "Profile 3", "Normal mode", "Game mode", "Quit"]
    assert [p["label"] for _, p in items if p.get("toggle-state") == 1] == ["Profile 2"]   # mode unknown: none
    calls = []
    tray.source.select = lambda port, slot, done: calls.append(("select", slot, done))
    tray.source.set_mode = lambda port, mode, done: calls.append(("mode", mode, done))
    revisions, updates = len(desktop.layouts), len(desktop.updates)
    call(client, name, "/MenuBar", "com.canonical.dbusmenu", "Event",
         GLib.Variant("(isvu)", (labels["Game mode"][0], "clicked", GLib.Variant("s", ""), 0)))
    assert pump(lambda: calls) and calls[-1][:2] == ("mode", "game")
    calls[-1][2]("not authorized")       # refused: the check mark the host set on the click goes back
    assert pump(lambda: len(desktop.updates) > updates and desktop.notes)
    assert desktop.updates[-1][labels["Game mode"][0]]["toggle-state"] == 0 and len(desktop.layouts) == revisions
    assert desktop.notes[-1][4] == "Game mode: not authorized"
    assert [p["label"] for _, p in layout() if p.get("toggle-state") == 1] == ["Profile 2"]
    tray.agent.event("1-1.3", "mode", "game")
    assert [p["label"] for _, p in layout() if p.get("toggle-state") == 1] == ["Profile 2", "Game mode"]
    properties = call(client, name, "/StatusNotifierItem", "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "ToolTip")), "(v)").unpack()[0]
    assert properties[3] == "profile 2, game"
    # notifications of a kind replace each other; the text is escaped for markup
    assert pump(lambda: len(desktop.notes) == 2) and desktop.notes[-1][1] == 0 and desktop.notes[-1][4] == "Game mode"
    for level in ("1", "2", "3", "<4> 'x'"):          # a sweep: the first, then the last replaces it
        tray.notify("MEKA G-Unit", f"Backlight {level}", "backlight")
    assert pump(lambda: len(desktop.notes) == 4)
    pump(lambda: False, 0.1)
    assert len(desktop.notes) == 4 and desktop.notes[2][4] == "Backlight 1" and desktop.notes[2][1] == 0
    assert desktop.notes[3][1] == 3 and desktop.notes[3][4].startswith("Backlight &lt;4&gt; &")
    assert desktop.notes[-1][6]["desktop-entry"] == "Mekatronik.Agent" and desktop.notes[-1][7] == 3000
    assert desktop.notes[-1][6]["transient"] is True and "transient" not in desktop.notes[0][6]   # errors stay
    # closed (expired, or by the user): the next one is a new notification, not a replacement of a gone one
    desktop.connection.emit_signal(None, "/org/freedesktop/Notifications", "org.freedesktop.Notifications",
                                   "NotificationClosed", GLib.Variant("(uu)", (3, 1)))
    pump(lambda: False, 0.1)
    tray.notify("MEKA G-Unit", "Backlight 1", "backlight")
    assert pump(lambda: len(desktop.notes) == 5) and desktop.notes[-1][1] == 0
    assert pump(lambda: "backlight" not in tray.notifications.sending)   # its id is back
    tray.notifications.shown["backlight"] = (5, 0)          # sent long ago: the server may have closed it
    tray.notify("MEKA G-Unit", "Backlight 2", "backlight")
    assert pump(lambda: len(desktop.notes) == 6) and desktop.notes[-1][1] == 0
    # Quit, and the tray started again (a desktop shell restarted): registered again
    call(client, name, "/MenuBar", "com.canonical.dbusmenu", "Event",
         GLib.Variant("(isvu)", (labels["Quit"][0], "clicked", GLib.Variant("s", ""), 0)))
    assert pump(lambda: quit_called)
    desktop.own("org.kde.StatusNotifierWatcher", "ReleaseName")
    pump(lambda: False, 0.2)
    desktop.own("org.kde.StatusNotifierWatcher")
    assert pump(lambda: desktop.registered == [name, name])
    tray.close()



def test_tray_icon_setting(bus, tmp_path, monkeypatch):
    """The tray icon of settings.toml's agent.icons (missing or wrong: default, and why), found in the
    source tree's icon themes."""
    from mekatronik.agent import main as tray_main
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for name in tray_main.ICON_SETS:
        assert list((tray_main.SOURCE_ICONS / "hicolor" / "22x22" / "apps").glob(f"{tray_main.APP_ID}-{name}.*"))
    assert tray_main.tray_icon() == ("Mekatronik-default", None)   # no settings file
    path = tmp_path / "mekatronik" / "settings.toml"
    path.parent.mkdir()
    path.write_text('[agent]\nicons = "electronic1"\n')
    assert tray_main.tray_icon() == ("Mekatronik-electronic1", None)
    path.write_text('[agent]\nicons = "dark"\n')
    icon, problem = tray_main.tray_icon()
    assert icon == "Mekatronik-default" and "must be one of default, darktheme" in problem
    path.write_text("[agent]\nicons = 3\n")
    icon, problem = tray_main.tray_icon()
    assert icon == "Mekatronik-default" and "agent.icons must be str" in problem

    desktop = Desktop(bus)

    class Session:
        def locked(self):
            return False
    source = str(tray_main.SOURCE_ICONS)
    tray = tray_main.Tray(connect(bus), False, Session(), lambda: None, "Mekatronik-darktheme",
                          source)
    assert pump(lambda: desktop.registered == [tray.item.name])
    properties = call(desktop.connection, tray.item.name, "/StatusNotifierItem", "org.freedesktop.DBus.Properties",
                      "GetAll", GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)), "(a{sv})").unpack()[0]
    assert properties["IconName"] == "Mekatronik-darktheme"
    assert properties["IconThemePath"] == source and source.endswith("/icons")   # Plasma wants "icons" last
    tray.close()


def test_configure_starts_the_gui(bus):
    """Configure, the first entry: the GUI as a program of its own (installed, else the module of the source
    tree); neither: a notification saying which package to install."""
    from mekatronik.agent import main as tray_main
    desktop = Desktop(bus)

    class Session:
        def locked(self):
            return False
    started, installed, modules = [], {}, set()
    tray = tray_main.Tray(connect(bus), False, Session(), lambda: None, run=started.append,
                          which=lambda name: installed.get(name), module=lambda name: name in modules)
    assert tray.menu()[0].key == "configure" and tray.menu()[0].label == "Configure"
    tray.configure()
    assert pump(lambda: desktop.notes) and started == []
    assert desktop.notes[-1][4] == "The configuration program is not installed: install the package mekatronik-gui"
    modules.update(("mekatronik.gui", "PySide6"))                     # run from the source tree
    tray.configure()
    assert started == [[sys.executable, "-m", "mekatronik.gui"]]
    installed["mekatronik-gui"] = "/usr/bin/mekatronik-gui"
    tray.configure()
    assert started[-1] == ["/usr/bin/mekatronik-gui"]
    tray.close()


def test_tray_icon_follows_the_settings(bus, tmp_path, monkeypatch):
    """settings.toml changed while the agent runs: the new tray icon at once (NewIcon); a wrong value:
    the default icon and a notification, once."""
    from mekatronik.agent import main as tray_main
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    path = tmp_path / "mekatronik" / "settings.toml"
    path.parent.mkdir()
    desktop = Desktop(bus)
    icons = []
    desktop.connection.signal_subscribe(None, "org.kde.StatusNotifierItem", "NewIcon", "/StatusNotifierItem", None,
                                        Gio.DBusSignalFlags.NONE, lambda *args: icons.append(tray.item.icon))

    class Session:
        def locked(self):
            return False
    tray = tray_main.Tray(connect(bus), False, Session(), lambda: None)
    tray.watch_settings()
    assert pump(lambda: desktop.registered == [tray.item.name])
    path.write_text('[agent]\nicons = "electronic1"\n')
    assert pump(lambda: icons == ["Mekatronik-electronic1"], 5)
    properties = call(desktop.connection, tray.item.name, "/StatusNotifierItem", "org.freedesktop.DBus.Properties",
                      "Get", GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "IconName")), "(v)").unpack()[0]
    assert properties == "Mekatronik-electronic1"
    path.write_text('[agent]\nicons = "dark"\n')
    assert pump(lambda: icons == ["Mekatronik-electronic1", "Mekatronik-default"] and desktop.notes, 5)
    assert "must be one of default" in desktop.notes[-1][4]
    path.write_text('[agent]\nicons = "dark"\nlaunch_when_locked = true\n')   # the same problem: said once
    pump(lambda: False, 0.6)
    assert len(desktop.notes) == 1
    tray.close()
