"""Widgets shared by the pages: the drawn keyboard (lights or bindings), joined buttons, name lists, the
"i" popup, the timed confirmation, the write overlay, and small helpers."""
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QListWidget, QProgressBar, QPushButton, QSizePolicy,
                               QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget)

from mekatronik.gui import geometry as geo
from mekatronik.model import lights as lt

R = QPalette.ColorRole
GAME_RED = "#ed1c24"
WARNING = QColor("#f67400")
GOOD = QColor("#27ae60")
GLOW_DARK, GLOW_BRIGHT = QColor(255, 248, 230), QColor("#f5b041")   # lit keys on a dark / bright theme
UNCHANGED = "same"                    # a set's zone left as it is (sets only)
LEVELS = (lt.OFF, 0, 1, 2, 3, lt.PULSE)
LOGO_LEVELS = (lt.OFF, lt.PULSE)
MARKS = {UNCHANGED: "", lt.OFF: "", 0: "0", 1: "1", 2: "2", 3: "3", lt.PULSE: "∿"}
STRENGTH = {lt.OFF: 0.0, 0: 0.07, 1: 0.35, 2: 0.6, 3: 0.9, lt.PULSE: 0.7}
MACRO, ANOTHER, LAUNCH, DISABLED = "macro", "another", "launch", "disabled"   # what a key does (Binding)
CATEGORIES = ((MACRO, "Macro", QColor("#3daee9")), (ANOTHER, "Another key", QColor("#f67400")),
              (LAUNCH, "Launch", QColor("#b875dc")), (DISABLED, "Disabled", None))
COLORS = {name: color for name, _, color in CATEGORIES if color}


def font(widget, scale=1.0, bold=False):
    f = QFont(widget.font())
    f.setPointSizeF(f.pointSizeF() * scale)
    f.setBold(bold)
    widget.setFont(f)
    return widget


def dim(text, wrap=True):
    label = QLabel(text)
    label.setWordWrap(wrap)
    label.setForegroundRole(R.PlaceholderText)
    return label


# Names the icon theme may lack (Windows: Qt maps only its own list of names to Segoe Fluent Icons): another
# theme name, or a standard icon of the style.
_FALLBACK = {"document-import": "document-open", "edit-rename": "mail-message-new",
             "document-edit": "mail-message-new", "view-list-details": "format-justify-left",
             "configure": "document-properties",
             "dialog-ok": QStyle.StandardPixmap.SP_DialogApplyButton,
             "dialog-ok-apply": QStyle.StandardPixmap.SP_DialogApplyButton}


def theme_icon(name):
    """QIcon.fromTheme with a fallback for the names the platform's theme does not have."""
    icon = QIcon.fromTheme(name)
    if icon.isNull() and name in _FALLBACK:
        other = _FALLBACK[name]
        icon = QIcon.fromTheme(other) if isinstance(other, str) else QApplication.style().standardIcon(other)
    return icon


def icon_label(name, size=16):
    label = QLabel()
    label.setPixmap(theme_icon(name).pixmap(size, size))
    return label


def tool(icon, tip, action=None, menu=None):
    """A flat icon button (under a list)."""
    button = QToolButton()
    button.setIcon(theme_icon(icon))
    button.setToolTip(tip)
    button.setAutoRaise(True)
    if action:
        button.clicked.connect(action)
    if menu:
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    return button


class Chip(QWidget):
    """A small key for a legend, painted in the current theme."""

    def __init__(self, color=None, hatch=False, outline=None):
        super().__init__()
        self.color, self.hatch, self.outline = color, hatch, outline
        self.setFixedSize(16, 16)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        button = pal.color(R.Button)
        p.setBrush(blend(button, self.color, 0.55) if self.color else button)
        p.setPen(QPen(self.outline or pal.color(R.Mid), 1.8 if self.outline else 1.4))
        p.drawRoundedRect(QRectF(1, 1, 14, 14), 3, 3)
        if self.hatch:
            p.setBrush(QBrush(pal.color(R.Mid), Qt.BrushStyle.BDiagPattern))
            p.drawRoundedRect(QRectF(1, 1, 14, 14), 3, 3)


