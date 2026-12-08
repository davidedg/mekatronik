"""The Settings tab: what the GUI does with the keyboard, and the agent. Each change is saved at once in
settings.toml (comments kept)."""
import sys

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QRadioButton, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

from mekatronik import layouts
from mekatronik.gui.native import WINDOWS, session
from mekatronik.gui.widgets import GOOD, WARNING, InfoPopup, info_button
from mekatronik.storage import paths, settings, state
from mekatronik.storage.profiles import FileError

LAYOUTS = [("us", "English (US)"), ("it", "Italian"), ("gb", "English (UK)"), ("de", "German"), ("fr", "French"),
           ("es", "Spanish")]
SHARE = [("auto", "Only when the data would exceed 4096 bytes"), ("always", "Always"), ("never", "Never")]
ICONS = [("default", "Follows the desktop theme"), ("darktheme", "For a dark panel"),
         ("brighttheme", "For a bright panel"), ("electronic1", "Electronic")]

_WHY = ("Mekatronik uses only the drivers that come with Windows, which do not pass on the Instant Shift: "
        "without the slot in the key, a launch key pressed while shifting runs the command of the active slot "
        "instead of the shifted one. ")
_COST = ("The setting applies to the next write. Macros, single keys and lights are not affected. Launch keys "
         "written with the slot have not been tried with the keyboard maker's software.")
_WIN = ("Recommended to leave enabled. On Windows, the keyboard maker's original software uses a custom filter "
        "driver. " + _WHY.replace("Mekatronik uses", "Mekatronik instead uses") + _COST)
NEW_PORTS_NOTE = ("[Requires Admin] When enabled, a Scheduled Task will be created to automatically reconfigure the "
                  "WinUSB driver when the keyboard is plugged into a different port. If disabled, the GUI still "
                  "prompts for the configuration if required.")
LAUNCH_SLOT_NOTE = (_WIN if sys.platform == "win32" else
                    "Recommended to leave disabled, unless the keyboard is also used on Windows (dual boot): Linux "
                    "knows the shifted slot without it. On Windows, " + _WHY + _COST)


def get(section, name):
    try:
        return settings.get(section, name)
    except FileError:
        return settings.DEFAULTS[section][name]


class Note(QLabel):
    """A wrapped text that asks for the height of all its lines at the width it got: nested in a form row the
    layouts give it less than that (Breeze: the last line was cut off)."""

    def __init__(self, text):
        super().__init__(text)
        self.setWordWrap(True)
        self.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setMinimumHeight(self.heightForWidth(self.width()))


