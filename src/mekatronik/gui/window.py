"""The main window: the keyboard worked on, the agent's state, the tabs, the write overlay."""
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from mekatronik.gui import geometry, session
from mekatronik.gui.about_page import AboutPage
from mekatronik.gui.keyboard_page import KeyboardPage, setting
from mekatronik.gui.profiles_page import ProfilesPage
from mekatronik.gui.sets_page import SetsPage
from mekatronik.gui.settings_page import SettingsPage
from mekatronik.gui.widgets import GOOD, WARNING, Overlay, dim, font, icon_label, restyle
from mekatronik.layouts import xkb

SOURCE_ICONS = Path(__file__).resolve().parents[3] / "linux" / "icons" / "hicolor"   # running from the source tree


def app_icon():
    fallback = QIcon()
    for size in (16, 22, 24, 32, 48, 64, 128, 256):
        path = SOURCE_ICONS / f"{size}x{size}" / "apps" / "Mekatronik.png"
        if path.is_file():
            fallback.addFile(str(path))
    return QIcon.fromTheme("Mekatronik", fallback)


def layout_legends():
    """The legends of the main block in the layout of the settings (the desktop's by default)."""
    name = setting("layout") or session.desktop_layout()
    try:
        layout = xkb.Layout(name, {c for c in map(geometry.code, geometry.KEYS) if c is not None})
    except xkb.LayoutError:
        layout = None
    return geometry.legends(layout)


