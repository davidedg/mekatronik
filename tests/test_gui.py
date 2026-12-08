"""The GUI, offscreen: its event loop, and the window driving fake keyboards through the service on a
private bus (the same path as on the desktop)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")
GLib = pytest.importorskip("gi.repository.GLib")
from gi.repository import Gio  # noqa: E402

from fake_keyboard import FakeKeyboard  # noqa: E402
from service_harness import FakeDevices, ServiceThread  # noqa: E402

PORT = "1-1.3"
PROFILE = 'schema = 1\nname = "greet"\n[keys]\nT1 = { macro = "hi" }\n[macros.hi]\nevents = "h i"\n'


def test_qt_runs_the_glib_main_context(qtbot):
    """Qt's event loop on Linux is GLib's: what Gio delivers on the default main context (signals,
    answers of asynchronous calls) reaches the GUI without a GLib loop of its own."""
    fired = []
    GLib.timeout_add(10, lambda: fired.append("timeout") and False)
    GLib.idle_add(lambda: fired.append("idle") and False)
    qtbot.waitUntil(lambda: len(fired) == 2, timeout=2000)
    assert sorted(fired) == ["idle", "timeout"]


@pytest.fixture
def bus(monkeypatch, tmp_path):
    test_bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    test_bus.up()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", test_bus.get_bus_address())
    monkeypatch.setenv("MEKATRONIK_BUS", "session")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(tmp_path / "xdg"))
    yield test_bus.get_bus_address()
    test_bus.down()


def connect(address):
    return Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)


@pytest.fixture
def gui(bus, qtbot, monkeypatch):
    from mekatronik.gui import session, widgets
    from mekatronik.gui.device import Devices
    from mekatronik.gui.window import Window
    monkeypatch.setattr(session, "desktop_layout", lambda: "it")
    monkeypatch.setattr(widgets.Confirm, "WAIT", 0)
    fake = FakeKeyboard(active=2)
    service = ServiceThread(bus, FakeDevices({PORT: fake}))
    devices = Devices()
    window = Window(devices, connect(bus))
    qtbot.addWidget(window)
    devices.start()
    window.show()
    page = window.keyboard_page
    qtbot.waitUntil(lambda: page.keyboard is not None and bool(page.keyboard.read_at), timeout=20000)
    yield window, fake
    window.close()
    service.stop()


def confirm(qtbot, page):
    from mekatronik.gui.widgets import Confirm
    shown = lambda: [d for d in page.findChildren(Confirm) if d.isVisible()]   # noqa: E731
    qtbot.waitUntil(lambda: bool(shown()), timeout=5000)
    dialog = shown()[0]
    qtbot.waitUntil(dialog.button.isEnabled, timeout=3000)
    dialog.accept()


def test_window_shows_the_keyboard(gui):
    window, _ = gui
    page = window.keyboard_page
    assert [card.name.text() for card in page.cards] == ["Never written"] * 3
    assert window.active.text().startswith("Slot 2 active")
    assert not page.cards[1].activate.isEnabled() and page.cards[0].activate.isEnabled()
    assert page.view.legends["semicolon"] == "ò" and page.view.legends["q"] == "Q"   # Italian legends
    rows = dict((k, v) for k, v in page.info_rows() if k)
    assert rows["Keyboard:"].startswith(f"MEKA G-Unit · port {PORT}")


def test_activate_and_mode(gui, qtbot):
    window, fake = gui
    page = window.keyboard_page
    page.cards[0].activate.click()
    qtbot.waitUntil(lambda: page.keyboard.active == 1, timeout=5000)
    assert fake.active == 1 and window.active.text().startswith("Slot 1 active")
    page.mode_buttons["Game"].click()
    qtbot.waitUntil(lambda: page.keyboard.mode == "game", timeout=5000)
    assert page.mode_buttons["Game"].isChecked() and "Game mode" in window.active.text()


def test_apply_a_profile_and_reset(gui, qtbot, tmp_path):
    from mekatronik.storage import paths, state
    window, fake = gui
    page = window.keyboard_page
    paths.profiles_dir().mkdir(parents=True)
    path = paths.profiles_dir() / "greet.toml"
    path.write_text(PROFILE)
    page.apply_profile(3, path)
    confirm(qtbot, page)
    qtbot.waitUntil(lambda: page.cards[2].name.text() == "greet", timeout=10000)
    assert 3 in fake.slots and fake.active == 2                        # the active slot stays (default)
    assert state.slot(PORT, 3)["status"] == "ok" and not window.overlay.isVisible()
    assert page.cards[2].edit.isEnabled()
    page.reset(3)
    confirm(qtbot, page)
    qtbot.waitUntil(lambda: page.cards[2].name.text() == "empty", timeout=10000)


def test_lights_on_the_drawing(gui, qtbot):
    from mekatronik.gui import geometry
    from mekatronik.storage import state
    window, _ = gui
    page = window.keyboard_page
    assert page.view.lights == {"wasd": 3, "arrows": 3, "keypad": 3, "logo": "pulse"}   # power-on default
    assert not page.apply_button.isEnabled()
    page.view.step(geometry.BY_ID["w"], -1)
    page.view.step(geometry.BY_ID["logo"], -1)
    page.view.step(geometry.BY_ID["logo"], -1)                 # stops at the end: off
    assert page.view.lights == {"wasd": 2, "arrows": 3, "keypad": 3, "logo": "off"}
    assert page.apply_button.isEnabled()
    page.apply_button.click()
    qtbot.waitUntil(lambda: page.sent.text() == "Lights sent", timeout=5000)
    assert state.lights(PORT)["lights"] == (2, 3, 3, "off") and not page.apply_button.isEnabled()


def test_lights_at_once(gui, qtbot):
    from mekatronik.gui import geometry
    from mekatronik.storage import settings, state
    window, _ = gui
    page = window.keyboard_page
    settings.set("keyboard", "lights_at_once", True)
    settings.set("keyboard", "lights_delay_ms", 200)
    window.setting_changed("keyboard", "lights_at_once")
    assert not page.apply_button.isVisible()
    for _ in range(3):
        page.view.step(geometry.BY_ID["up"], -1)
    assert state.lights(PORT) is None                          # not yet: waits for the changes to stop
    qtbot.waitUntil(lambda: state.lights(PORT) is not None, timeout=5000)
    assert state.lights(PORT)["lights"] == (3, 0, 3, "pulse")


def test_theme_change(gui, qtbot):
    """A theme changed with the window open reaches the widgets under a style sheet too (the slot cards)."""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    window, _ = gui
    name = window.keyboard_page.cards[0].name
    old = QApplication.palette()
    new = QPalette(QColor("#202326"))
    new.setColor(QPalette.ColorRole.WindowText, QColor("#fcfcfc"))
    try:
        QApplication.setPalette(new)
        qtbot.waitUntil(lambda: name.palette().color(QPalette.ColorRole.WindowText) == QColor("#fcfcfc"), timeout=2000)
    finally:
        QApplication.setPalette(old)


def test_settings_saved(gui):
    from mekatronik.storage import settings
    window, _ = gui
    page = window.settings_page
    from PySide6.QtWidgets import QComboBox
    combos = {c.itemData(0): c for c in page.findChildren(QComboBox)}
    combos["auto"].setCurrentIndex(combos["auto"].findData("never"))
    assert settings.get("keyboard", "share") == "never"
    combos["default"].setCurrentIndex(combos["default"].findData("darktheme"))
    assert settings.get("agent", "icons") == "darktheme"


def test_one_window_per_session(bus, qtbot):
    from mekatronik.gui import session
    raised = []
    first = session.Instance(connect(bus), lambda: raised.append(True))
    assert first.own()
    second_connection = connect(bus)
    assert not session.Instance(second_connection, lambda: None).own()
    session.activate_first(second_connection)
    qtbot.waitUntil(lambda: bool(raised), timeout=3000)
    first.close()


def test_start_at_login(bus, tmp_path):
    from mekatronik.gui import session
    assert not session.starts_at_login()                      # no package entry, none of the user's
    session.set_start_at_login(True)
    assert session.starts_at_login()
    system = tmp_path / "xdg" / "autostart" / session.AGENT_DESKTOP
    system.parent.mkdir(parents=True)
    system.write_text("[Desktop Entry]\nType=Application\nName=N\nExec=mekatronik-agent\n")
    session.set_start_at_login(False)
    assert not session.starts_at_login()
    session.set_start_at_login(True)                           # the package's entry applies again
    assert session.starts_at_login() and not (tmp_path / "config" / "autostart" / session.AGENT_DESKTOP).exists()


def test_changed_profile_keeps_its_name(gui, qtbot):
    """A slot whose profile file changed after the write shows the name written last, marked, and the
    Bindings view shows what the slot holds as read back."""
    from mekatronik.gui import geometry
    from mekatronik.gui import bindings as bd
    from mekatronik.gui.widgets import MACRO
    from mekatronik.storage import paths
    window, fake = gui
    page = window.keyboard_page
    paths.profiles_dir().mkdir(parents=True)
    path = paths.profiles_dir() / "greet.toml"
    path.write_text(PROFILE)
    page.apply_profile(3, path)
    confirm(qtbot, page)
    qtbot.waitUntil(lambda: page.cards[2].name.text() == "greet", timeout=10000)
    assert not page.keyboard.slots[2].stale
    path.write_text(PROFILE.replace('"h i"', '"h e y"'))
    page.read_again()
    qtbot.waitUntil(lambda: page.keyboard.slots[2].stale, timeout=10000)
    card = page.cards[2]
    assert card.name.text() == "greet" and card.name.font().italic() and card.edit.isEnabled()
    page.cards[2].activate.click()
    qtbot.waitUntil(lambda: page.keyboard.active == 3, timeout=5000)
    assert page.views.currentIndex() == 0 and page.bindings.bindings == {"T1": MACRO}
    text = bd.tooltip(page.bindings.profile, geometry.BY_ID["T1"], page.bindings.legends, page.bindings.named)
    assert text == "T1: macro: H I"                                   # read back: the events, not a name
    page.show_view("Lights")
    assert page.views.currentIndex() == 1
    (paths.profiles_dir() / "copy.toml").write_text(PROFILE.replace("greet", "copy"))   # what the slot holds
    page.read_again()
    qtbot.waitUntil(lambda: page.cards[2].name.text() == "copy", timeout=10000)
    slot = page.keyboard.slots[2]
    assert not slot.stale and not slot.warning and card.warning.isHidden() and not card.name.font().italic()


def test_tooltip_lines():
    from mekatronik.gui import geometry
    from mekatronik.gui import bindings as bd
    from mekatronik.model.events import parse_events
    from mekatronik.storage.profiles import loads_profile
    profile, _ = loads_profile('schema = 1\n[keys]\nT2 = { macro = "m", repeat = "hold" }\nT3 = { key = "f13" }\n'
                               '[remap]\ncapslock = "leftctrl"\nleftmeta = "none"\n[macros.m]\nevents = "a"\n')
    tip = lambda key: bd.tooltip(profile, geometry.BY_ID[key], {})   # noqa: E731
    assert tip("T2") == "T2: macro m · while held" and tip("T3") == "T3: types F13"
    assert tip("capslock") == "Caps Lock: types Left Ctrl (Game mode)"
    assert tip("leftmeta") == "Left Win: types nothing (Game mode)" and tip("T4") == ""      # no tooltip
    assert bd.events_text(parse_events("+leftshift c -leftshift 200ms +rightalt e -rightalt"), {}) == \
        "Shift+C 200ms AltGr+E"
    assert bd.events_text(parse_events(" ".join("abcdefgh" * 5)), {}).endswith("…")


def test_about_names_the_third_party_licences(tmp_path, monkeypatch):
    """Only the Windows package brings other software along: its About tab links their licences."""
    import sys

    from mekatronik.gui import about_page
    assert "Third-party" not in about_page.licence_line()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "mekatronik-gui.exe"))
    assert about_page.third_party() is None                   # no such folder
    (tmp_path / "licenses").mkdir()
    assert about_page.third_party() == tmp_path / "licenses"
    assert '<a href="file:///' in about_page.licence_line() and "Third-party software</a>" in about_page.licence_line()