class SettingsPage(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        outer = QHBoxLayout(inner)
        column = QVBoxLayout()
        outer.addStretch()
        outer.addLayout(column, 4)
        outer.addStretch()
        files = InfoPopup(self, "Files", lambda: [
            ("Settings:", str(settings.settings_path())), ("Profiles:", str(paths.profiles_dir())),
            ("Sets:", str(paths.sets_dir())), ("State:", str(state.state_path()))],
            [("Open the folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.config_dir()))))])
        corner = QVBoxLayout()
        corner.addWidget(info_button(files))
        corner.addStretch()
        outer.addLayout(corner)
        column.addWidget(self._keyboard())
        column.addWidget(self._system())
        column.addStretch()
        self.setWidget(inner)

    def save(self, section, name, value):
        try:
            settings.set(section, name, value)
        except (OSError, FileError) as e:
            QMessageBox.warning(self, "Settings", f"Not saved: {e}")
            return
        self.window.setting_changed(section, name)

    def _combo(self, section, name, choices, first=None):
        combo = QComboBox()
        for value, label in ([first] if first else []) + choices:
            combo.addItem(label, value)
        current = combo.findData(get(section, name))
        combo.setCurrentIndex(max(0, current))
        combo.currentIndexChanged.connect(lambda i: self.save(section, name, combo.itemData(i)))
        return combo

    def _check(self, section, name, text):
        box = QCheckBox(text)
        box.setChecked(get(section, name))
        box.toggled.connect(lambda on: self.save(section, name, on))
        return box

    def _keyboard(self):
        box = QGroupBox("Keyboard")
        form = QFormLayout(box)
        desktop = session.desktop_layout()
        # Windows: its own layouts by their Windows names, the user's first (layouts.names)
        choices = layouts.names() if WINDOWS else LAYOUTS
        first = f"The layout you type with ({desktop})" if WINDOWS else f"The desktop's layout ({desktop})"
        form.addRow("Keyboard layout:", self._combo("keyboard", "layout", choices, ("", first)))
        form.addRow("Share identical macros:", self._combo("keyboard", "share", SHARE))
        form.addRow("", self._check("keyboard", "verify", "Read back and compare after writing"))
        after = QVBoxLayout()
        group = QButtonGroup(box)
        for value, text in (("kept", "The slot that was active"), ("written", "The slot just written")):
            radio = QRadioButton(text)
            radio.setChecked(get("keyboard", "active_after") == value)
            radio.toggled.connect(lambda on, value=value: on and self.save("keyboard", "active_after", value))
            group.addButton(radio)
            after.addWidget(radio)
        form.addRow("Active afterwards:", after)
        at_once = self._check("keyboard", "lights_at_once", "Apply light changes at once")
        delay = QSpinBox(minimum=200, maximum=3000, singleStep=100, value=get("keyboard", "lights_delay_ms"),
                         suffix=" ms")
        delay.setEnabled(at_once.isChecked())
        at_once.toggled.connect(delay.setEnabled)
        delay.editingFinished.connect(lambda: self.save("keyboard", "lights_delay_ms", delay.value()))
        row = QHBoxLayout()
        row.addWidget(at_once)
        row.addSpacing(12)
        row.addWidget(QLabel("after"))
        row.addWidget(delay)
        row.addWidget(QLabel("without further changes"))
        row.addStretch()
        form.addRow("Lights:", row)
        launch = QVBoxLayout()      # the note right under its box (a form row of its own left a gap)
        launch.setSpacing(2)
        launch.addWidget(self._check("keyboard", "launch_slot_in_key", "Write the slot in launch keys"))
        launch.addWidget(Note(LAUNCH_SLOT_NOTE))
        form.addRow("Launch keys:", launch)
        return box

    def _system(self):
        box = QGroupBox("System")
        form = QFormLayout(box)
        row = QHBoxLayout()
        self.dot = QLabel("●")
        self.state = QLabel()
        self.toggle = QPushButton()
        self.toggle.clicked.connect(self.toggle_agent)
        row.addWidget(self.dot)
        row.addWidget(self.state)
        row.addSpacing(12)
        row.addWidget(self.toggle)
        row.addStretch()
        form.addRow("Mekatronik Agent:", row)
        login = QCheckBox("Start it when I log in")
        login.setChecked(session.starts_at_login())
        login.toggled.connect(self.start_at_login)
        form.addRow("", login)
        form.addRow("", self._check("agent", "launch_when_locked", "Run launch keys while the screen is locked"))
        icons = self._combo("agent", "icons", ICONS)
        icons.setToolTip("Applied at once")
        form.addRow("Tray icon:", icons)
        if WINDOWS:
            ports = QVBoxLayout()
            ports.setSpacing(2)
            self.ports = QCheckBox("Automatically set up keyboard on other USB ports")
            self.ports.setChecked(session.binds_new_ports())
            self.ports.toggled.connect(self.new_ports)
            ports.addWidget(self.ports)
            ports.addWidget(Note(NEW_PORTS_NOTE))
            form.addRow("USB ports:", ports)
        self.agent_changed(self.window.agent.running)
        return box

    def agent_changed(self, running):
        self.dot.setStyleSheet(f"color: {(GOOD if running else WARNING).name()};")
        self.state.setText("Running" if running else "Not running")
        self.toggle.setText("Quit it" if running else "Start it")

    def toggle_agent(self):
        agent = self.window.agent
        error = agent.quit() if agent.running else agent.start()
        if error:
            QMessageBox.warning(self, "Mekatronik Agent", error)

    def start_at_login(self, on):
        try:
            session.set_start_at_login(on)
        except OSError as e:
            QMessageBox.warning(self, "Mekatronik Agent", f"Not changed: {e}")


    def new_ports(self, on):
        """The administrator prompt is waited for off the GUI thread; the box then shows what is true."""
        self.ports.setEnabled(False)

        def done(refused, error):
            self.ports.setEnabled(True)
            with QSignalBlocker(self.ports):
                self.ports.setChecked(session.binds_new_ports())
            if error or refused:
                QMessageBox.warning(self, "Mekatronik", f"Not changed: {error or refused}")
        self.window.devices.background(lambda: session.set_bind_new_ports(on), done)
