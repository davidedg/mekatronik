"""The service and its client on a private bus, with fake keyboards."""
import time

import pytest

gi = pytest.importorskip("gi")
from gi.repository import Gio, GLib  # noqa: E402

from fake_keyboard import FakeKeyboard  # noqa: E402
from mekatronik.transport import Busy, DeviceError, NotAnswering  # noqa: E402
from mekatronik.transport import dbus as client  # noqa: E402
from mekatronik.transport import dbusapi as api  # noqa: E402
from service_harness import FakeDevices, ServiceThread  # noqa: E402
from test_transport import A2, LONG, image_of  # noqa: E402


@pytest.fixture
def bus(monkeypatch):
    test_bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    test_bus.up()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", test_bus.get_bus_address())
    monkeypatch.setenv("MEKATRONIK_BUS", "session")
    yield test_bus.get_bus_address()
    test_bus.down()


@pytest.fixture
def served(bus):
    fake = FakeKeyboard({1: image_of(A2), 2: image_of(LONG)}, active=2)
    devices = FakeDevices({"1-1.3": fake})
    service = ServiceThread(bus, devices)
    yield fake, devices, service
    service.stop()


def opened(port="1-1.3"):
    keyboards = client.find()
    keyboard = next(k for k in keyboards if k.port == port)
    keyboard.open()
    return keyboard


def test_reads(served):
    fake, devices, _ = served
    assert client.running() and client.available()
    keyboard = opened()
    assert keyboard.firmware and keyboard.seat == "seat0"
    assert keyboard.active_profile() == 2
    assert keyboard.status().zones == (3, 3, 3)
    read = keyboard.read_slot(1)
    assert read.image.matrix == image_of(A2).matrix and read.image.keymap
    assert keyboard.read_slot(3).image is None and keyboard.read_slot(3).erased
    assert keyboard.mode() == "unknown" and keyboard.answers()


def test_writes(served):
    fake, devices, _ = served
    keyboard = opened()
    image = image_of(A2)
    keyboard.write_slot(3, image, 2)
    assert fake.slots[3].matrix == image.matrix and keyboard.verify_slot(3, image) == []
    keyboard.select(3)
    assert fake.active == 3
    keyboard.set_mode(3)
    assert fake.mode == 3 and keyboard.mode() == "game"
    keyboard.set_lights((1, "pulse", "off", "off"))
    assert keyboard.verify_lights((1, "pulse", "off", "off")) == []


def test_refused_values(served, bus):
    fake, devices, _ = served
    keyboard = opened()
    before = len(fake.requests)
    with pytest.raises(ValueError, match="slot 4"):
        keyboard.select(4)
    with pytest.raises(ValueError):
        keyboard.set_lights((5, 3, 3, "off"))
    erased = image_of(A2)
    with pytest.raises(ValueError):
        keyboard.write_slot(1, type(erased)(erased.matrix, b"\xff" * 105, b"", erased.keymap, 0), 1)
    connection = client.connect()
    with pytest.raises(GLib.Error, match="InvalidArgs"):  # wrong signature: refused by the library
        connection.call_sync(api.NAME, keyboard.path, api.KEYBOARD, "Select", GLib.Variant("(s)", ("1",)), None,
                             Gio.DBusCallFlags.NONE, -1, None)
    with pytest.raises(GLib.Error, match="InvalidArgs"):
        connection.call_sync(api.NAME, keyboard.path, api.KEYBOARD, "SetMode", GLib.Variant("(y)", (16,)), None,
                             Gio.DBusCallFlags.NONE, -1, None)
    with pytest.raises(ValueError, match="mode"):
        call = client.call(connection, keyboard.path, api.KEYBOARD, "SetMode", "s", ("bootloader",), "")
    assert len(fake.requests) == before


def test_errors(served):
    fake, devices, _ = served
    keyboard = opened()
    fake.busy = {0x12: [60, 60, 60]}   # busy past its limit after each `12`: written again twice, then Busy
    with pytest.raises(Busy):
        keyboard.write_slot(3, image_of(A2), 2)
    assert keyboard.answers()           # it answers `15`: the next request may go
    assert keyboard.active_profile() == 2
    fake.errno = 110                    # timeouts from now on: not answering
    with pytest.raises(DeviceError):
        keyboard.select(1)
    assert not keyboard.answers()
    fake.errno = None
    with pytest.raises(NotAnswering, match="unplug"):
        keyboard.active_profile()       # blocked until it is unplugged


def test_failed_13_blocks(served):
    fake, devices, _ = served
    keyboard = opened()
    fake.failures = [None, None] + ["empty"] * 5   # `11`, `19`, then `13` answered short five times
    with pytest.raises(DeviceError):
        keyboard.read_slot(1)
    with pytest.raises(NotAnswering, match="13"):
        keyboard.active_profile()
    assert not [r for r in fake.requests[-3:] if r[0] not in (0x15, 0x13)]


