"""The on-screen display of profile, mode and backlight changes: a small box at the bottom right, above
the taskbar, like Windows' own volume flyout. Each change replaces the text at once and restarts the
time it stays; it never takes the focus nor the clicks, and leaves nothing in the Notification Center.

Not toasts: Windows queues toast banners and drops some when they come in bursts, and updates a shown
toast only in the Notification Center (documented; tried 2026-12-06). Peripheral software draws its own
display for the same reason. Not seen over exclusive full-screen games.
"""
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

SHOWN_MS = 1800
MARGIN = 16
WIDTH, HEIGHT = 260, 72
ICON = 40


class Osd(QWidget):
    def __init__(self, icon):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(WIDTH, HEIGHT)
        self.icon = icon
        self.title = self.text = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_text(self, title, text):
        self.title, self.text = title, text
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()        # without the taskbar
        self.move(area.right() - WIDTH - MARGIN + 1, area.bottom() - HEIGHT - MARGIN + 1)
        self.update()
        self.show()
        self.raise_()
        self.timer.start(SHOWN_MS)

    def paintEvent(self, event):
        dark = QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light
        background, foreground = (QColor(32, 32, 32, 240), QColor(255, 255, 255)) if dark else \
            (QColor(249, 249, 249, 245), QColor(0, 0, 0))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
        painter.fillPath(path, background)
        painter.setPen(QColor(128, 128, 128, 90))
        painter.drawPath(path)
        pad = (HEIGHT - ICON) // 2
        if not self.icon.isNull():
            self.icon.paint(painter, QRect(pad, pad, ICON, ICON))
        left = pad + ICON + 14
        painter.setPen(foreground)
        font = QFont(self.font())
        font.setPointSizeF(9)
        painter.setFont(font)
        painter.drawText(QRect(left, 12, WIDTH - left - 12, 20), Qt.AlignmentFlag.AlignVCenter, self.title)
        font.setPointSizeF(14)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(QRect(left, 30, WIDTH - left - 12, 30), Qt.AlignmentFlag.AlignVCenter, self.text)
        painter.end()
