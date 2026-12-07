"""The Macros tab of a profile: its macros by name (renamed in place; New, Duplicate and Copy from another
profile append, a taken name gets -2, -3, ...), and the macro chosen, as Keys (the events, added with the
picker, as a text, or recorded while the window has the focus) or as Text (typed with a layout)."""
from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QCompleter, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QStyledItemDelegate,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from mekatronik import layouts
from mekatronik.gui.key_picker import EVDEV_OFFSET, KeyPicker, key_label, usage_of_code
from mekatronik.gui.widgets import R, WARNING, dim, name_list, segmented, tool, theme_icon
from mekatronik.model.events import EventSyntaxError, parse_events
from mekatronik.model.profile import Delay, MacroRef, Press, Release
from mekatronik.model.validate import DELAY_MAX_MS
from mekatronik.protocol.tables import DELAY_UNIT_MS
from mekatronik.storage import edit
from mekatronik.storage.profiles import CODE_TO_USAGE, FileError, text_events

TAP, PRESS, RELEASE, DELAY = "Tap", "Press", "Release", "Delay"
_layouts = {}


def rows_of(events):
    """Events -> rows (kind, usage or ms): a press followed by its release is one Tap."""
    rows, i = [], 0
    while i < len(events):
        ev = events[i]
        if isinstance(ev, Delay):
            rows.append((DELAY, ev.ms))
        elif isinstance(ev, Press) and i + 1 < len(events) and events[i + 1] == Release(ev.usage):
            rows.append((TAP, ev.usage))
            i += 1
        else:
            rows.append((PRESS if isinstance(ev, Press) else RELEASE, ev.usage))
        i += 1
    return rows


def events_of(rows):
    events = []
    for kind, value in rows:
        if kind == DELAY:
            events.append(Delay(value))
        if kind in (TAP, PRESS):
            events.append(Press(value))
        if kind in (TAP, RELEASE):
            events.append(Release(value))
    return events


def recorded_events(keys, release_held=True):
    """[(time ms, pressed, usage)] -> events, the pauses between them rounded to 50 ms (below 25 ms: none);
    releases of keys not pressed while recording are left out, keys still held are released at the end
    (release_held False: not yet, while recording goes on)."""
    events, held, last = [], [], None
    for time, pressed, usage in keys:
        if pressed == (usage in held):
            continue
        if last is not None:
            ms = min(DELAY_MAX_MS, round((time - last) / DELAY_UNIT_MS) * DELAY_UNIT_MS)
            if ms:
                events.append(Delay(ms))
        last = time
        if pressed:
            held.append(usage)
            events.append(Press(usage))
        else:
            held.remove(usage)
            events.append(Release(usage))
    return events + ([Release(usage) for usage in reversed(held)] if release_held else [])


def delay_value(text):
    """The milliseconds of a delay as typed: above the most the keyboard takes, that most; not a number, 0."""
    digits = text.strip().lower().removesuffix("ms").strip()
    try:
        return max(0, min(DELAY_MAX_MS, int(digits)))
    except ValueError:
        return 0


