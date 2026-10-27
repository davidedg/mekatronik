"""The Settings tab: what the GUI does with the keyboard, and the agent. Each change is saved at once in
settings.toml (comments kept)."""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QRadioButton, QScrollArea, QSpinBox, QVBoxLayout,
                               QWidget)

from mekatronik.gui import session
from mekatronik.gui.widgets import GOOD, WARNING, InfoPopup, info_button
from mekatronik.storage import paths, settings, state
from mekatronik.storage.profiles import FileError

LAYOUTS = [("us", "English (US)"), ("it", "Italian"), ("gb", "English (UK)"), ("de", "German"), ("fr", "French"),
           ("es", "Spanish")]
SHARE = [("auto", "Only when the data would exceed 4096 bytes"), ("always", "Always"), ("never", "Never")]
ICONS = [("default", "Follows the desktop theme"), ("darktheme", "For a dark panel"),
         ("brighttheme", "For a bright panel"), ("electronic1", "Electronic")]


def get(section, name):
    try:
        return settings.get(section, name)
    except FileError:
        return settings.DEFAULTS[section][name]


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
        form.addRow("Keyboard layout:", self._combo("keyboard", "layout", LAYOUTS,
                                                    ("", f"The desktop's layout ({desktop})")))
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

