"""The Profiles tab, offscreen: editing a profile file in place (comments kept), its macros, the key
picker, unsaved changes, and the imports (from a slot of a fake keyboard, from the Windows files)."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")
pytest.importorskip("gi.repository.GLib")

from test_gui import PROFILE, bus, confirm, gui  # noqa: E402,F401  (fixtures)

GAMING = '''# my gaming profile
schema = 1
name = "gaming"

[keys]
T1 = { macro = "hello" }   # greets
T2 = { macro = "hello", repeat = 3 }

[remap]
capslock = "leftctrl"   # caps as ctrl

[macros.hello]
events = "h i"
'''


@pytest.fixture
def page(gui, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mekatronik.storage import paths
    window, fake = gui
    paths.profiles_dir().mkdir(parents=True, exist_ok=True)
    (paths.profiles_dir() / "gaming.toml").write_text(GAMING)
    (paths.profiles_dir() / "office.toml").write_text(PROFILE.replace("greet", "office"))
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    answer(monkeypatch, QMessageBox.StandardButton.Discard)   # unsaved changes when the window closes
    page = window.profiles_page
    page.warnings = shown
    page.refresh_list()
    page.select_path(paths.profiles_dir() / "gaming.toml")
    assert page.path.stem == "gaming"
    return page


def answer(monkeypatch, button):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "exec", lambda self: button)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: button)


def key(page, key_id):
    page.view.select(key_id)
    return page.panel


def test_bindings_drawn(page):
    from mekatronik.gui.widgets import ANOTHER, MACRO
    assert page.view.bindings == {"T1": MACRO, "T2": MACRO, "capslock": ANOTHER}
    panel = key(page, "T2")
    assert panel.kinds[MACRO].isChecked() and panel.times.value() == 3 and panel.repeats["times"].isChecked()
    assert not panel.kinds["disabled"].isEnabled()                     # not on a T key
    assert key(page, "capslock").target.text() == "Left Ctrl"
    assert "Game mode only" in page.panel.title()


def test_binding_edits_keep_the_comments(page):
    from mekatronik.gui.widgets import ANOTHER, DISABLED, LAUNCH, MACRO
    from mekatronik.model.keys import parse_target
    key(page, "T5").choose(MACRO)
    key(page, "capslock").choose("default")                           # the remap goes
    key(page, "leftmeta").choose(DISABLED)
    panel = key(page, "T3")
    panel.choose(ANOTHER)
    panel.target_chosen(parse_target("f14"))
    panel = key(page, "f12")
    panel.choose(LAUNCH)
    panel.command.setText("konsole")
    panel.command_changed()
    key(page, "f11").choose(ANOTHER)                                   # a standard key: a remap
    assert page.dirty and page.save_button.isEnabled()
    assert page.count.text() == "T13–T20 in use: 1 of 8"
    assert page.save()
    text = page.path.read_text()
    assert "# my gaming profile" in text and "# greets" in text
    assert 'T5 = { macro = "hello" }' in text and 'T3 = { key = "f14" }' in text
    assert 'f12 = { launch = "konsole" }' in text
    assert "capslock" not in text and 'leftmeta = "none"' in text and 'f11 = "f13"' in text
    assert not page.dirty and not page.save_button.isEnabled()
    assert page.view.bindings["f12"] == LAUNCH and page.view.bindings["leftmeta"] == DISABLED


def test_revert(page):
    from mekatronik.gui.widgets import MACRO
    key(page, "T6").choose(MACRO)
    assert page.dirty
    page.revert()
    assert not page.dirty and "T6" not in page.view.bindings


def test_macros(page, monkeypatch, qtbot):
    from PySide6.QtWidgets import QMessageBox
    from mekatronik.model.profile import Delay, Press, Release
    macros = page.macros
    assert [macros.names.item(i).text() for i in range(macros.names.count())] == ["hello"]
    assert macros.keys.rows == [("Tap", 0x0B), ("Tap", 0x0C)]
    macros.names.item(0).setText("greet")                             # renamed in place: the keys follow
    qtbot.waitUntil(lambda: page.doc.macro_names() == ["greet"], timeout=2000)
    assert page.profile.keys[next(iter(page.profile.keys))].name == "greet"
    macros.duplicate()
    assert page.doc.macro_names() == ["greet", "greet-2"] and macros.current == "greet-2"
    macros.keys.table.selectRow(0)
    macros.keys.insert([("Delay", 75)])
    assert page.profile.macros["greet-2"].events == [Press(0x0B), Release(0x0B), Delay(75), Press(0x0C),
                                                       Release(0x0C)]
    assert not page.report.warnings.get("delay_rounded")           # checked only when a key runs it
    page.view.select("T7")
    page.panel.choose("macro")
    page.panel.macro.setCurrentText("greet-2")
    page.panel.macro_chosen(page.panel.macro.currentIndex())
    assert page.report.warnings["delay_rounded"] == ["greet-2: 75 ms -> 100 ms"]
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    macros.set_kind("Text")
    macros.text.set_text("Ciao!", "it")
    macros.text.changed.emit()
    macros.flush()
    assert page.doc.doc["macros"]["greet-2"]["text"] == "Ciao!"
    macros.set_kind("Keys")                                            # the keys of the text, as events
    assert macros.keys.rows[0] == ("Press", 0xE1)
    macros.select("greet")
    macros.delete()
    assert "T1" not in page.view.bindings and page.doc.macro_names() == ["greet-2"]
    assert page.view.bindings["T7"] == "macro"


def test_copy_macros_from_another_profile(page):
    from mekatronik.storage import paths
    page.macros.copy_from(paths.profiles_dir() / "office.toml")
    assert page.doc.macro_names() == ["hello", "hi"]


def test_iss(page):
    combo = page.iss["leftshift"]
    combo.setCurrentIndex(combo.findData("next"))
    combo.activated.emit(combo.currentIndex())
    assert page.profile.iss == {0xE1: "next"}


def test_unsaved_changes_asked_before_leaving(page, monkeypatch, qtbot):
    from PySide6.QtWidgets import QMessageBox
    from mekatronik.gui.widgets import MACRO
    from mekatronik.storage import paths
    key(page, "T6").choose(MACRO)
    answer(monkeypatch, QMessageBox.StandardButton.Cancel)
    item = page.files.currentItem()
    item.setText("renamed")                                            # rename refused: the edits stay
    qtbot.waitUntil(lambda: page.files.currentItem().text() == "gaming", timeout=2000)
    assert page.path.stem == "gaming" and page.dirty
    page.files.setCurrentRow(1)                                        # office: not left either
    assert page.path.stem == "gaming"
    answer(monkeypatch, QMessageBox.StandardButton.Save)
    page.files.currentItem().setText("fps")
    qtbot.waitUntil(lambda: page.path.stem == "fps", timeout=2000)
    assert page.path == paths.profiles_dir() / "fps.toml" and not page.dirty
    assert "T6 = " in page.path.read_text() and 'name = "fps"' in page.path.read_text()


def test_new_duplicate_delete(page, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mekatronik.storage import paths
    page.duplicate()
    assert (paths.profiles_dir() / "gaming-2.toml").exists()
    page.new()
    assert page.path == paths.profiles_dir() / "profile.toml" and page.profile.keys == {}
    answer(monkeypatch, QMessageBox.StandardButton.Yes)
    page.delete()
    assert not (paths.profiles_dir() / "profile.toml").exists() and page.path is not None


def test_unreadable_file(page):
    from mekatronik.storage import paths
    (paths.profiles_dir() / "broken.toml").write_text('name = "x\n')
    page.refresh_list()
    item = page.select_path(paths.profiles_dir() / "broken.toml")
    assert item.data(256)[1]                                           # warned in the list
    assert page.stack.currentWidget() is page.unreadable and page.doc is None


def test_edit_from_the_keyboard_tab(page):
    from mekatronik.storage import paths
    window = page.window
    window.tabs.setCurrentIndex(0)
    window.edit_profile(str(paths.profiles_dir() / "office.toml"))
    assert window.tabs.currentWidget() is page and page.path.stem == "office"


def test_apply_warns_of_unsaved_changes(page, qtbot):
    from mekatronik.gui.widgets import MACRO, Confirm
    key(page, "T6").choose(MACRO)
    keyboard_page = page.window.keyboard_page
    keyboard_page.apply_profile(3, page.path)
    qtbot.waitUntil(lambda: bool([d for d in keyboard_page.findChildren(Confirm) if d.isVisible()]), timeout=5000)
    dialog = [d for d in keyboard_page.findChildren(Confirm) if d.isVisible()][0]
    assert "not saved" in " ".join(label.text() for label in dialog.findChildren(type(page.count)))
    dialog.reject()


def test_import_from_a_slot(page, qtbot):
    from mekatronik.storage import paths
    keyboard_page = page.window.keyboard_page
    keyboard_page.apply_profile(3, paths.profiles_dir() / "office.toml")
    confirm(qtbot, keyboard_page)
    qtbot.waitUntil(lambda: keyboard_page.cards[2].name.text() == "office", timeout=10000)
    page.import_slot(3)
    qtbot.waitUntil(lambda: (paths.profiles_dir() / "slot-3.toml").exists(), timeout=10000)
    text = (paths.profiles_dir() / "slot-3.toml").read_text()
    assert text.startswith("# Read from slot 3") and "events" in text
    assert page.path.stem == "slot-3" and page.profile.macros
    assert page.files.currentItem().data(256)[0] is None
    office = page.select_path(paths.profiles_dir() / "office.toml")
    assert office.data(256)[0] == "slot 3"                             # where it is on the keyboard


def test_import_windows_files(page, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QInputDialog
    from test_import import FEATURES, SINGLE_KEY, SLOT_2, vendor_dir
    from mekatronik.storage import paths
    directory = vendor_dir(tmp_path / "MEKA", {"Profile0.prof": FEATURES, "Profile1.prof": SLOT_2,
                                               "Profile2.prof": SINGLE_KEY})
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(directory))
    monkeypatch.setattr(QInputDialog, "getItem", lambda parent, title, label, items, current, editable:
                        (items[0], True))
    page.import_windows()
    assert [p.stem for p in sorted(paths.profiles_dir().glob("windows-*.toml"))] == [
        "windows-1", "windows-2", "windows-3"]
    text = (paths.sets_dir() / "windows.toml").read_text()
    assert '1 = "windows-1.toml"' in text and page.path.stem == "windows-1"


def test_picker(qtbot):
    from PySide6.QtWidgets import QWidget
    from mekatronik.gui.key_picker import KeyPicker, key_label, remap_ok, usage_of_code
    from mekatronik.model.keys import parse_target
    assert usage_of_code(30) == 0x04 and usage_of_code(183) == 0x68      # KEY_A, KEY_F13
    assert usage_of_code(113) is None                                   # KEY_MUTE: not a key code to pick
    assert remap_ok(0x68) and remap_ok(0xE0) and not remap_ok(0x87) and not remap_ok(0x66)
    assert key_label(parse_target("semicolon"), {"semicolon": "ò"}) == "ò"
    assert key_label(parse_target("kp1")) == "Keypad 1" and key_label(0x68) == "F13"
    picked = []
    parent = QWidget()
    qtbot.addWidget(parent)
    picker = KeyPicker(parent, {})
    picker.picked.connect(picked.append)
    assert picker.pick_code(30) and picked == [0x04]


def test_recorded_events():
    from mekatronik.gui.macro_editor import events_of, recorded_events, rows_of
    from mekatronik.model.profile import Delay, Press, Release
    keys = [(1000, False, 4), (1000, True, 0xE1), (1010, True, 4), (1090, False, 4), (1400, True, 5)]
    events = recorded_events(keys)        # a release with no press left out; Shift and b released at the end
    assert events == [Press(0xE1), Press(4), Delay(100), Release(4), Delay(300), Press(5), Release(5),
                      Release(0xE1)]
    assert events_of(rows_of(events)) == events
    assert rows_of(events)[-2:] == [("Tap", 5), ("Release", 0xE1)]


def test_rename_in_place_survives_a_refresh(page, qtbot):
    """The list is rebuilt when files or the keyboard change, but not under a name being typed."""
    from PySide6.QtWidgets import QAbstractItemView
    page.new()                                                         # a new file: the folder changes
    assert page.files.state() == QAbstractItemView.State.EditingState
    page.devices.updated.emit(page.window.keyboard_page.port)          # a key event of the keyboard
    qtbot.wait(600)
    assert page.files.state() == QAbstractItemView.State.EditingState


def test_recording_stops_when_the_editor_goes(page):
    keys = page.macros.keys
    page.bar.setCurrentIndex(1)
    page.window.tabs.setCurrentWidget(page)
    keys.record.setChecked(True)
    assert keys.recorder.keys == []
    keys.recorder.add(1000, True, 30)
    assert keys.rows[-1] == ("Press", 4) and keys.table.rowCount() == len(keys.rows)   # shown at once
    keys.recorder.add(1100, False, 30)
    page.bar.setCurrentIndex(0)                                        # the Binding tab: recording ends
    assert not keys.record.isChecked() and keys.recorder.keys is None
    assert keys.rows[-3:] == [("Press", 4), ("Delay", 100), ("Release", 4)]


def test_delays(page, qtbot):
    """A delay typed out of range is limited, anything else is 0; the editor and Set Delay step by 50 ms."""
    from mekatronik.gui.macro_editor import DelayBox, delay_value
    from mekatronik.model.validate import DELAY_MAX_MS
    assert delay_value("789789789") == DELAY_MAX_MS and delay_value("abc") == 0 and delay_value("250 ms") == 250
    box = DelayBox()
    qtbot.addWidget(box)
    box.lineEdit().setText("99999999")
    box.interpretText()
    assert box.value() == DELAY_MAX_MS
    box.setValue(100)
    box.stepBy(1)                                                      # an arrow or the wheel
    assert box.value() == 150
    keys = page.macros.keys
    keys.table.selectRow(0)
    keys.insert([("Delay", 100)])
    keys.insert([("Tap", 4), ("Delay", 300)])
    keys.table.item(1, 2).setText("12x")                               # typed in the table: no message, 0
    assert keys.rows[1] == ("Delay", 0)
    keys.select_rows([1, 2, 3])
    assert keys.set_delay.isEnabled() and keys.selected_delays() == [1, 3]
    dialog, box = keys.ask_delay()
    box.setValue(200)
    dialog.accept()
    assert keys.rows[1] == ("Delay", 200) and keys.rows[3] == ("Delay", 200) and keys.rows[2] == ("Tap", 4)
    assert page.doc.doc["macros"]["hello"]["events"] == "h 200ms a 200ms i"
    keys.select_rows([2])
    assert not keys.set_delay.isEnabled()