class DelayBox(QSpinBox):
    """Milliseconds, in steps of 50 with the arrows and the wheel; any text is taken (delay_value)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, DELAY_MAX_MS)
        self.setSingleStep(DELAY_UNIT_MS)
        self.setSuffix(" ms")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def valueFromText(self, text):
        return delay_value(text)

    def fixup(self, text):
        return f"{delay_value(text)} ms"


class DelayDelegate(QStyledItemDelegate):
    """The Delay column edited with a DelayBox."""

    def createEditor(self, parent, option, index):
        return DelayBox(parent)

    def setEditorData(self, editor, index):
        editor.setValue(delay_value(index.data() or "0"))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        editor.interpretText()
        model.setData(index, f"{editor.value()} ms")


def layout(name):
    """The layout of a name (kept), or the LayoutError."""
    if name not in _layouts:
        try:
            _layouts[name] = layouts.load(name, CODE_TO_USAGE)
        except layouts.LayoutError as e:
            return e
    return _layouts[name]


class TextPanel(QWidget):
    """A text, the layout it is typed with, and the keys it becomes (the characters it cannot type in red).
    changed() after an edit."""

    changed = Signal()

    def __init__(self, legends, layout_name):
        super().__init__()
        self.legends = legends
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.edit = QPlainTextEdit()
        self.edit.setMaximumHeight(120)
        box.addWidget(self.edit)
        row = QHBoxLayout()
        row.addWidget(QLabel("Typed with the layout:"))
        self.layouts = QComboBox()
        self.layouts.setEditable(True)
        self.layouts.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.layouts.setMinimumWidth(240)
        for name, description in layouts.names():
            self.layouts.addItem(f"{name} — {description}", name)
        completer = QCompleter(self.layouts.model(), self.layouts)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.layouts.setCompleter(completer)
        row.addWidget(self.layouts)
        row.addWidget(dim("the computer must use the same layout when the macro plays", False))
        row.addStretch()
        box.addLayout(row)
        box.addWidget(dim("Keys:", False))
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setTextFormat(Qt.TextFormat.RichText)
        self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.preview)
        self.set_text("", layout_name)
        self.edit.textChanged.connect(self._changed)
        self.layouts.currentIndexChanged.connect(self._changed)
        self.layouts.lineEdit().editingFinished.connect(self._changed)

    def set_text(self, text, layout_name):
        self.blockSignals(True)
        self.edit.setPlainText(text)
        i = self.layouts.findData(layout_name)
        if i >= 0:
            self.layouts.setCurrentIndex(i)
        else:
            self.layouts.setEditText(layout_name)
        self.blockSignals(False)
        self.show_keys()

    def text(self):
        return self.edit.toPlainText()

    def layout_name(self):
        text = self.layouts.currentText()
        i = self.layouts.findText(text)
        return self.layouts.itemData(i) if i >= 0 else text.split(" — ")[0].strip()

    def _changed(self):
        self.show_keys()
        self.changed.emit()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.PaletteChange:   # the key boxes take the theme's button colour
            self.show_keys()
        super().changeEvent(event)

    def show_keys(self):
        found = layout(self.layout_name())
        if isinstance(found, Exception):
            self.preview.setText(f'<span style="color:{WARNING.name()}">{found}</span>')
            return
        button = QApplication.palette().color(R.Button).name()
        parts, missing = [], ""
        for char in self.text().replace("\r\n", "\n"):
            strokes, lost = found.strokes(char)
            if lost:
                parts.append(f'<b style="color:{WARNING.name()}">{lost}</b>')
                missing += "" if lost in missing else lost
                continue
            code, shift, altgr = strokes[0]
            name = ("AltGr+" if altgr else "") + ("Shift+" if shift else "") + key_label(CODE_TO_USAGE[code],
                                                                                          self.legends())
            parts.append(f'<span style="background-color:{button}">&nbsp;{name}&nbsp;</span>')
        note = (f'<br><span style="color:{WARNING.name()}">Not typeable with this layout (left out): '
                f'{" ".join(missing)}</span>' if missing else "")
        self.preview.setText(" ".join(parts) + note)


class Recorder(QObject):
    """While on: the keys pressed and released in the application (only while it has the focus: no key
    logging of the system), taken from every widget so that Tab, Esc and Alt do not move the focus."""

    def __init__(self):
        super().__init__()
        self.keys = None

    def start(self, recorded=lambda: None):
        """recorded(): after each key taken."""
        self.keys, self.recorded = [], recorded
        QApplication.instance().installEventFilter(self)

    def stop(self):
        QApplication.instance().removeEventFilter(self)
        keys, self.keys = self.keys or [], None
        return recorded_events(keys)

    def add(self, time, pressed, code):
        usage = CODE_TO_USAGE.get(code) or usage_of_code(code)
        if usage is not None:
            self.keys.append((time, pressed, usage))
            self.recorded()

    def eventFilter(self, obj, event):
        if self.keys is not None and event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if not event.isAutoRepeat():
                self.add(event.timestamp(), event.type() == QEvent.Type.KeyPress,
                         event.nativeScanCode() - EVDEV_OFFSET)
            return True
        if self.keys is not None and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        return False


class KeysEditor(QWidget):
    """The events of a macro in a table; changed(events) after each change."""

    changed = Signal(list)

    def __init__(self, legends, default_layout):
        super().__init__()
        self.legends, self.default_layout, self.rows = legends, default_layout, []
        self.recorder = Recorder()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.buttons = {}
        for kind in (TAP, PRESS, RELEASE):
            button = QPushButton(f"+ {kind}")
            button.setToolTip(f"{kind}: choose the key")
            button.clicked.connect(lambda _=False, kind=kind, button=button: self.pick(button, kind))
            actions.addWidget(button)
            self.buttons[kind] = button
        text = QPushButton("Text…")
        text.setToolTip("Type a text: its keys are inserted here")
        text.clicked.connect(self.insert_text)
        actions.addWidget(text)
        self.buttons["text"] = text
        delay = QPushButton("+ Delay")
        delay.setToolTip("A pause of 50 ms (double-click it in the table to change it)")
        delay.clicked.connect(lambda: self.insert([(DELAY, DELAY_UNIT_MS)]))
        actions.addWidget(delay)
        self.buttons[DELAY] = delay
        self.set_delay = QPushButton("Set Delay")
        self.set_delay.setToolTip("One value for every delay selected")
        self.set_delay.clicked.connect(self.ask_delay)
        self.set_delay.setEnabled(False)
        actions.addWidget(self.set_delay)
        actions.addSpacing(24)
        self.record = QPushButton(theme_icon("media-record"), "Record")
        self.record.setCheckable(True)
        self.record.setToolTip("Record the keys pressed while this window has the focus, with their pauses")
        self.record.toggled.connect(self.recording)
        actions.addWidget(self.record)
        actions.addWidget(tool("go-up", "Up", lambda: self.move(-1)))
        actions.addWidget(tool("go-down", "Down", lambda: self.move(1)))
        actions.addWidget(tool("list-remove", "Remove (Del)", self.remove))
        actions.addStretch()
        box.addLayout(actions)
        self.recording_note = dim("Recording: press the keys of the macro, then click Stop. The pauses are kept, "
                                  "rounded to 50 ms.", False)
        self.recording_note.hide()
        box.addWidget(self.recording_note)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Event", "Key", "Delay"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.setToolTip("Double-click a key to choose another, a delay to change it (also with the wheel)")
        self.table.setItemDelegateForColumn(2, DelayDelegate(self.table))
        self.table.cellDoubleClicked.connect(self.cell_clicked)
        self.table.itemChanged.connect(self.item_changed)
        self.table.itemSelectionChanged.connect(
            lambda: self.set_delay.setEnabled(not self.record.isChecked() and bool(self.selected_delays())))
        box.addWidget(self.table, 1)

    def set_events(self, events):
        self.rows = rows_of(events)
        self.show_rows()

    def show_rows(self, select=None):
        table = self.table
        table.blockSignals(True)
        table.setRowCount(len(self.rows))
        for r, (kind, value) in enumerate(self.rows):
            cells = (kind, "" if kind == DELAY else key_label(value, self.legends()),
                     f"{value} ms" if kind == DELAY else "")
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
                if kind == DELAY and c == 2:
                    flags |= Qt.ItemFlag.ItemIsEditable
                item.setFlags(flags)
                table.setItem(r, c, item)
        table.blockSignals(False)
        if select is not None and self.rows:
            table.selectRow(max(0, min(select, len(self.rows) - 1)))

    def _changed(self, select=None):
        self.show_rows(select)
        self.changed.emit(events_of(self.rows))

    def selected(self):
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()})

    def insert(self, rows):
        selected = self.selected()
        at = selected[-1] + 1 if selected else len(self.rows)
        self.rows[at:at] = rows
        self._changed(at + len(rows) - 1)

    def pick(self, button, kind):
        picker = KeyPicker(self, self.legends())
        picker.picked.connect(lambda usage: self.insert([(kind, usage)]))
        picker.show_under(button)
        return picker

    def cell_clicked(self, row, column):
        kind, value = self.rows[row]
        if kind == DELAY or column == 2:
            return
        picker = KeyPicker(self, self.legends(), value)
        picker.picked.connect(lambda usage: self.replace(row, (kind, usage)))
        rect = self.table.visualItemRect(self.table.item(row, 1))
        anchor = self.table.viewport()
        picker.adjustSize()
        picker.move(anchor.mapToGlobal(rect.bottomLeft()))
        picker.show()

    def replace(self, row, value):
        self.rows[row] = value
        self._changed(row)

    def item_changed(self, item):
        self.replace(item.row(), (DELAY, delay_value(item.text())))

    def selected_delays(self):
        return [row for row in self.selected() if row < len(self.rows) and self.rows[row][0] == DELAY]

    def ask_delay(self):
        """One value for the delays selected, asked in a small popup."""
        rows = self.selected_delays()
        if not rows:
            return None
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Set Delay")
        form = QFormLayout(dialog)
        box = DelayBox()
        box.setValue(self.rows[rows[0]][1])
        form.addRow(f"{len(rows)} delay{'s' * (len(rows) > 1)}:", box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        dialog.accepted.connect(lambda: (box.interpretText(), self.set_delays(rows, box.value())))
        dialog.open()
        box.setFocus()
        box.selectAll()
        return dialog, box

    def set_delays(self, rows, ms):
        for row in rows:
            self.rows[row] = (DELAY, ms)
        self._changed()
        self.select_rows(rows)

    def select_rows(self, rows):
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.table.clearSelection()
        for row in rows:
            self.table.selectRow(row)
        self.table.setSelectionMode(mode)

    def remove(self):
        selected = self.selected()
        if not selected:
            return
        for row in reversed(selected):
            del self.rows[row]
        self._changed(selected[0])

    def move(self, step):
        selected = self.selected()
        if not selected:
            return
        first, last = selected[0], selected[-1]
        if first + step < 0 or last + step >= len(self.rows):
            return
        block = self.rows[first:last + 1]
        del self.rows[first:last + 1]
        self.rows[first + step:first + step] = block
        self._changed()
        self.select_rows(range(first + step, last + step + 1))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            self.remove()
        else:
            super().keyPressEvent(event)

    def insert_text(self):
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Insert a text")
        box = QVBoxLayout(dialog)
        panel = TextPanel(self.legends, self.default_layout())
        box.addWidget(panel)
        buttons = QDialogButtonBox()
        buttons.addButton("Insert the keys", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)

        def accepted():
            try:
                events, _ = text_events(panel.text(), panel.layout_name())
            except layouts.LayoutError as e:
                QMessageBox.warning(self, "Insert a text", str(e))
                return
            if events:
                self.insert(rows_of(events))
        dialog.accepted.connect(accepted)
        dialog.resize(680, 300)
        dialog.open()
        return dialog

    def stop_recording(self):
        """The keys recorded so far go to the macro shown (before another is shown, or the editor hidden)."""
        if self.record.isChecked():
            self.record.setChecked(False)

    def hideEvent(self, event):
        self.stop_recording()
        super().hideEvent(event)

    def recording(self, on):
        self.recording_note.setVisible(on)
        self.record.setText("Stop" if on else "Record")
        for button in self.buttons.values():
            button.setEnabled(not on)
        self.set_delay.setEnabled(not on and bool(self.selected_delays()))
        if on:     # the keys are shown as they come, after the selected row; kept by Stop
            selected = self.selected()
            self.record_at = selected[-1] + 1 if selected else len(self.rows)
            self.record_base = list(self.rows)
            self.recorder.start(lambda: self.show_recorded(recorded_events(self.recorder.keys, False)))
            return
        events = self.recorder.stop()
        self.show_recorded(events)
        if events:
            self.changed.emit(events_of(self.rows))

    def show_recorded(self, events):
        at, rows = self.record_at, rows_of(events)
        self.rows = self.record_base[:at] + rows + self.record_base[at:]
        self.show_rows(at + len(rows) - 1 if rows else None)
        if rows:
            self.table.scrollToItem(self.table.item(at + len(rows) - 1, 0))


class MacrosTab(QWidget):
    """The macros of the profile open in the Profiles tab (page): page.doc is changed, then page.edited()."""

    def __init__(self, page):
        super().__init__()
        self.page, self.current = page, None
        box = QHBoxLayout(self)
        left = QVBoxLayout()
        self.names = name_list()
        self.names.setMaximumWidth(240)
        self.names.currentItemChanged.connect(lambda item, _: self.show_macro(item.text() if item else None))
        self.names.itemChanged.connect(self.renamed)
        left.addWidget(self.names, 1)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(tool("list-add", "New macro", self.add))
        self.duplicate_button = tool("edit-copy", "Duplicate", self.duplicate)
        row.addWidget(self.duplicate_button)
        self.rename_button = tool("edit-rename", "Rename (also F2, or a click on the selected name)",
                                  lambda: self.names.editItem(self.names.currentItem()))
        row.addWidget(self.rename_button)
        self.delete_button = tool("edit-delete", "Delete (asks first)", self.delete)
        row.addWidget(self.delete_button)
        self.copy_menu = QMenu(self)
        self.copy_menu.aboutToShow.connect(self.fill_copy_menu)
        row.addWidget(tool("document-import", "Copy from another profile (all its macros, appended)",
                           menu=self.copy_menu))
        row.addStretch()
        left.addLayout(row)
        box.addLayout(left)
        self.right = QStackedWidget()
        self.none = dim("No macros yet: + makes one.", False)
        self.none.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.right.addWidget(self.none)
        editor = QWidget()
        right = QVBoxLayout(editor)
        right.setContentsMargins(0, 0, 0, 0)
        kinds = QHBoxLayout()
        kinds.addWidget(QLabel("The macro is:"))
        widget, self.kind_buttons = segmented(("Keys", "Text"))
        self.kind_buttons["Keys"].setToolTip("Key events: press, release, delays")
        self.kind_buttons["Text"].setToolTip("A text, typed with a keyboard layout")
        for name, button in self.kind_buttons.items():
            button.clicked.connect(lambda _=False, name=name: self.set_kind(name))
        kinds.addWidget(widget)
        kinds.addStretch()
        right.addLayout(kinds)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color: {WARNING.name()};")
        right.addWidget(self.problem)
        self.pages = QStackedWidget()
        self.keys = KeysEditor(page.legends_now, page.text_layout)
        self.keys.changed.connect(self.events_changed)
        self.pages.addWidget(self.keys)
        text_page = QWidget()
        text_box = QVBoxLayout(text_page)
        text_box.setContentsMargins(0, 0, 0, 0)
        self.text = TextPanel(page.legends_now, "us")
        self.text_timer = QTimer(self, singleShot=True, interval=400)
        self.text_timer.timeout.connect(self.text_changed)
        self.text.changed.connect(self.text_timer.start)
        text_box.addWidget(self.text)
        text_box.addStretch()
        self.pages.addWidget(text_page)
        right.addWidget(self.pages, 1)
        self.right.addWidget(editor)
        box.addWidget(self.right, 1)

    @property
    def doc(self):
        return self.page.doc

    def _table(self, name):
        return self.doc.doc["macros"][name]

    def refresh(self, select=None):
        """The list of names again (the editor of the macro shown only when another is shown); not under a
        name being typed."""
        if select is None and self.names.state() == QAbstractItemView.State.EditingState:
            return
        names = self.doc.macro_names() if self.doc else []
        keep = select or self.current
        self.names.blockSignals(True)
        self.names.clear()
        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self.names.addItem(item)
        self.names.blockSignals(False)
        for button in (self.duplicate_button, self.rename_button, self.delete_button):
            button.setEnabled(bool(names))
        if not names:
            self.current = None
            self.right.setCurrentWidget(self.none)
            return
        name = keep if keep in names else names[0]
        self.names.blockSignals(True)
        self.names.setCurrentRow(names.index(name))
        self.names.blockSignals(False)
        if name != self.current or select is not None:
            self.show_macro(name)

    def show_macro(self, name):
        self.keys.stop_recording()
        self.flush()
        self.current = name
        if name is None or self.doc is None or name not in self.doc.macro_names():
            self.right.setCurrentWidget(self.none)
            return
        self.right.setCurrentIndex(1)
        table = self._table(name)
        self.problem.setText("")
        if "text" in table:
            self.kind_buttons["Text"].setChecked(True)
            self.pages.setCurrentIndex(1)
            self.text.set_text(str(table.get("text", "")), str(table.get("layout") or self.page.text_layout()))
            return
        self.kind_buttons["Keys"].setChecked(True)
        self.pages.setCurrentIndex(0)
        try:
            events = parse_events(str(table.get("events", "")))
        except EventSyntaxError as e:
            self.problem.setText(f"The events of this macro cannot be read ({e}): a change here replaces them.")
            events = []
        self.keys.set_events(events)

    def select(self, name):
        self.refresh(select=name)

    def flush(self):
        """A text being typed is put in the profile now (before saving or showing another macro)."""
        if self.text_timer.isActive():
            self.text_timer.stop()
            self.text_changed()

    # changes

    def events_changed(self, events):
        if self.current is None:
            return
        self.doc.set_events(self.current, events)
        self.problem.setText("")
        self.page.edited()

    def text_changed(self):
        if self.current is None or self.doc is None or self.current not in self.doc.macro_names():
            return
        self.doc.set_text(self.current, self.text.text(), self.text.layout_name())
        self.page.edited()

    def set_kind(self, kind):
        self.flush()
        name = self.current
        table = self._table(name)
        if (kind == "Text") == ("text" in table):
            return
        if kind == "Text":
            if self.keys.rows and QMessageBox.question(
                    self, "Macro as text", f"The keys of {name} are replaced by a text.") != \
                    QMessageBox.StandardButton.Yes:
                self.kind_buttons["Keys"].setChecked(True)
                return
            self.doc.set_text(name, "", self.page.text_layout())
        else:
            macro = self.page.profile.macros.get(name) if self.page.profile else None
            self.doc.set_events(name, macro.events if macro else [])   # the keys of the text, as events
        self.page.edited()
        self.show_macro(name)

    def add(self):
        name = self.doc.add_macro("macro")
        self.page.edited()
        self.select(name)
        self.names.editItem(self.names.currentItem())
        return name

    def duplicate(self):
        self.flush()
        name = self.doc.duplicate_macro(self.current)
        self.page.edited()
        self.select(name)

    def renamed(self, item):
        """A name typed in the list: taken once the editor has closed (the list is rebuilt then)."""
        old, new = self.current, item.text().strip()
        if old is not None and new != old:
            QTimer.singleShot(0, lambda: self.rename(old, new))

    def rename(self, old, new):
        if self.doc is None or old not in self.doc.macro_names():
            return
        if not new:
            self.refresh(select=old)
            return
        self.flush()
        given = self.doc.rename_macro(old, new)
        self.current = given
        self.page.edited()
        self.select(given)

    def users(self, name):
        profile = self.page.profile
        return [str(key) for key, f in (profile.keys.items() if profile else ())
                if isinstance(f, MacroRef) and f.name == name]

    def delete(self):
        name = self.current
        users = self.users(name)
        text = f"Delete the macro {name}?" + (f" {', '.join(users)} run it: they go back to Default." if users else "")
        if QMessageBox.question(self, "Delete a macro", text) != QMessageBox.StandardButton.Yes:
            return
        self.text_timer.stop()
        self.doc.delete_macro(name)
        self.current = None
        self.page.edited()
        self.refresh()

    def fill_copy_menu(self):
        self.copy_menu.clear()
        found = False
        for path in self.page.profile_files():
            if self.page.path is not None and path.resolve() == self.page.path.resolve():
                continue
            try:
                names = edit.ProfileDocument(path).macro_names()
            except FileError:
                continue
            if names:
                found = True
                shown = ", ".join(names[:4]) + (", …" if len(names) > 4 else "")
                self.copy_menu.addAction(f"From {path.stem}: {shown}", lambda path=path: self.copy_from(path))
        if not found:
            self.copy_menu.addAction("No other profile has macros").setEnabled(False)

    def copy_from(self, path):
        self.flush()
        given = self.doc.copy_macros(edit.ProfileDocument(path))
        self.page.edited()
        if given:
            self.select(next(iter(given.values())))
