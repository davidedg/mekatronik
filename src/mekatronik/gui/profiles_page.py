"""The Profiles tab: the profile files (where they are on the keyboard, problems; New, Duplicate, Rename,
Delete, Import from a slot or the Windows program's files) and the editor of the one chosen: Binding (the
drawn keyboard and what the chosen key does), Macros, Instant Shift, Check. Changes are made to the file's
document in memory, keeping the user's comments, and written by Save. Nothing here writes to the keyboard."""
import shlex
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QRadioButton, QSpinBox, QSplitter, QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from mekatronik.control import slots as control_slots
from mekatronik.gui import geometry as geo
from mekatronik.gui.bindings import bindings, category, found, model_key
from mekatronik.gui.native import WINDOWS, session
from mekatronik.gui.key_picker import KeyButton, key_label
from mekatronik.gui.keyboard_page import files, setting
from mekatronik.gui.macro_editor import MacrosTab
from mekatronik.gui.widgets import (ANOTHER, CATEGORIES, DISABLED, GAME_RED, LAUNCH, MACRO, BindingView,
                                    InfoPopup, chip, dim, font, icon_label, info_button, name_list, tool, theme_icon)
from mekatronik.importers import windows
from mekatronik.model.codec import SHARE_ALWAYS, SHARE_AUTO, SHARE_NEVER, build_image
from mekatronik.model.keys import StdKey, parse_target
from mekatronik.model.profile import (ISS_NEXT, ISS_PREV, REPEAT_HOLD, REPEAT_ONCE, REPEAT_TOGGLE, Launch,
                                      MacroRef, SingleKey)
from mekatronik.model.validate import Report, check_profile
from mekatronik.protocol import tables as tb
from mekatronik.storage import edit, paths
from mekatronik.storage.profiles import FileError, dump_profile, load_profile

LAUNCH_EXAMPLE = ("a command, e.g. notepad.exe C:\\notes.txt" if WINDOWS else
                  "a command, e.g. konsole --workdir ~/src")

NEW_PROFILE = '# MEKA G-Unit profile (the key names are the Linux ones: see `mekatronik keys`).\nschema = 1\nname = ""\n'
ISS_CHOICES = (("Nothing", None), ("Next slot", ISS_NEXT), ("Previous slot", ISS_PREV), ("Slot 1", 1),
               ("Slot 2", 2), ("Slot 3", 3))
ISS_LABELS = (("Left Shift", "leftshift"), ("Left Ctrl", "leftctrl"), ("Left Alt", "leftalt"))
WINDOWS_LAYOUTS = (("it", "Italian"), ("us", "English (US)"))
KINDS = (("default", "Default"), (MACRO, "Macro"), (ANOTHER, "Another key"), (LAUNCH, "Launch a program"),
         (DISABLED, "Disable"))