def test_unplug_and_list(served):
    fake, devices, _ = served
    keyboard = opened()
    devices.plug("2-1", FakeKeyboard(active=1))
    for _ in range(50):
        if len(client.find()) == 2:
            break
        time.sleep(0.02)
    assert sorted(k.port for k in client.find()) == ["1-1.3", "2-1"]
    devices.unplug("1-1.3")
    for _ in range(50):
        if [k.port for k in client.find()] == ["2-1"]:
            break
        time.sleep(0.02)
    assert [k.port for k in client.find()] == ["2-1"]
    with pytest.raises(DeviceError, match="unplugged"):
        keyboard.active_profile()


def test_tracker_drops_instant_shift():
    from mekatronik.protocol.notifications import Notification as N
    from mekatronik.model.tracker import Tracker
    tracker = Tracker()
    tracker.reset(1)
    names = lambda signals: [(s.name, s.values) for s in signals]  # noqa: E731
    assert names(tracker.feed(N("profile", 2, 0x02))) == []           # left Shift: ISS to slot 2
    assert names(tracker.feed(N("launch", 13))) == [("Launch", (2, 13))]
    assert names(tracker.feed(N("profile", 1))) == []                 # its release, back to slot 1
    assert names(tracker.feed(N("launch", 13))) == [("Launch", (1, 13))]
    assert names(tracker.feed(N("profile", 3))) == [("Profile", (3,))]   # a profile key (`15` not known)
    assert names(tracker.feed(N("profile", 3), active=3)) == []        # the same slot again: nothing to tell
    assert names(tracker.feed(N("profile", 1), active=3)) == []        # Game mode ISS: `15` the slot before
    assert names(tracker.feed(N("launch", 14))) == [("Launch", (1, 14))]
    assert names(tracker.feed(N("profile", 3), active=3)) == []        # its release
    assert names(tracker.feed(N("profile", 2), active=2)) == [("Profile", (2,))]
    assert names(tracker.feed(N("profile", 3))) == [("Profile", (3,))]
    assert names(tracker.feed(N("mode", "game"))) == [("Mode", ("game",))] and tracker.mode == "game"
    assert names(tracker.feed(N("backlight", 4))) == [("Backlight", (4,))]
    assert names(tracker.selected(3)) == [] and names(tracker.selected(1)) == [("Profile", (1,))]


def collect(keyboard, count, devices, reports, timeout=5):
    """The first count notifications of the client while the reports are sent (after subscribing)."""
    import threading
    got = []

    def send():
        time.sleep(0.2)
        for item in reports:
            if callable(item):     # the keyboard changes meanwhile
                item()
            else:
                devices.send(keyboard.port, *item)
    sender = threading.Thread(target=send)
    sender.start()
    deadline = time.monotonic() + timeout
    for note in client.notifications(keyboard):
        got.append(note)
        if len(got) == count or time.monotonic() > deadline:
            break
    sender.join()
    return got


def test_notifications_only_to_subscribers(served, bus):
    fake, devices, _ = served
    keyboard = opened()
    other = client.connect()   # another process that only listens: it gets nothing
    overheard = []
    other.signal_subscribe(None, None, None, None, None, Gio.DBusSignalFlags.NONE,
                           lambda *args: overheard.append(args[4]) if args[3].startswith(api.NAME) else None)
    reports = [(0, "00 00 04 00 00 00 00 00"),   # a key typed: never passed on
               (0, "02 00 f3 00 00 00 00 00"),   # ISS (left Shift held): dropped
               (1, "fd 0d 00 00"),               # launch key 13, while shifted to slot 3
               (0, "00 00 f2 00 00 00 00 00"),   # ISS released, back to slot 2: dropped
               (0, "00 00 f8 00 00 00 00 00"), (0, "00 00 fc 00 00 00 00 00"),
               lambda: setattr(fake, "active", 1), (0, "00 00 f1 00 00 00 00 00")]   # profile key 1
    got = collect(keyboard, 4, devices, reports)
    assert [(n.kind, n.value) for n in got] == [("launch", 13), ("mode", "game"), ("backlight", 2), ("profile", 1)]
    context = GLib.MainContext.default()
    while context.iteration(False):
        pass
    assert overheard == []


def test_game_mode_instant_shift_dropped(served):
    """In Game mode the ISS press has no modifier: `15` still answers the slot before."""
    fake, devices, _ = served
    keyboard = opened()
    fake.active = 1
    reports = [(0, "00 00 f2 00 00 00 00 00"),   # ISS held: to slot 2, `15` = 1: dropped
               (1, "fd 0d 00 00"),               # launch key 13 of slot 2
               (0, "00 00 f1 00 00 00 00 00"),   # released: dropped
               lambda: setattr(fake, "active", 3), (0, "00 00 f3 00 00 00 00 00")]   # profile key 3
    got = collect(keyboard, 2, devices, reports)
    assert [(n.kind, n.value) for n in got] == [("launch", 13), ("profile", 3)]


