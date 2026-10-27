"""The Sets tab, offscreen: every change saved at once (comments kept), the Instant Shift a set changes over
the profiles', the set's lights with zones left as they are, and a set made from what the keyboard holds."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")
pytest.importorskip("gi.repository.GLib")

from test_gui import PROFILE, bus, confirm, gui  # noqa: E402,F401  (fixtures)

HOME = '''# my usual set
schema = 1
name = "home"

[slots]
1 = "greet"
2 = "gone"

[lights]
logo = "off"
'''


@pytest.fixture
def page(gui, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mekatronik.storage import paths
    window, _ = gui
    paths.profiles_dir().mkdir(parents=True, exist_ok=True)
    (paths.profiles_dir() / "greet.toml").write_text(PROFILE + "[iss]\nleftshift = 2\n")
    (paths.profiles_dir() / "office.toml").write_text(PROFILE.replace("greet", "office"))
    paths.sets_dir().mkdir(parents=True, exist_ok=True)
    (paths.sets_dir() / "home.toml").write_text(HOME)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: pytest.fail(a[2]))
    page = window.sets_page
    page.refresh_list()
    page.select_path(paths.sets_dir() / "home.toml")
    return page


def choose(combo, text):
    combo.setCurrentIndex(combo.findText(text))
    combo.activated.emit(combo.currentIndex())


def test_set_shown(page):
    assert page.profile_combos[1].currentText() == "greet"
    assert page.profile_combos[2].currentText() == "gone (not found)"
    assert page.profile_combos[3].currentText() == "Empty profile"
    assert page.iss_combos[1, "leftshift"].currentText() == "As in the profile (slot 2)"
    assert page.view.lights == {"wasd": "same", "arrows": "same", "keypad": "same", "logo": "off"}
    assert "cannot be applied" in page.check_line.text() and "gone" in page.check_line.text()
    assert page.files.currentItem().data(256)[1]                       # warned in the list


def test_changes_saved_at_once(page):
    from mekatronik.gui import geometry
    from mekatronik.storage.profiles import load_set
    choose(page.profile_combos[2], "office")
    choose(page.profile_combos[1], "Empty profile")
    choose(page.profile_combos[3], "greet")
    choose(page.iss_combos[3, "leftshift"], "Nothing")
    choose(page.iss_combos[3, "leftalt"], "Slot 1")
    page.view.step(geometry.BY_ID["w"], 1)                             # left as it is -> off
    text = page.path.read_text()
    assert "# my usual set" in text and '2 = "office"' in text and '3 = "greet"' in text and "1 =" not in text
    pset, report = load_set(page.path)
    assert not report.errors and pset.iss == {3: {0xE1: "none", 0xE2: 1}}
    assert pset.lights == {0: "off", 3: "off"}
    assert page.check_line.text().startswith("No errors") and page.saved.text().startswith("Saved")
    choose(page.iss_combos[3, "leftshift"], "As in the profile (slot 2)")
    choose(page.iss_combos[3, "leftalt"], "As in the profile (nothing)")
    assert "[iss]" not in page.path.read_text()


def test_new_from_the_keyboard(page, qtbot):
    from mekatronik.storage import paths
    keyboard_page = page.window.keyboard_page
    keyboard_page.apply_profile(3, paths.profiles_dir() / "office.toml")
    confirm(qtbot, keyboard_page)
    qtbot.waitUntil(lambda: keyboard_page.cards[2].name.text() == "office", timeout=10000)
    page.new_from_keyboard()
    assert page.path == paths.sets_dir() / "keyboard.toml"
    text = page.path.read_text()
    assert '3 = "office"' in text and "1 =" not in text and "[lights]" in text
    assert page.profile_combos[1].currentText() == "Empty profile"


def test_new_duplicate_rename_delete(page, qtbot):
    from mekatronik.storage import paths
    page.new()
    assert page.path == paths.sets_dir() / "set.toml" and page.check_line.text().startswith("No errors")
    page.select_path(paths.sets_dir() / "home.toml")
    page.duplicate()
    assert (paths.sets_dir() / "home-2.toml").exists() and page.path.stem == "home-2"
    page.files.currentItem().setText("away")
    qtbot.waitUntil(lambda: page.path.stem == "away", timeout=2000)
    assert 'name = "away"' in page.path.read_text()
    page.delete()
    assert not (paths.sets_dir() / "away.toml").exists()


def test_applied_from_the_keyboard_tab(page):
    """The Keyboard tab's Apply set lists the sets made here."""
    keyboard_page = page.window.keyboard_page
    keyboard_page._fill_sets()
    assert [a.text() for a in keyboard_page.sets_menu.actions()] == ["home"]