class BindingPanel(QGroupBox):
    """What the chosen key does: Default, a macro (and how it repeats), another key, a program, nothing."""

    def __init__(self, page):
        super().__init__()
        self.page, self.key, self.updating = page, None, False
        self.setMaximumHeight(200)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        row = QHBoxLayout(self)
        kinds = QVBoxLayout()
        self.kinds, self.details = {}, QStackedWidget()
        group = QButtonGroup(self)
        for i, (kind, label) in enumerate(KINDS):
            radio = QRadioButton(label)
            radio.clicked.connect(lambda _=False, kind=kind: self.choose(kind))
            group.addButton(radio)
            kinds.addWidget(radio)
            self.kinds[kind] = radio
            self.details.addWidget(self._detail(kind))
        kinds.addStretch()
        row.addLayout(kinds)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        row.addWidget(line)
        row.addWidget(self.details, 1)
        self.setEnabled(False)
        self.setTitle("Click a key on the drawing")

    def _detail(self, kind):
        page = QWidget()
        form = QFormLayout(page)
        if kind == "default":
            form.addRow(dim("The key does its own function: no macro, remap or launch."))
        elif kind == MACRO:
            row = QHBoxLayout()
            self.macro = QComboBox()
            self.macro.activated.connect(self.macro_chosen)
            row.addWidget(self.macro, 1)
            edit_button = QPushButton("Edit…")
            edit_button.setToolTip("Open the macro in the Macros tab")
            edit_button.clicked.connect(lambda: self.page.edit_macro(self.macro.currentText()))
            row.addWidget(edit_button)
            form.addRow("Macro:", row)
            repeat = QVBoxLayout()
            self.repeats = {}
            group = QButtonGroup(self)
            for value, label in ((REPEAT_ONCE, "Once"), ("times", "Times:"), (REPEAT_HOLD, "While held"),
                                 (REPEAT_TOGGLE, "Until pressed again")):
                radio = QRadioButton(label)
                radio.clicked.connect(self.repeat_chosen)
                group.addButton(radio)
                self.repeats[value] = radio
                if value == "times":
                    times = QHBoxLayout()
                    times.addWidget(radio)
                    self.times = QSpinBox(minimum=1, maximum=255, value=3)
                    self.times.valueChanged.connect(lambda: self.repeats["times"].isChecked() and self.repeat_chosen())
                    times.addWidget(self.times)
                    times.addStretch()
                    repeat.addLayout(times)
                else:
                    repeat.addWidget(radio)
            form.addRow("Repeat:", repeat)
        elif kind == ANOTHER:
            row = QHBoxLayout()
            self.target = KeyButton(self.page.legends_now)
            self.target.picked.connect(self.target_chosen)
            row.addWidget(self.target)
            row.addStretch()
            form.addRow("Remap to:", row)
            self.target_note = dim("", True)
            form.addRow(self.target_note)
        elif kind == LAUNCH:
            row = QHBoxLayout()
            self.command = QLineEdit()
            self.command.setPlaceholderText(LAUNCH_EXAMPLE)
            self.command.editingFinished.connect(self.command_changed)
            row.addWidget(self.command, 1)
            browse = QPushButton("Browse…")
            browse.clicked.connect(self.browse)
            row.addWidget(browse)
            form.addRow("Command:", row)
            form.addRow(dim("Run on this computer by Mekatronik Agent, never while the screen is locked."))
        else:
            form.addRow(dim("The key types nothing (Game mode only)."))
        return page

    # shown

    def show_key(self, key):
        """key: a geometry.Key that can be programmed, or None."""
        self.key = key
        self.setEnabled(key is not None and self.page.profile is not None)
        if key is None:
            self.setTitle("Click a key on the drawing")
            return
        t = key.kind == geo.T
        name = key.id if t else key_label(parse_target(key.id), self.page.legends_now())
        self.setTitle(f"Key {name}" + ("" if t else " · Game mode only"))
        profile = self.page.profile
        if profile is None:
            return
        mkey = model_key(key)
        function = found(profile.keys, mkey)[1]
        remap = found(profile.remaps, mkey)[1]
        kind = category(profile, mkey) or "default"
        self.updating = True
        self.kinds[DISABLED].setEnabled(not t)
        self.kinds[kind].setChecked(True)
        self.details.setCurrentIndex([k for k, _ in KINDS].index(kind))
        self.macro.clear()
        self.macro.addItems(list(profile.macros) or [])
        self.macro.addItem("New macro…")
        if isinstance(function, MacroRef):
            if function.name not in profile.macros:
                self.macro.insertItem(0, function.name)
            self.macro.setCurrentText(function.name)
            repeat = function.repeat
            self.repeats["times" if isinstance(repeat, int) else repeat if repeat in self.repeats else REPEAT_ONCE
                         ].setChecked(True)
            if isinstance(repeat, int):
                self.times.setValue(repeat)
        else:
            self.macro.setCurrentIndex(0)
            self.repeats[REPEAT_ONCE].setChecked(True)
        self.target.remap = not t
        self.target.set_usage(function.usage if isinstance(function, SingleKey) else
                              remap if remap else None)
        self.target_note.setText("In Normal and Game mode." if t else
                                 "Game mode only. The keys that type nothing in Game mode cannot be chosen.")
        self.command.setText((function.command or "") if isinstance(function, Launch) else "")
        self.updating = False

    # changed

    def apply(self, function=None, remap=None):
        """The key's new function or remap (none of both: Default)."""
        mkey = model_key(self.key)
        profile = self.page.profile
        existing = found(profile.keys, mkey)[0] or found(profile.remaps, mkey)[0] or mkey
        doc = self.page.doc
        if remap is not None:
            doc.set_remap(existing, remap)
        elif function is not None:
            doc.set_function(existing, function)
        else:
            doc.set_function(existing, None)
            doc.set_remap(existing, None)
        self.page.edited()

    def choose(self, kind):
        if self.updating or self.key is None:
            return
        t = self.key.kind == geo.T
        if kind == "default":
            self.apply()
        elif kind == MACRO:
            names = list(self.page.profile.macros)
            name = names[0] if names else self.page.doc.add_macro("macro")
            self.apply(MacroRef(name))
            if not names:
                self.page.macros.refresh()
        elif kind == ANOTHER:
            usage = self.target.usage or parse_target("f13")
            self.apply(SingleKey(usage)) if t else self.apply(remap=usage)
            self.target.open()
        elif kind == LAUNCH:
            self.apply(Launch(self.command.text().strip()))
            self.command.setFocus()
        else:
            self.apply(remap=0)

    def repeat(self):
        for value, radio in self.repeats.items():
            if radio.isChecked():
                return self.times.value() if value == "times" else value
        return REPEAT_ONCE

    def macro_chosen(self, index):
        if self.updating:
            return
        if index == self.macro.count() - 1:      # New macro…
            name = self.page.doc.add_macro("macro")
            self.apply(MacroRef(name, self.repeat()))
            self.page.edit_macro(name, rename=True)
            return
        self.apply(MacroRef(self.macro.currentText(), self.repeat()))

    def repeat_chosen(self):
        if not self.updating:
            self.apply(MacroRef(self.macro.currentText(), self.repeat()))

    def target_chosen(self, usage):
        if self.updating:
            return
        self.apply(SingleKey(usage)) if self.key.kind == geo.T else self.apply(remap=usage)

    def command_changed(self):
        if not self.updating and self.kinds[LAUNCH].isChecked():
            self.apply(Launch(self.command.text().strip()))

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "A program to run")
        if path:
            # quoted as the agent parses it: Windows' rules there, the shell's here
            self.command.setText(subprocess.list2cmdline([str(Path(path))]) if WINDOWS else shlex.quote(path))
            self.command_changed()


class ProfilesPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.devices = window, window.devices
        self.path = self.doc = self.profile = self.image = None
        self.loaded = ""                  # the text as loaded or saved: the document differs = unsaved changes
        self.report = Report()
        self.legends = {}
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        split = QSplitter()
        box.addWidget(split)
        split.addWidget(self._list())
        split.addWidget(self._editor())
        split.setStretchFactor(1, 1)
        split.setSizes([230, 970])
        self.watcher = QFileSystemWatcher(self)
        self.watch_timer = QTimer(self, singleShot=True, interval=250)
        self.watch_timer.timeout.connect(self.refresh_soon)
        self.watcher.directoryChanged.connect(lambda _: self.watch_timer.start())
        self.devices.updated.connect(lambda _: self.refresh_soon())
        self.devices.keyboards_changed.connect(self.refresh_soon)
        self.refresh_list()
        if self.files.count():
            self.files.setCurrentRow(0)

    # parts

    def _list(self):
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(font(QLabel("Profiles"), 1.0, True))
        self.files = name_list()
        self.files.currentItemChanged.connect(self.item_chosen)
        self.files.itemChanged.connect(self.item_renamed)
        box.addWidget(self.files, 1)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(tool("document-new", "New (empty profile)", self.new))
        self.duplicate_button = tool("edit-copy", "Duplicate", self.duplicate)
        row.addWidget(self.duplicate_button)
        self.rename_button = tool("edit-rename", "Rename (also F2, or a click on the selected name)",
                                  lambda: self.files.editItem(self.files.currentItem()))
        row.addWidget(self.rename_button)
        self.delete_button = tool("edit-delete", "Delete (asks first)", self.delete)
        row.addWidget(self.delete_button)
        self.imports = QMenu(self)
        self.imports.aboutToShow.connect(self.fill_imports)
        row.addWidget(tool("document-import", "Import", menu=self.imports))
        row.addStretch()
        row.addWidget(tool("folder-open", "Open the folder", self.open_folder))
        box.addLayout(row)
        return widget

    def _editor(self):
        self.stack = QStackedWidget()
        self.empty = dim("No profiles yet: make one with New, or import one from a slot of the keyboard or from "
                         "the Windows program's files.", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.empty)
        self.unreadable = QLabel()
        self.unreadable.setWordWrap(True)
        self.unreadable.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.unreadable.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.stack.addWidget(self.unreadable)
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(6, 0, 0, 0)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        self.bar = QTabBar()
        self.bar.setDocumentMode(True)
        self.bar.setDrawBase(False)
        self.bar.setExpanding(False)
        head.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch()
        self.warning = icon_label("dialog-warning")
        head.addWidget(self.warning)
        self.info = InfoPopup(self, "Profile", self.info_rows)
        head.addWidget(info_button(self.info))
        box.addLayout(head)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        box.addWidget(line)
        self.tabs = QStackedWidget()
        self.macros = MacrosTab(self)
        for page, label in ((self._binding(), "Binding"), (self.macros, "Macros"), (self._iss(), "Instant Shift"),
                            (self._check(), "Check")):
            self.tabs.addWidget(page)
            self.bar.addTab(label)
        self.bar.currentChanged.connect(self.tabs.setCurrentIndex)
        box.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        self.save_button = QPushButton(theme_icon("document-save"), "Save")
        self.save_button.setShortcut("Ctrl+S")
        self.save_button.clicked.connect(self.save)
        bottom.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignTop)
        self.revert_button = QPushButton(theme_icon("document-revert"), "Revert")
        self.revert_button.setToolTip("Back to the file as saved")
        self.revert_button.clicked.connect(self.revert)
        bottom.addWidget(self.revert_button, 0, Qt.AlignmentFlag.AlignTop)
        bottom.addSpacing(24)
        bottom.addWidget(self.legend, 1)
        bottom.addStretch(0)
        self.bar.currentChanged.connect(lambda i: self.legend.setVisible(i == 0))
        box.addLayout(bottom)
        self.stack.addWidget(widget)
        self.editor = widget
        return self.stack

    def _binding(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 6, 0, 0)
        self.view = BindingView()
        self.view.setToolTip("")
        self.view.selected_key.connect(lambda key: self.panel.show_key(key))
        box.addWidget(self.view, 1)
        self.panel = BindingPanel(self)
        box.addWidget(self.panel)
        self.legend = QWidget()
        legend = QGridLayout(self.legend)
        legend.setContentsMargins(0, 0, 0, 0)
        entries = [(chip(color, hatch=name == DISABLED), label) for name, label, color in CATEGORIES]
        entries.append((chip(outline=QColor(GAME_RED)), "Game mode only"))
        for i, (image, label) in enumerate(entries):
            cell = QHBoxLayout()
            cell.addWidget(image)
            cell.addWidget(QLabel(label))
            cell.addStretch()
            legend.addLayout(cell, i // 3, i % 3)
        self.count = dim("", False)
        self.count.setToolTip("Standard keys with a function use the slots T13–T20 of the keyboard")
        legend.addWidget(self.count, 1, 3, Qt.AlignmentFlag.AlignRight)
        legend.setColumnStretch(3, 1)
        return page

    def _iss(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(dim("Hold a left modifier to use the T keys of another slot: at most two slots, each with its "
                          "own modifier. Next and previous are counted from the slot the profile is written to. A set "
                          "can give each slot other targets."))
        form = QFormLayout()
        self.iss = {}
        for label, name in ISS_LABELS:
            combo = QComboBox()
            for text, value in ISS_CHOICES:
                combo.addItem(text, value)
            combo.activated.connect(lambda _=False, name=name, combo=combo: self.iss_chosen(name, combo.currentData()))
            form.addRow(label + ":", combo)
            self.iss[name] = combo
        box.addLayout(form)
        box.addStretch()
        return page

    def _check(self):
        page = QWidget()
        box = QVBoxLayout(page)
        self.issues = QListWidget()
        box.addWidget(self.issues, 1)
        grid = QGridLayout()
        self.bars = []
        for row, (limit, note) in enumerate(((tb.DATA_BLOCK, f"readable back from the keyboard up to {tb.DATA_BLOCK}"),
                                             (tb.DATA_LIMIT, f"the limit: {tb.DATA_LIMIT}"))):
            bar = QProgressBar(maximum=limit)
            bar.setTextVisible(False)
            bar.setMaximumWidth(260)
            text = QLabel()
            grid.addWidget(QLabel("Macro data:" if row == 0 else ""), row, 0)
            grid.addWidget(bar, row, 1)
            grid.addWidget(text, row, 2)
            self.bars.append((bar, text, limit, note))
        self.shared = QLabel()
        grid.addWidget(QLabel("Shared macros:"), 2, 0)
        grid.addWidget(self.shared, 2, 1, 1, 2)
        grid.setColumnStretch(2, 1)
        box.addLayout(grid)
        self.bytes_button = QPushButton("Show the bytes…")
        self.bytes_button.clicked.connect(self.show_bytes)
        box.addWidget(self.bytes_button, 0, Qt.AlignmentFlag.AlignLeft)
        return page

    # helpers for the tabs

    def legends_now(self):
        return self.legends

    def set_legends(self, legends):
        self.legends = legends
        self.view.set_legends(legends)
        if self.panel.key is not None:
            self.panel.show_key(self.panel.key)

    def text_layout(self):
        return setting("layout") or session.desktop_layout()

    def profile_files(self):
        return files(paths.profiles_dir())

    def edit_macro(self, name, rename=False):
        self.bar.setCurrentIndex(1)
        self.macros.select(name)
        if rename:
            self.macros.names.editItem(self.macros.names.currentItem())

    @property
    def dirty(self):
        return self.doc is not None and self.doc.text() != self.loaded

    def unsaved(self, path):
        """The profile file has changes not saved here."""
        return self.dirty and Path(path).resolve() == self.path.resolve()

    # the list

    def keyboard_slots(self):
        """{resolved path: [(slot number, warning)]} of the keyboard shown in the Keyboard tab."""
        keyboard = self.window.keyboard_page.keyboard
        out = {}
        for slot in keyboard.slots if keyboard else ():
            if slot.file:
                out.setdefault(Path(slot.file).resolve(), []).append((slot.number, slot.warning))
        return out

    def problems(self, path):
        try:
            profile, report = load_profile(path)
        except FileError as e:
            return str(e)
        report.merge(check_profile(profile)[0])
        return "\n".join(e.message for e in report.errors[:5])

    def refresh_soon(self):
        """The list again, but not under a name being typed (a rename in place): later."""
        if self.files.state() == QAbstractItemView.State.EditingState:
            self.watch_timer.start()
            return
        self.refresh_list()

    def refresh_list(self):
        directory = paths.profiles_dir()
        if directory.is_dir() and str(directory) not in self.watcher.directories():
            self.watcher.addPath(str(directory))
        in_slots = self.keyboard_slots()
        current = self.path
        self.files.blockSignals(True)
        self.files.clear()
        for path in self.profile_files():
            item = QListWidgetItem(path.stem)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            item.setData(Qt.ItemDataRole.UserRole + 1, str(path))
            slots = in_slots.get(path.resolve(), [])
            tag = ("slot " if len(slots) == 1 else "slots ") + ", ".join(str(n) for n, _ in slots) if slots else None
            warning = "\n".join(f"In slot {n}: {w}" for n, w in slots if w) or self.problems(path)
            item.setData(Qt.ItemDataRole.UserRole, (tag, warning))
            item.setToolTip(warning)
            self.files.addItem(item)
            if current is not None and path.resolve() == current.resolve():
                self.files.setCurrentItem(item)
        self.files.blockSignals(False)
        for button in (self.duplicate_button, self.rename_button, self.delete_button):
            button.setEnabled(self.files.currentItem() is not None)
        if current is not None and not current.exists():          # deleted or renamed elsewhere
            self.close_profile()
            if self.files.count():
                self.files.setCurrentRow(0)
        elif current is not None and not self.dirty and self.doc is not None:
            try:
                if current.read_text(encoding="utf-8") != self.loaded:   # changed elsewhere: shown as it is now
                    self.open_path(current)
            except (OSError, UnicodeDecodeError):
                pass
        self.show_header()

    def item_path(self, item):
        return Path(item.data(Qt.ItemDataRole.UserRole + 1)) if item else None

    def item_chosen(self, item, previous):
        path = self.item_path(item)
        if path == self.path:
            return
        if not self.settle():
            self.files.blockSignals(True)
            self.files.setCurrentItem(previous)
            self.files.blockSignals(False)
            return
        self.open_path(path)

    def select_path(self, path):
        for i in range(self.files.count()):
            item = self.files.item(i)
            if self.item_path(item).resolve() == Path(path).resolve():
                self.files.setCurrentItem(item)
                return item
        return None

    # the profile open

    def open_path(self, path):
        """Shown in the editor (the changes not saved are dropped: settle() first)."""
        if path is None:
            self.close_profile()
            return
        path = Path(path)
        self.path = path
        try:
            self.doc = edit.ProfileDocument(path)
        except FileError as e:
            self.doc, self.profile, self.loaded = None, None, ""
            self.unreadable.setText(f"{e}\n\nFix it in a text editor (Open the folder), or delete it.")
            self.stack.setCurrentWidget(self.unreadable)
            self.show_header()
            return
        self.loaded = self.doc.text()
        self.stack.setCurrentWidget(self.editor)
        self.files.blockSignals(True)
        self.select_path(path)
        self.files.blockSignals(False)
        self.evaluate()
        self.macros.current = None
        self.macros.refresh()
        self.panel.show_key(geo.BY_ID[self.view.selected] if self.view.selected else None)
        self.show_header()

    def close_profile(self):
        self.path = self.doc = self.profile = self.image = None
        self.loaded = ""
        self.stack.setCurrentWidget(self.empty)
        self.show_header()

    def evaluate(self):
        """The document as it is now: the profile, every finding, the bytes; shown in every tab."""
        profile, report = self.doc.check()
        checked, image = check_profile(profile, share=setting("share"))
        report.merge(checked)
        self.profile, self.report = profile, report
        self.image = image if not report.errors else None
        self.view.set_bindings(bindings(profile))
        used = sum(isinstance(k, StdKey) for k in profile.keys)
        self.count.setText(f"T13–T20 in use: {used} of {tb.SLOT_KEYS}")
        self.count.setStyleSheet(f"color: {GAME_RED};" if used > tb.SLOT_KEYS else "")
        for name, combo in self.iss.items():
            value = profile.iss.get(parse_target(name))
            combo.setCurrentIndex(max(0, combo.findData(value)) if value is not None else 0)
        self.show_check()
        self.save_button.setEnabled(self.dirty)
        self.revert_button.setEnabled(self.dirty)

    def edited(self):
        """After a change of the document."""
        self.evaluate()
        self.macros.refresh()
        if self.panel.key is not None:
            self.panel.show_key(self.panel.key)

    def show_check(self):
        report = self.report
        self.issues.clear()
        for issue in report.errors:
            self.issues.addItem(QListWidgetItem(theme_icon("dialog-error"), issue.message))
        for line in report.warning_lines():
            self.issues.addItem(QListWidgetItem(theme_icon("dialog-warning"), line))
        if not report.errors and not report.warnings:
            self.issues.addItem(QListWidgetItem(theme_icon("dialog-ok"), "No problems: it can be written."))
        count = len(report.errors) + len(report.warnings)
        self.bar.setTabText(3, f"Check ({count})" if count else "Check")
        self.bar.setTabIcon(3, theme_icon("dialog-error" if report.errors else "dialog-warning") if count
                            else QIcon())
        size = len(self.image.data) if self.image else None
        for bar, text, limit, note in self.bars:
            bar.setValue(min(size or 0, limit))
            text.setText(f"{size} bytes · {note}" if size is not None else "not known: fix the errors first")
            text.setStyleSheet(f"color: {GAME_RED};" if size is not None and size > limit else "")
        self.bytes_button.setEnabled(self.image is not None)
        share = setting("share")
        if size is None:
            self.shared.setText("")
        elif share == SHARE_NEVER:
            self.shared.setText("never (Settings)")
        elif share == SHARE_ALWAYS:
            self.shared.setText("always (Settings)")
        else:
            try:
                unshared = len(build_image(self.profile, None, None, SHARE_NEVER)[0].data)
            except ValueError:
                unshared = size
            self.shared.setText(f"used: {unshared} bytes without" if unshared > tb.DATA_BLOCK and share == SHARE_AUTO
                                else f"not needed (only when the data would exceed {tb.DATA_BLOCK} bytes)")

    def show_bytes(self):
        image = self.image
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(f"The bytes of {self.path.stem}")
        box = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setFont(QFont("monospace"))
        parts = [("Key matrix", image.matrix), ("Macro index", image.index), ("Macro data", image.data),
                 ("Key map", image.keymap)]
        lines = []
        for title, data in parts:
            lines.append(f"{title} ({len(data)} bytes)")
            lines += [f"  {off:04x}  {data[off:off + 16].hex(' ')}" for off in range(0, len(data), 16)]
            lines.append("")
        iss = "depends on the slot (absolute slots)" if image.iss is None else image.iss.hex(" ")
        lines.append(f"Instant Shift: {iss}")
        text.setPlainText("\n".join(lines))
        box.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        dialog.resize(720, 520)
        dialog.open()

    def show_header(self):
        slots = self.keyboard_slots().get(self.path.resolve(), []) if self.path else []
        warnings = [f"In slot {n}: {w}" for n, w in slots if w]
        self.warning.setVisible(bool(warnings))
        self.warning.setToolTip("\n".join(warnings))

    def iss_chosen(self, name, value):
        self.doc.set_iss(parse_target(name), value)
        self.edited()

    # save, revert, unsaved changes

    def save(self):
        if self.doc is None:
            return
        self.macros.flush()
        try:
            self.doc.save()
        except (OSError, FileError) as e:
            QMessageBox.warning(self, "Save", str(e))
            return False
        self.loaded = self.doc.text()
        self.evaluate()
        self.refresh_list()
        keyboard = self.window.keyboard_page.keyboard
        if keyboard is not None:
            self.devices.read(keyboard.port)      # the slots again: which one holds this profile now
        return True

    def revert(self):
        if self.path is not None:
            self.open_path(self.path)

    def settle(self):
        """Before the open profile is left: its unsaved changes saved or dropped (False: the user cancelled)."""
        self.macros.flush()
        if not self.dirty:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "Unsaved changes",
                          f"The profile {self.path.stem} has changes that are not saved.",
                          QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                          QMessageBox.StandardButton.Cancel, self)
        answer = box.exec()
        if answer == QMessageBox.StandardButton.Save:
            return bool(self.save())
        if answer == QMessageBox.StandardButton.Discard:
            self.revert()
            return True
        return False

    # files

    def new(self):
        if not self.settle():
            return
        self.made(edit.write_profile_text("profile", NEW_PROFILE), rename=True)

    def made(self, path, rename=False):
        self.refresh_list()
        item = self.select_path(path)
        if rename and item is not None:
            self.files.editItem(item)

    def duplicate(self):
        if self.path is None or not self.settle():
            return
        try:
            self.made(edit.duplicate(self.path))
        except FileError as e:
            QMessageBox.warning(self, "Duplicate", str(e))

    def item_renamed(self, item):
        """A name typed in the list: renamed once the editor has closed (the list is rebuilt then)."""
        path, name = self.item_path(item), item.text().strip()
        if path is not None and name != path.stem:
            QTimer.singleShot(0, lambda: self.rename(path, name))

    def rename(self, path, name):
        if not self.settle():
            self.refresh_list()
            return
        try:
            new = edit.rename(path, name)
        except (FileError, OSError) as e:
            QMessageBox.warning(self, "Rename", str(e))
            self.refresh_list()
            return
        self.path = new
        self.refresh_list()
        self.open_path(new)
        keyboard = self.window.keyboard_page.keyboard
        if keyboard is not None:
            self.devices.read(keyboard.port)

    def sets_using(self, path):
        out = []
        for set_path in files(paths.sets_dir()):
            try:
                doc = edit.SetDocument(set_path)
            except FileError:
                continue
            for ref in doc.doc.get("slots", {}).values():
                member = paths.set_member(set_path, str(ref))
                if member is not None and member.resolve() == path.resolve():
                    out.append(set_path.stem)
                    break
        return out

    def delete(self):
        path = self.path
        if path is None:
            return
        sets = self.sets_using(path)
        text = f"Delete the profile {path.stem}? The file is removed."
        if sets:
            text += f"\n\nThe sets {', '.join(sets)} name it: they cannot be applied until they get another profile."
        if QMessageBox.question(self, "Delete a profile", text) != QMessageBox.StandardButton.Yes:
            return
        try:
            edit.delete(path)
        except OSError as e:
            QMessageBox.warning(self, "Delete", str(e))
            return
        self.close_profile()
        self.refresh_list()
        if self.files.count():
            self.files.setCurrentRow(0)

    def open_folder(self):
        directory = paths.profiles_dir()
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    # import

    def fill_imports(self):
        self.imports.clear()
        keyboard = self.window.keyboard_page.keyboard
        for slot in (1, 2, 3):
            action = self.imports.addAction(f"From slot {slot} of the keyboard…",
                                            lambda slot=slot: self.import_slot(slot))
            action.setEnabled(keyboard is not None and not keyboard.error)
        self.imports.addSeparator()
        self.imports.addAction("From the Windows program's files…", self.import_windows)

    def import_slot(self, slot):
        keyboard = self.window.keyboard_page.keyboard
        if keyboard is None or not self.settle():
            return
        device, port = keyboard.device, keyboard.port

        def work():
            profile = control_slots.read_profile(device, slot, f"slot-{slot}")
            return (f"# Read from slot {slot} of the keyboard on port {port} "
                    f"(firmware {keyboard.firmware or '?'}), {time.strftime('%Y-%m-%d %H:%M')}.\n"
                    + dump_profile(profile))

        def done(text, error):
            if error is not None:
                QMessageBox.warning(self, f"Import slot {slot}", str(error))
                return
            try:
                self.made(edit.write_profile_text(f"slot-{slot}", text), rename=True)
            except (FileError, OSError) as e:
                QMessageBox.warning(self, f"Import slot {slot}", str(e))
        self.devices.background(work, done)

    def import_windows(self):
        if not self.settle():
            return
        directory = QFileDialog.getExistingDirectory(self, "The Windows program's folder (%APPDATA%\\Thermaltake\\MEKA)")
        if not directory:
            return
        labels = [f"{label} ({name})" for name, label in WINDOWS_LAYOUTS]
        desktop = session.desktop_layout()
        current = next((i for i, (name, _) in enumerate(WINDOWS_LAYOUTS) if name == desktop), 0)
        label, ok = QInputDialog.getItem(self, "Import", "The keyboard layout Windows used:", labels, current, False)
        if not ok:
            return
        layout = WINDOWS_LAYOUTS[labels.index(label)][0]
        try:
            result = windows.import_dir(directory, layout, "windows")
        except windows.VendorFileError as e:
            QMessageBox.warning(self, "Import", str(e))
            return
        lines, written = [], {}
        try:
            for imported in result.profiles:
                path = edit.write_profile_text(imported.profile.name, dump_profile(imported.profile, imported.notes))
                written[imported.slot] = path
                report = check_profile(imported.profile, slot=imported.slot)[0]
                lines.append(f"Slot {imported.slot} → {path.stem}")
                lines += [f"    {note}" for note in imported.notes]
                lines += [f"    warning: {line}" for line in report.warning_lines()]
                lines += [f"    error: {e.message}" for e in report.errors]
            set_path = edit.new_set("windows", {slot: f"{p.stem}.toml" for slot, p in written.items()},
                                    set_lights=result.lights)
        except (FileError, OSError) as e:
            QMessageBox.warning(self, "Import", str(e))
            self.refresh_list()
            return
        lines.append(f"Set {set_path.stem}: the three profiles" + (" and the lights" if result.lights else ""))
        lines += result.notes
        box = QMessageBox(QMessageBox.Icon.Information, "Imported", "The Windows program's profiles were imported.",
                          QMessageBox.StandardButton.Ok, self)
        box.setDetailedText("\n".join(lines))
        box.open()
        self.made(written[1])

    # "i"

    def info_rows(self):
        if self.path is None:
            return [(None, "No profile chosen.")]
        rows = [("File:", str(self.path).replace(str(Path.home()), "~", 1))]
        try:
            saved = time.strftime("%d %b %H:%M", time.localtime(self.path.stat().st_mtime))
        except OSError:
            saved = "?"
        rows.append(("Saved:", saved + (" · changes not saved" if self.dirty else "")))
        keyboard = self.window.keyboard_page.keyboard
        slots = self.keyboard_slots().get(self.path.resolve(), [])
        if keyboard is None:
            rows.append(("On the keyboard:", "no keyboard connected"))
        elif not slots:
            rows.append(("On the keyboard:", "not in a slot"))
        for n, warning in slots:
            details = keyboard.slots[n - 1].details
            rows.append(("On the keyboard:" if n == slots[0][0] else "", f"slot {n}" + (
                f": {details[-1]}" if len(details) > 1 else "")))
            if warning:
                rows.append(("", f"⚠ {warning}"))
        rows.append(("In sets:", ", ".join(self.sets_using(self.path)) or "none"))
        return rows
