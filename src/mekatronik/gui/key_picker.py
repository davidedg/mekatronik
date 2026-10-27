"""Choosing a key code: a popup with the MEKA's standard keys drawn small (click one, or press it on the
keyboard) and F13-F20, keys the MEKA lacks, free for the user's own desktop shortcuts. Shared by "Another
key" of the Binding tab and the macro editor; for a remap, the codes that type nothing in Game mode are
greyed out."""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QToolButton, QVBoxLayout, QWidget

from mekatronik.gui import geometry as geo
from mekatronik.gui.widgets import R, KeyboardView, dim, font
from mekatronik.model.keys import parse_target, usage_name
from mekatronik.model.keytable import USAGE_TO_CODE
from mekatronik.model.validate import GAME_MODE_LAST_USAGE, MODIFIERS, TYPES_NOTHING

EVDEV_OFFSET = 8      # an X11/xkb key code is the Linux one + 8 (QKeyEvent.nativeScanCode on Linux)
PICK_KEYS = tuple(k for k in geo.KEYS if k.kind == geo.STD)
USAGE = {k.id: parse_target(k.id) for k in PICK_KEYS}
EXTRA = tuple((f"F{n}", parse_target(f"f{n}")) for n in range(13, 21))   # 68-6f: inside Game mode's range
NAMES = {"leftctrl": "Left Ctrl", "rightctrl": "Right Ctrl", "leftshift": "Left Shift", "rightshift": "Right Shift",
         "leftalt": "Left Alt", "rightalt": "AltGr", "leftmeta": "Left Win", "compose": "Menu", "space": "Space",
         "capslock": "Caps Lock", "kpenter": "Keypad Enter", "numlock": "Num Lock", "sysrq": "Print Screen",
         "scrolllock": "Scroll Lock", "insert": "Insert", "delete": "Delete", "pageup": "Page Up",
         "pagedown": "Page Down", "up": "Up", "down": "Down", "left": "Left", "right": "Right"}
_CODES = {}
for _usage, _code in sorted(USAGE_TO_CODE.items()):
    _CODES.setdefault(_code, _usage)
CODE_USAGE = {code: usage for code, usage in _CODES.items()
              if usage in USAGE.values() or usage in dict(EXTRA).values()}


def remap_ok(usage):
    """A code a remapped key can type: Game mode's report ends at 6f (modifiers apart), 66 and 85 type nothing."""
    return (usage <= GAME_MODE_LAST_USAGE or usage in MODIFIERS) and usage not in TYPES_NOTHING


def key_label(usage, legends=None):
    """The name shown for a key code: its legend in the layout, a name for the special keys."""
    for key in PICK_KEYS:
        if USAGE[key.id] == usage:
            if key.id in NAMES:
                return NAMES[key.id]
            legend = key.legend or (legends or {}).get(key.id) or geo.US.get(key.id, key.id)
            return f"Keypad {legend}" if key.id.startswith("kp") else legend
    return next((name for name, u in EXTRA if u == usage), usage_name(usage))


def usage_of_code(code):
    """The key code of a Linux key code (a key pressed), when it is one the picker offers."""
    return CODE_USAGE.get(code)