def test_reports_closed_without_subscribers(served):
    fake, devices, service = served
    keyboard = opened()
    assert devices.reports == {}            # nobody subscribed: interface 0 not opened
    collect(keyboard, 1, devices, [(0, "00 00 f9 00 00 00 00 00")])
    for _ in range(50):
        if service.service.keyboards["1-1.3"].reader is None:
            break
        time.sleep(0.02)
    assert service.service.keyboards["1-1.3"].reader is None and not service.service.subscribers


def test_one_keyboard_does_not_wait_for_another(served):
    import threading
    fake, devices, _ = served
    slow = FakeKeyboard(active=1)
    slow.failures = [None, None, None, (None, 1.0)]   # `20`, `15`, `04`, then a request that takes 1 s
    devices.plug("2-1", slow)
    for _ in range(50):
        if len(client.find()) == 2:
            break
        time.sleep(0.02)
    first, second = opened("2-1"), opened("1-1.3")
    thread = threading.Thread(target=first.active_profile)
    thread.start()
    time.sleep(0.1)
    start = time.monotonic()
    assert second.active_profile() == 2
    assert time.monotonic() - start < 0.5
    thread.join()


def test_idle_exit(bus):
    exited = []
    devices = FakeDevices({})
    service = ServiceThread(bus, devices, idle_seconds=1, on_idle=lambda: exited.append(time.monotonic()))
    start = time.monotonic()
    for _ in range(100):
        if exited:
            break
        time.sleep(0.05)
    assert exited and 0.9 < exited[0] - start < 3
    service.stop()


def test_no_idle_exit_with_a_keyboard(served):
    assert served[2].service.idle_source is None


def test_job_of_a_caller_gone_is_not_run(served):
    import threading
    fake, devices, _ = served
    keyboard = opened()
    fake.failures = [(None, 0.5)]                    # the next request takes 0.5 s
    thread = threading.Thread(target=keyboard.active_profile)
    thread.start()
    time.sleep(0.1)
    leaving = client.connect()                       # queues a `14`, then goes away before it runs
    leaving.call(api.NAME, keyboard.path, api.KEYBOARD, "Select", GLib.Variant("(y)", (3,)), None,
                 Gio.DBusCallFlags.NONE, -1, None, None)
    leaving.flush_sync(None)
    time.sleep(0.1)
    leaving.close_sync(None)
    thread.join()
    time.sleep(0.3)
    assert keyboard.active_profile() == 2 and not [r for r in fake.requests if r[0] == 0x14]


def test_back_after_a_reset_waits_for_the_old_job(served):
    """The keyboard goes and comes back (a reset) while a request is running: the new opening waits."""
    import threading
    fake, devices, _ = served
    keyboard = opened()
    fake.failures = [(None, 0.6)]                    # the next request takes 0.6 s
    results = []

    def slow():
        try:
            results.append(keyboard.active_profile())
        except DeviceError as e:
            results.append(e)
    thread = threading.Thread(target=slow)
    thread.start()
    time.sleep(0.1)
    devices.unplug("1-1.3")
    devices.plug("1-1.3", fake)
    thread.join()
    for _ in range(100):
        if any(r[0] == 0x20 for r in fake.requests):
            break
        time.sleep(0.02)
    first_open = next(i for i, r in enumerate(fake.requests) if r[0] == 0x20)
    assert first_open > 0 and fake.requests[first_open - 1][0] == 0x15   # after the slow `15` ended
    assert opened().active_profile() == 2


def test_stop_waits_for_the_request_running(served):
    """SIGTERM (or idle) while a write runs: the service ends that request and replies before it exits;
    the requests queued behind it get an error saying why."""
    import threading
    fake, devices, service = served
    keyboard = opened()
    fake.failures = [(None, 0.6)]                    # the next request takes 0.6 s
    replies = {}

    def call(name, fn):
        try:
            replies[name] = fn()
        except DeviceError as e:
            replies[name] = e
    running = threading.Thread(target=call, args=("running", lambda: keyboard.select(3)))
    running.start()
    time.sleep(0.1)
    queued = threading.Thread(target=call, args=("queued", keyboard.active_profile))
    queued.start()
    time.sleep(0.1)
    start = time.monotonic()
    service.stop()
    assert not service.thread.is_alive() and time.monotonic() - start > 0.3
    assert [r[0] for r in fake.requests] == [0x14]
    running.join()
    queued.join()
    assert replies["running"] is None
    assert isinstance(replies["queued"], DeviceError) and "stopped" in str(replies["queued"])
