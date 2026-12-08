"""The About tab: what the program is, where it lives, and the versions for a bug report."""
import pathlib
import platform
import sys

import PySide6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mekatronik import version
from mekatronik.gui.native import WINDOWS
from mekatronik.gui.widgets import dim, font, theme_icon
OWNER = "Mekatronik Agent" if WINDOWS else "the service mekatronikd"

PROJECT = "https://github.com/davidedg/mekatronik"
PROTOCOL = "https://github.com/davidedg/mekatronik-protocol"


def third_party():
    """The folder with the licences of what the Windows package brings along (Python, Qt, libusb...), or
    None: elsewhere those come from the system's own packages."""
    folder = pathlib.Path(sys.executable).parent / "licenses"
    return folder if getattr(sys, "frozen", False) and folder.is_dir() else None


def licence_line():
    line = "Licence: GPL-2.0-only. Text-to-keys method from ckb-next. Not affiliated with Thermaltake."
    folder = third_party()
    if folder:
        line += f' <a href="{QUrl.fromLocalFile(str(folder)).toString()}">Third-party software</a>.'
    return line



class AboutPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.addStretch()
        image = QLabel()
        image.setPixmap(window.windowIcon().pixmap(112, 112))
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(image)
        for text, scale, bold in (("Mekatronik", 2.0, True), (f"Version {version()}", 1.0, False)):
            label = font(QLabel(text), scale, bold)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)
        for text in ("Programs the on-board macros, remaps, profiles and lights of the Thermaltake Tt eSPORTS MEKA "
                     "G-Unit keyboard.",
                     f'<a href="{PROJECT}">Project page</a> · <a href="{PROTOCOL}">Protocol documentation</a> · '
                     f'<a href="{PROJECT}/issues">Report a problem</a>',
                     licence_line()):
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            label.setOpenExternalLinks(True)
            layout.addWidget(label)
        self.versions = dim("", False)
        self.versions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(12)
        layout.addWidget(self.versions)
        buttons = QHBoxLayout()
        buttons.addStretch()
        copy = QPushButton(theme_icon("edit-copy"), "Copy for a bug report")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.report()))
        buttons.addWidget(copy)
        about_qt = QPushButton("About Qt")
        about_qt.clicked.connect(QApplication.aboutQt)
        buttons.addWidget(about_qt)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()

    def showEvent(self, event):
        self.versions.setText(" · ".join(self.lines()[:3]))
        super().showEvent(event)

    def lines(self):
        lines = [f"mekatronik {version()}", f"Python {platform.python_version()}", f"PySide6 {PySide6.__version__}"]
        lines.append(f"through {OWNER}" if not self.window.direct else "direct access (--direct)")
        for keyboard in self.window.devices.keyboards.values():
            lines.append(f"keyboard on port {keyboard.port}: firmware {keyboard.firmware or '?'}")
        lines.append(f"{platform.system()} {platform.release()}, {QGuiApplication.platformName()}")
        return lines

    def report(self):
        return "\n".join(self.lines())