class PickerView(QWidget):
    """The standard keys drawn small; the chosen one highlighted, the ones not allowed greyed out."""

    picked = Signal(int)

    def __init__(self, legends, allowed, current=None):
        super().__init__()
        self.legends, self.allowed, self.current = legends, allowed, current
        self.left = min(k.x for k in PICK_KEYS)
        self.top = min(k.y for k in PICK_KEYS)
        self.w = max(k.x + k.w for k in PICK_KEYS) - self.left
        self.h = max(k.y + k.h for k in PICK_KEYS) - self.top
        self.setFixedSize(int(self.w * 30) + 8, int(self.h * 30) + 8)

    def _frame(self):
        s = min((self.width() - 8) / self.w, (self.height() - 8) / self.h)
        return s, 4 - self.left * s, 4 - self.top * s

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        s, ox, oy = self._frame()
        for key in PICK_KEYS:
            usage = USAGE[key.id]
            path = KeyboardView.path(key, s, ox, oy, gap=0.05)
            chosen, allowed = usage == self.current, self.allowed(usage)
            p.setPen(QPen(pal.color(R.Mid), 1))
            p.setBrush(pal.color(R.Highlight) if chosen else pal.color(R.Button) if allowed else pal.color(R.Window))
            p.drawPath(path)
            legend = "" if key.id == "space" else key.legend or self.legends.get(key.id, "")
            f = QFont(self.font())
            f.setPixelSize(max(7, int(s * 0.3)))
            p.setFont(f)
            while p.fontMetrics().horizontalAdvance(legend) > key.w * s * 0.9 and f.pixelSize() > 7:
                f.setPixelSize(f.pixelSize() - 1)
                p.setFont(f)
            p.setPen(pal.color(R.HighlightedText) if chosen else pal.color(R.ButtonText) if allowed
                     else pal.color(R.PlaceholderText))
            box = path.boundingRect() if not key.iso_enter else QRectF(ox + key.x * s, oy + key.y * s, 1.5 * s, s)
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, legend)

    def key_at(self, position):
        s, ox, oy = self._frame()
        return next((k for k in PICK_KEYS if KeyboardView.path(k, s, ox, oy).contains(position)), None)

    def mousePressEvent(self, event):
        key = self.key_at(event.position())
        if key is not None and self.allowed(USAGE[key.id]):
            self.picked.emit(USAGE[key.id])


class KeyPicker(QFrame):
    """The popup: picked(usage) when a key is chosen, then it closes."""

    picked = Signal(int)

    def __init__(self, parent, legends, current=None, remap=False):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("picker")
        self.setStyleSheet("#picker { background: palette(window); border: 1px solid palette(mid); "
                           "border-radius: 6px; }")
        self.allowed = remap_ok if remap else (lambda usage: True)
        layout = QVBoxLayout(self)
        layout.addWidget(dim("Click a key, or press it on the keyboard", False))
        self.view = PickerView(legends, self.allowed, current)
        self.view.picked.connect(self.pick)
        layout.addWidget(self.view)
        row = QHBoxLayout()
        row.setSpacing(2)
        extra = dim("Extra keys:", False)
        extra.setToolTip("Keys the MEKA lacks: free for your own desktop shortcuts")
        row.addWidget(extra)
        for name, usage in EXTRA:
            button = font(QToolButton(), 0.85)
            button.setText(name)
            button.setCheckable(True)
            button.setChecked(usage == current)
            button.setFixedWidth(46)
            button.setToolTip("Not on the MEKA: for your own desktop shortcuts")
            button.clicked.connect(lambda _=False, usage=usage: self.pick(usage))
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

    def pick(self, usage):
        if self.allowed(usage):
            self.picked.emit(usage)
            self.close()

    def pick_code(self, code):
        """A key pressed on the keyboard (its Linux code): taken when the picker offers it."""
        usage = usage_of_code(code)
        if usage is not None:
            self.pick(usage)
            return True
        return False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and not event.nativeScanCode():
            self.close()
        elif not event.isAutoRepeat() and not self.pick_code(event.nativeScanCode() - EVDEV_OFFSET):
            super().keyPressEvent(event)

    def show_under(self, widget):
        """Under the widget, or over it when the screen ends first."""
        self.adjustSize()
        corner = widget.mapToGlobal(widget.rect().bottomLeft())
        screen = widget.screen().availableGeometry()
        y = corner.y() + 4
        if y + self.height() > screen.bottom():
            y = widget.mapToGlobal(widget.rect().topLeft()).y() - self.height() - 4
        self.move(max(screen.left(), min(corner.x(), screen.right() - self.width())), y)
        self.show()


class KeyButton(QPushButton):
    """Shows a chosen key; a click opens the picker. picked(usage) when another key is chosen."""

    picked = Signal(int)

    def __init__(self, legends=lambda: {}, remap=False):
        super().__init__()
        self.legends, self.remap, self.usage = legends, remap, None
        self.setMinimumWidth(160)
        self.clicked.connect(self.open)

    def set_usage(self, usage):
        self.usage = usage
        self.setText(key_label(usage, self.legends()) if usage is not None else "Choose…")

    def open(self):
        picker = KeyPicker(self, self.legends(), self.usage, self.remap)
        picker.picked.connect(lambda usage: (self.set_usage(usage), self.picked.emit(usage)))
        picker.show_under(self)
        return picker