class Window(QMainWindow):
    def __init__(self, devices, connection, direct=False):
        super().__init__()
        self.devices, self.direct = devices, direct
        self.problem = ""
        self.setWindowTitle("Mekatronik")
        self.agent = session.Agent(connection, self.agent_changed)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addLayout(self._header())
        self.banner = self._banner()
        layout.addWidget(self.banner)
        self.tabs = QTabWidget()
        self.overlay = Overlay(central)
        self.overlay_stop = self.overlay.stop
        self.keyboard_page = KeyboardPage(self)
        self.profiles_page = ProfilesPage(self)
        self.sets_page = SetsPage(self)
        self.settings_page = SettingsPage(self)
        for page, icon, label in ((self.keyboard_page, "input-keyboard", "Keyboard"),
                                  (self.profiles_page, "document-edit", "Profiles"),
                                  (self.sets_page, "view-list-details", "Sets"),
                                  (self.settings_page, "configure", "Settings"),
                                  (AboutPage(self), "help-about", "About")):
            self.tabs.addTab(page, QIcon.fromTheme(icon), label)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self.overlay.raise_()
        self.set_legends()
        devices.keyboards_changed.connect(self.keyboards_changed)
        devices.updated.connect(lambda port: port == self.keyboard_page.port and self.show_header())
        devices.failed.connect(lambda title, text: QMessageBox.warning(self, title, text))
        self.agent_changed(self.agent.running)
        self.keyboards_changed()

    def _header(self):
        row = QHBoxLayout()
        image = QLabel()
        image.setPixmap(self.windowIcon().pixmap(36, 36))
        row.addWidget(image)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.model = font(QLabel("MEKA G-Unit"), 1.15, True)
        names.addWidget(self.model)
        self.chooser = font(QComboBox(), 1.15, True)     # only while more than one keyboard is connected
        self.chooser.currentIndexChanged.connect(lambda i: i >= 0 and self.choose(self.chooser.itemData(i)))
        self.chooser.hide()
        names.addWidget(self.chooser)
        self.port = dim("", False)
        names.addWidget(self.port)
        row.addLayout(names)
        row.addStretch()
        state = QVBoxLayout()
        state.setSpacing(0)
        self.active = font(QLabel(), 1.0, True)
        self.active.setAlignment(Qt.AlignmentFlag.AlignRight)
        state.addWidget(self.active)
        self.agent_state = QLabel()
        self.agent_state.setAlignment(Qt.AlignmentFlag.AlignRight)
        state.addWidget(self.agent_state)
        row.addLayout(state)
        return row

    def _banner(self):
        banner = QFrame()
        banner.setObjectName("banner")
        banner.setStyleSheet("#banner { background: rgba(246, 116, 0, 40); border: 1px solid rgba(246, 116, 0, 150); "
                             "border-radius: 4px; }")
        row = QHBoxLayout(banner)
        row.addWidget(icon_label("dialog-warning", 22))
        row.addWidget(QLabel("Mekatronik Agent is not running: launch keys do nothing, and the lights are not sent "
                             "again when the keyboard is plugged in."), 1)
        start = QPushButton("Start it")
        start.clicked.connect(self.start_agent)
        row.addWidget(start)
        settings = QPushButton("Settings…")
        settings.clicked.connect(lambda: self.tabs.setCurrentWidget(self.settings_page))
        row.addWidget(settings)
        return banner

    def start_agent(self):
        error = self.agent.start()
        if error:
            QMessageBox.warning(self, "Mekatronik Agent", error)

    def agent_changed(self, running):
        self.banner.setVisible(not running)
        color = GOOD if running else WARNING
        self.agent_state.setText(f'<span style="color:{color.name()}">●</span> Mekatronik Agent '
                                 + ("running" if running else "not running"))
        if hasattr(self, "settings_page"):
            self.settings_page.agent_changed(running)

    def keyboards_changed(self):
        ports = sorted(self.devices.keyboards)
        current = self.keyboard_page.port
        self.chooser.blockSignals(True)
        self.chooser.clear()
        for port in ports:
            self.chooser.addItem(f"MEKA G-Unit · port {port}", port)
        self.chooser.blockSignals(False)
        self.chooser.setVisible(len(ports) > 1)
        self.model.setVisible(len(ports) <= 1)
        port = current if current in ports else (ports[0] if ports else None)
        if ports:
            self.chooser.setCurrentIndex(ports.index(port))
        self.choose(port)

    def choose(self, port):
        if port != self.keyboard_page.port or port is None:
            self.keyboard_page.set_port(port)
        self.show_header()

    def show_header(self):
        keyboard = self.devices.keyboards.get(self.keyboard_page.port)
        if keyboard is None:
            self.port.setText(self.problem or "not connected")
            self.active.setText("")
            return
        port = "" if len(self.devices.keyboards) > 1 else f"Port {keyboard.port} · "
        self.port.setText(f"{port}firmware {keyboard.firmware or '…'}")
        mode = {"normal": "Normal mode", "game": "Game mode"}.get(keyboard.mode, "mode not known")
        self.active.setText(f"Slot {keyboard.active} active · {mode}" if keyboard.active else "")

    def setting_changed(self, section, name):
        if (section, name) == ("keyboard", "layout"):
            self.set_legends()
        elif section == "keyboard" and name.startswith("lights"):
            self.keyboard_page.lights_changed(sent=False)
        elif (section, name) == ("keyboard", "share") and self.profiles_page.doc is not None:
            self.profiles_page.evaluate()

    def set_legends(self):
        legends = layout_legends()
        self.keyboard_page.view.set_legends(legends)
        self.keyboard_page.bindings.set_legends(legends)
        self.sets_page.view.set_legends(legends)
        self.profiles_page.set_legends(legends)

    def edit_profile(self, file):
        self.tabs.setCurrentWidget(self.profiles_page)
        page = self.profiles_page
        if file is not None and (page.path is None or Path(file).resolve() != page.path.resolve()) and page.settle():
            page.refresh_list()
            page.select_path(file)

    def activate(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.PaletteChange:   # the desktop's theme changed
            QTimer.singleShot(0, restyle)    # once every widget has the new palette
        super().changeEvent(event)

    def closeEvent(self, event):
        if not self.profiles_page.settle():
            event.ignore()
            return
        self.agent.close()
        self.devices.close()
        super().closeEvent(event)