chip = Chip


def restyle():
    """Style sheets take their palette() colours when they are set: set them again after a theme change."""
    sheets = [(widget, widget.styleSheet()) for widget in QApplication.allWidgets() if widget.styleSheet()]
    for widget, sheet in sheets:
        widget.setStyleSheet("")
    for widget, sheet in sheets:
        widget.setStyleSheet(sheet)


class TagDelegate(QStyledItemDelegate):
    """A list entry with, on its right, a warning and a grey tag (where it is on the keyboard): the item's
    UserRole data is (tag or None, warning text or "")."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        tag, warning = index.data(Qt.ItemDataRole.UserRole) or (None, "")
        right = option.rect.right() - 6
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if tag:
            width = option.fontMetrics.horizontalAdvance(tag) + 18
            box = QRectF(right - width, option.rect.top() + 3, width, option.rect.height() - 6)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(option.palette.color(R.Mid))
            painter.drawRoundedRect(box, box.height() / 2, box.height() / 2)
            painter.setPen(option.palette.color(R.WindowText))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, tag)
            right = box.left() - 6
        if warning:
            theme_icon("dialog-warning").paint(painter, int(right - 16), option.rect.center().y() - 8, 16, 16)
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(size.height(), option.fontMetrics.height() + 12))


def name_list():
    """Names renamed in place as in a file manager: F2, or a click on the selected entry."""
    names = QListWidget()
    names.setItemDelegate(TagDelegate(names))
    names.setEditTriggers(QListWidget.EditTrigger.SelectedClicked | QListWidget.EditTrigger.EditKeyPressed)
    return names


def blend(a, b, t):
    return QColor.fromRgbF(a.redF() * (1 - t) + b.redF() * t, a.greenF() * (1 - t) + b.greenF() * t,
                           a.blueF() * (1 - t) + b.blueF() * t)


def segmented(names, current=None, colors=None):
    """Exclusive flat buttons joined by their borders -> (widget, {name: button}); colors: {name: the
    background when checked} (default: the highlight)."""
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    group = QButtonGroup(widget)
    buttons = {}
    style = ["QToolButton { background: palette(button); color: palette(button-text); border: 1px solid palette(mid);"
             " padding: 5px 14px; }",
             "QToolButton:hover { border-color: palette(highlight); }",
             "QToolButton:checked { background: palette(highlight); color: palette(highlighted-text); }",
             "QToolButton:disabled { color: palette(placeholder-text); }",
             "#first { border-top-left-radius: 4px; border-bottom-left-radius: 4px; }",
             "#middle, #last { border-left: none; }",
             "#last { border-top-right-radius: 4px; border-bottom-right-radius: 4px; }"]
    for i, name in enumerate(names):
        button = QToolButton()
        object_name = "first" if i == 0 else "last" if i == len(names) - 1 else "middle"
        button.setObjectName(object_name)
        button.setText(name)
        button.setCheckable(True)
        button.setChecked(name == current)
        button.setMinimumWidth(90)
        group.addButton(button)
        row.addWidget(button)
        buttons[name] = button
        if colors and name in colors:
            button.setProperty("color", name)
            style.append(f'QToolButton[color="{name}"]:checked {{ background: {colors[name]}; color: white; }}')
    widget.setStyleSheet("".join(style))
    return widget, buttons


class InfoPopup(QFrame):
    """The details of a tab (states, times, files), opened by its "i" button; rows are rebuilt by the
    page each time it opens."""

    def __init__(self, parent, title, rows=lambda: [], buttons=()):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("info")
        self.setStyleSheet("#info { background: palette(window); border: 1px solid palette(mid); "
                           "border-radius: 6px; }")
        self.rows = rows
        layout = QVBoxLayout(self)
        layout.addWidget(font(QLabel(title), 1.05, True))
        self.form = QFormLayout()
        layout.addLayout(self.form)
        if buttons:
            row = QHBoxLayout()
            row.addStretch()
            for text, action in buttons:
                button = QPushButton(text)
                button.clicked.connect(lambda _=False, action=action: (self.close(), action()))
                row.addWidget(button)
            layout.addLayout(row)

    def fill(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        for label, text in self.rows():
            value = QLabel(text)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if label is None:
                value.setForegroundRole(R.PlaceholderText)
                value.setWordWrap(True)
                self.form.addRow(value)
            else:
                self.form.addRow(label, value)

    def show_under(self, button):
        self.fill()
        self.adjustSize()
        corner = button.mapToGlobal(button.rect().bottomRight())
        screen = button.screen().availableGeometry()
        self.move(max(screen.left(), corner.x() - self.width()), corner.y() + 4)
        self.show()


def info_button(popup):
    """The square "i" button at the top right of a tab."""
    button = QToolButton()
    button.setIcon(theme_icon("help-about"))
    button.setToolTip("Details")
    button.setFixedSize(32, 32)
    button.clicked.connect(lambda: popup.show_under(button))
    return button


class Confirm(QDialog):
    """Asks before a write to the keyboard: the confirm button works only after WAIT seconds."""

    WAIT = 2

    def __init__(self, parent, title, text, action, details=()):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.action, self.left = action, self.WAIT
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(icon_label("dialog-warning", 32), 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        label = QLabel(text + "\n\nDo not type while it writes: meanwhile the keyboard releases all keys.")
        label.setWordWrap(True)
        label.setMinimumWidth(420)
        texts.addWidget(label)
        for line in details:
            detail = QLabel(f"• {line}")
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color: {WARNING.name()};")
            texts.addWidget(detail)
        row.addLayout(texts, 1)
        layout.addLayout(row)
        buttons = QDialogButtonBox()
        self.button = buttons.addButton(action, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self._tick)
        self._show_wait()
        self.timer.start()

    def _show_wait(self):
        self.button.setEnabled(self.left <= 0)
        self.button.setText(self.action if self.left <= 0 else f"{self.action} ({self.left})")

    def _tick(self):
        self.left -= 1
        self._show_wait()
        if self.left <= 0:
            self.timer.stop()


class Overlay(QWidget):
    """Over the window while writing: what is being written, the progress, the warning not to type, and
    a way to stop after the slot being written."""

    stop = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.hide()
        parent.installEventFilter(self)
        panel = QFrame(self)
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setAutoFillBackground(True)
        panel.setMinimumWidth(480)
        layout = QVBoxLayout(panel)
        self.title = font(QLabel(), 1.2, True)
        layout.addWidget(self.title)
        self.bar = QProgressBar()
        layout.addWidget(self.bar)
        self.line = dim("", True)
        layout.addWidget(self.line)
        warning = QHBoxLayout()
        warning.addWidget(icon_label("dialog-warning", 22))
        warning.addWidget(QLabel("Do not type until it is done: meanwhile the keyboard releases all keys."), 1)
        layout.addLayout(warning)
        self.stop_button = QPushButton("Stop after this slot")
        self.stop_button.clicked.connect(self._stop)
        layout.addWidget(self.stop_button, 0, Qt.AlignmentFlag.AlignRight)
        outer = QVBoxLayout(self)
        outer.addWidget(panel, 0, Qt.AlignmentFlag.AlignCenter)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self, event):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 150))

    def start(self, title, steps, can_stop):
        self.title.setText(title)
        self.bar.setRange(0, steps)
        self.bar.setValue(0)
        self.line.setText("")
        self.stop_button.setVisible(can_stop)
        self.stop_button.setEnabled(True)
        self.stop_button.setText("Stop after this slot")
        self.setGeometry(self.parent().rect())
        self.raise_()
        self.show()

    def step(self, title=None, line=None):
        if title is not None:
            self.title.setText(title)
            self.bar.setValue(self.bar.value() + 1)
        if line is not None:
            self.line.setText(line)

    def _stop(self):
        self.stop_button.setEnabled(False)
        self.stop_button.setText("Stopping after this slot…")
        self.stop.emit()


class KeyboardView(QWidget):
    """The drawn keyboard. Lights: the four zones lit by level, changed on the keys (left click or wheel up
    raises towards pulse, right click or wheel down lowers towards off, stopping at the ends); with
    applied, the zones that differ from it are dashed; with unchanged (a set), one more level below off:
    left as it is, hatched."""

    changed = Signal()

    def __init__(self, lights=None, applied=None, unchanged=False):
        super().__init__()
        self.lights = dict(lights or {})     # zone name -> value
        self.applied, self.unchanged = applied, unchanged
        self.legends = {}
        self.setMinimumSize(620, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self):
        return QSize(1000, 300)

    def set_legends(self, legends):
        self.legends = legends
        self.update()

    def set_lights(self, lights, applied=None):
        self.lights = dict(lights)
        if applied is not None:
            self.applied = dict(applied)
        self.update()

    def _frame(self):
        margin = 0.35
        s = min(self.width() / (geo.WIDTH + 2 * margin), self.height() / (geo.HEIGHT + 2 * margin))
        return s, (self.width() - geo.WIDTH * s) / 2, (self.height() - geo.HEIGHT * s) / 2 - geo.TOP * s

    @staticmethod
    def path(key, s, ox, oy, gap=0.07):
        def rect(x, y, w, h):
            path = QPainterPath()
            path.addRoundedRect(QRectF(ox + (x + gap) * s, oy + (y + gap) * s, (w - 2 * gap) * s, (h - 2 * gap) * s),
                                0.12 * s, 0.12 * s)
            return path
        if key.iso_enter:   # 1.5 wide on the Tab row, 1.25 on the Caps Lock row
            return rect(key.x, key.y, 1.5, 1.0).united(rect(key.x + 0.25, key.y + 0.5, 1.25, 1.5))
        return rect(key.x, key.y, key.w, key.h)

    @staticmethod
    def zone(key):
        return next((zone for zone, ids in geo.LIGHT_ZONES.items() if key.id in ids), None)

    def key_at(self, position):
        s, ox, oy = self._frame()
        return next((key for key in geo.KEYS if self.path(key, s, ox, oy).contains(position)), None)

    def step(self, key, delta):
        zone = key and self.zone(key)
        if not zone or zone not in self.lights:
            return
        values = [UNCHANGED] * self.unchanged + list(LOGO_LEVELS if zone == "logo" else LEVELS)
        i = max(0, min(len(values) - 1, values.index(self.lights[zone]) + delta))
        if values[i] != self.lights[zone]:
            self.lights[zone] = values[i]
            self.update()
            self.changed.emit()

    def mousePressEvent(self, event):
        self.step(self.key_at(event.position()), -1 if event.button() == Qt.MouseButton.RightButton else 1)

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.step(self.key_at(event.position()), 1 if event.angleDelta().y() > 0 else -1)

    def _style(self, key, pal):
        """(fill, legend colour, pen, hatch colour or None) of a key."""
        button, text, mid = pal.color(R.Button), pal.color(R.ButtonText), pal.color(R.Mid)
        dimmed = pal.color(R.PlaceholderText)
        zone = self.zone(key)
        value = self.lights.get(zone) if zone else None
        if value is None:
            return blend(button, pal.color(R.Window), 0.7), dimmed, QPen(mid, 1), None
        glow = GLOW_DARK if pal.color(R.Window).lightness() < 128 else GLOW_BRIGHT
        if value == UNCHANGED:
            hatch = QColor(glow)
            hatch.setAlpha(110 if glow == GLOW_DARK else 170)
            return button, dimmed, QPen(glow, 1.6), hatch
        strength = STRENGTH[value]
        pen = QPen(glow, 1.6)     # off too: the keys that can light stand out
        if self.applied is not None and value != self.applied.get(zone):
            pen = QPen(pal.color(R.Highlight), 2.2, Qt.PenStyle.DashLine)
        return blend(button, glow, strength), QColor("#232629") if strength > 0.5 else text, pen, None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        s, ox, oy = self._frame()
        p.setPen(QPen(pal.color(R.Mid), 1))
        p.setBrush(blend(pal.color(R.Window), pal.color(R.Base), 0.5))
        p.drawRoundedRect(QRectF(ox - 0.3 * s, oy + (geo.TOP - 0.3) * s, (geo.WIDTH + 0.6) * s, (geo.HEIGHT + 0.6) * s),
                          0.35 * s, 0.35 * s)
        for key in geo.KEYS:
            path = self.path(key, s, ox, oy)
            fill, text, pen, hatch = self._style(key, pal)
            p.setPen(pen)
            p.setBrush(fill)
            p.drawPath(path)
            if hatch is not None:
                p.setBrush(QBrush(hatch, Qt.BrushStyle.BDiagPattern))
                p.drawPath(path)
            legend = key.legend or self.legends.get(key.id, "")
            if key.id == "space":
                legend = ""
            f = QFont(self.font())
            f.setBold(key.kind in (geo.T, geo.LOGO))
            f.setItalic(key.kind == geo.LOGO)    # as printed on the keyboard
            size = s * (0.42 if key.kind == geo.LOGO else 0.27 if key.h >= 1 else 0.22)
            f.setPixelSize(max(7, int(size)))
            p.setFont(f)
            while p.fontMetrics().horizontalAdvance(legend) > key.w * s * 0.86 and f.pixelSize() > 7:
                f.setPixelSize(f.pixelSize() - 1)
                p.setFont(f)
            p.setPen(text)
            box = path.boundingRect() if not key.iso_enter else QRectF(ox + key.x * s, oy + key.y * s, 1.5 * s, s)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, legend)
            zone = self.zone(key)
            if zone and zone in self.lights:   # the level on each key of a zone (off: none)
                f.setPixelSize(max(7, int(s * 0.22)))
                f.setItalic(False)
                p.setFont(f)
                p.drawText(box.adjusted(0, 0.1 * s, -0.16 * s, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                           MARKS[self.lights[zone]])


class BindingView(KeyboardView):
    """The drawn keyboard of a profile: each key coloured by what it does (bindings: key id -> MACRO,
    ANOTHER, LAUNCH, DISABLED), standard keys with a function outlined in the Game red (Game mode only);
    a click on a key that can be programmed selects it."""

    selected_key = Signal(object)     # geometry.Key

    def __init__(self):
        super().__init__()
        self.bindings, self.selected = {}, None

    def set_bindings(self, bindings):
        self.bindings = dict(bindings)
        self.update()

    def select(self, key_id):
        self.selected = key_id
        self.update()
        self.selected_key.emit(geo.BY_ID[key_id])

    def mousePressEvent(self, event):
        key = self.key_at(event.position())
        if key is not None and key.programmable:
            self.select(key.id)

    def wheelEvent(self, event):
        event.ignore()

    def _style(self, key, pal):
        button, text, mid = pal.color(R.Button), pal.color(R.ButtonText), pal.color(R.Mid)
        dimmed = pal.color(R.PlaceholderText)
        if key.kind == geo.LOGO:
            return QColor(0, 0, 0, 0), dimmed, QPen(Qt.PenStyle.NoPen), None
        if not key.programmable:
            return blend(button, pal.color(R.Window), 0.7), dimmed, QPen(mid, 1), None
        category = self.bindings.get(key.id)
        fill, pen = button, QPen(mid, 1)
        if category == DISABLED:
            fill, text = pal.color(R.Window), dimmed
        elif category:
            fill = blend(button, COLORS[category], 0.55)
        if category and key.kind == geo.STD:
            pen = QPen(QColor(GAME_RED), 2.0)
        if key.id == self.selected:
            pen = QPen(pal.color(R.Highlight), 2.6)
        return fill, text, pen, mid if category == DISABLED else None
