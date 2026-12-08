"""The parts of the configuration program that only Windows has."""
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")


class Devices:
    """background() as the GUI's, but at once."""

    def background(self, fn, done):
        try:
            result = fn()
        except Exception as e:      # noqa: BLE001 (as a Future keeps any)
            done(None, e)
        else:
            done(result, None)


def test_new_ports_setting(qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from mekatronik.gui import settings_page, winsession
    from mekatronik.transport import DeviceError, windriver
    installed, asked, shown = [False], [], []
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: installed[0])

    def elevated(*args):
        asked.append(args)
        installed[0] = args[-1] == "on"
        return 0
    monkeypatch.setattr(windriver, "run_elevated", elevated)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: shown.append(text))
    window = SimpleNamespace(agent=SimpleNamespace(running=False), devices=Devices(),
                             setting_changed=lambda *args: None)
    page = settings_page.SettingsPage(window)
    qtbot.addWidget(page)
    assert not page.ports.isChecked()
    page.ports.setChecked(True)
    assert asked == [("driver", "--new-ports", "on")] and page.ports.isChecked() and page.ports.isEnabled()
    assert not shown

    def declined(*args):
        raise DeviceError("administrator rights were not given: nothing was changed")
    monkeypatch.setattr(windriver, "run_elevated", declined)
    page.ports.setChecked(False)                     # the prompt declined: the box shows what is still true
    assert page.ports.isChecked() and "were not given" in shown.pop()
    monkeypatch.setattr(windriver, "run_elevated", lambda *args: 3)
    monkeypatch.setattr(windriver, "failure", lambda code: "the task was not removed")
    page.ports.setChecked(False)
    assert page.ports.isChecked() and shown.pop() == "Not changed: the task was not removed"
    assert winsession.set_bind_new_ports(True) == "the task was not removed"
