"""The Sets tab: the set files (New, New from the keyboard, Duplicate, Rename, Delete) and the set chosen: the
profile of each slot, the Instant Shift the set changes (modifier by modifier, over the profile's), and its
lights on the drawn keyboard, where a zone can also be left as it is. Every change is saved at once; a set is
written to the keyboard only from the Keyboard tab (Apply set)."""
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QListWidgetItem, QMessageBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from mekatronik.control import write as control_write
from mekatronik.gui.keyboard_page import files, setting
from mekatronik.gui.widgets import (UNCHANGED, InfoPopup, KeyboardView, dim, font, icon_label, info_button,
                                    name_list, tool)
from mekatronik.model import lights as lt
from mekatronik.model.keys import parse_target
from mekatronik.model.profile import ISS_NEXT, ISS_NONE, ISS_PREV
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import edit, paths, state
from mekatronik.storage.profiles import FileError, load_profile

EMPTY = "Empty profile"
ISS_COLUMNS = (("Left Shift", "leftshift"), ("Left Ctrl", "leftctrl"), ("Left Alt", "leftalt"))


def absolute(target, slot):
    """An Instant Shift target of a profile as a slot number, for the slot it is written to."""
    if target in (ISS_NEXT, ISS_PREV):
        return (slot - 1 + (1 if target == ISS_NEXT else 2)) % 3 + 1
    return target


class SetsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.devices = window, window.devices
        self.path = self.doc = None
        self.updating = False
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
        self.refresh_list()
        if self.files.count():
            self.files.setCurrentRow(0)

    # parts

    def _list(self):
        widget = QWidget()
        box = QVBoxLayout(widget)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(font(QLabel("Sets"), 1.0, True))
        self.files = name_list()
        self.files.currentItemChanged.connect(lambda item, _: self.open_path(self.item_path(item)))
        self.files.itemChanged.connect(self.item_renamed)
        box.addWidget(self.files, 1)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(tool("document-new", "New (every slot with the empty profile)", self.new))
        self.from_keyboard = tool("input-keyboard", "New from the keyboard: the profiles now in the slots, and the "
                                  "lights", self.new_from_keyboard)
        row.addWidget(self.from_keyboard)
        self.duplicate_button = tool("edit-copy", "Duplicate", self.duplicate)
        row.addWidget(self.duplicate_button)
        self.rename_button = tool("edit-rename", "Rename (also F2, or a click on the selected name)",
                                  lambda: self.files.editItem(self.files.currentItem()))
        row.addWidget(self.rename_button)
        self.delete_button = tool("edit-delete", "Delete (asks first)", self.delete)
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(tool("folder-open", "Open the folder", self.open_folder))
        box.addLayout(row)
        return widget

    def _editor(self):
        self.stack = QStackedWidget()
        self.empty = dim("No sets yet: a set gives the three slots their profiles (and the lights) in one go. "
                         "Make one with New, or from what the keyboard holds now.", True)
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
        top = QHBoxLayout()
        slots = QFrame()
        slots.setObjectName("slots")
        slots.setStyleSheet("#slots { border: 1px solid palette(mid); border-radius: 6px; }")
        grid = QGridLayout(slots)
        for c, text in enumerate(("", "Profile", *(f"{label}  Instant Shift" for label, _ in ISS_COLUMNS))):
            grid.addWidget(dim(text, False), 0, c)
        self.profile_combos, self.iss_combos = {}, {}
        for n in PROFILES:
            grid.addWidget(font(QLabel(f"Slot {n}"), 1.0, True), n, 0)
            combo = QComboBox()
            combo.activated.connect(lambda _=False, n=n: self.profile_chosen(n))
            grid.addWidget(combo, n, 1)
            self.profile_combos[n] = combo
            for c, (_, name) in enumerate(ISS_COLUMNS):
                target = QComboBox()
                target.activated.connect(lambda _=False, n=n, name=name: self.iss_chosen(n, name))
                grid.addWidget(target, n, 2 + c)
                self.iss_combos[n, name] = target
        grid.setColumnStretch(1, 3)
        for c in (2, 3, 4):
            grid.setColumnStretch(c, 2)
        top.addWidget(slots, 1)
        self.info = InfoPopup(self, "Set", self.info_rows)
        top.addWidget(info_button(self.info), 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(top)
        self.view = KeyboardView(unchanged=True)
        self.view.changed.connect(self.lights_changed)
        box.addWidget(self.view, 1)
        box.addWidget(dim("Lights of the set: click a lit zone (left raises, right lowers, or the wheel). Hatched: "
                          "left as it is.", False), 0, Qt.AlignmentFlag.AlignHCenter)
        check = QHBoxLayout()
        self.check_icon = icon_label("dialog-warning")
        check.addWidget(self.check_icon)
        self.check_line = QLabel()
        check.addWidget(self.check_line, 1)
        self.saved = dim("", False)
        check.addWidget(self.saved)
        box.addLayout(check)
        self.stack.addWidget(widget)
        self.editor = widget
        return self.stack

    # the list

    def item_path(self, item):
        return Path(item.data(Qt.ItemDataRole.UserRole + 1)) if item else None

    def problems(self, path):
        """The set's problems (errors only), "" when it can be applied."""
        try:
            _, jobs, problems = control_write.set_jobs(path)
        except FileError as e:
            return str(e)
        if problems:
            return "\n".join(problems)
        share = setting("share")
        return "\n".join(f"slot {job.slot}: {e.message}" for job in jobs
                         for e in control_write.check_job(job, share).report.errors)

    def refresh_soon(self, reopen=False):
        if self.files.state() == QAbstractItemView.State.EditingState:
            self.watch_timer.start()
            return
        self.refresh_list(reopen)

    def refresh_list(self, reopen=False):
        """The list again; the set shown again when its file changed elsewhere (or reopen: the profiles may
        have changed)."""
        directory = paths.sets_dir()
        if directory.is_dir() and str(directory) not in self.watcher.directories():
            self.watcher.addPath(str(directory))
        current = self.path
        self.files.blockSignals(True)
        self.files.clear()
        for path in files(directory):
            item = QListWidgetItem(path.stem)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            item.setData(Qt.ItemDataRole.UserRole + 1, str(path))
            warning = self.problems(path)
            item.setData(Qt.ItemDataRole.UserRole, (None, warning))
            item.setToolTip(warning)
            self.files.addItem(item)
            if current is not None and path.resolve() == current.resolve():
                self.files.setCurrentItem(item)
        self.files.blockSignals(False)
        for button in (self.duplicate_button, self.rename_button, self.delete_button):
            button.setEnabled(self.files.currentItem() is not None)
        if current is not None and not current.exists():
            self.path = None
            if self.files.count():
                self.files.setCurrentRow(0)
            else:
                self.open_path(None)
        elif current is not None and (reopen or self.doc is None or self.disk_text(current) != self.doc.text()):
            self.open_path(current)

    @staticmethod
    def disk_text(path):
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def select_path(self, path):
        for i in range(self.files.count()):
            item = self.files.item(i)
            if self.item_path(item).resolve() == Path(path).resolve():
                self.files.setCurrentItem(item)
                return item
        return None

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_soon(reopen=True)        # the profiles may have changed meanwhile

    # the set shown

    def open_path(self, path):
        self.path = Path(path) if path is not None else None
        if path is None:
            self.doc = None
            self.stack.setCurrentWidget(self.empty)
            return
        try:
            self.doc = edit.SetDocument(path)
        except FileError as e:
            self.doc = None
            self.unreadable.setText(f"{e}\n\nFix it in a text editor (Open the folder), or delete it.")
            self.stack.setCurrentWidget(self.unreadable)
            return
        self.stack.setCurrentWidget(self.editor)
        self.show_set()

    def member(self, slot):
        """(the profile file of a slot or None, its reference or None)."""
        ref = self.doc.doc.get("slots", {}).get(str(slot))
        if ref is None:
            return None, None
        return paths.set_member(self.path, str(ref)), str(ref)

    def show_set(self):
        pset, report = self.doc.check()
        self.updating = True
        profiles = files(paths.profiles_dir())
        for n in PROFILES:
            combo = self.profile_combos[n]
            combo.clear()
            for path in profiles:
                combo.addItem(path.stem, str(path))
            combo.addItem(EMPTY, None)
            member, ref = self.member(n)
            if ref is None:
                combo.setCurrentIndex(combo.count() - 1)
            elif member is None:
                combo.insertItem(0, f"{ref} (not found)", "missing")
                combo.setCurrentIndex(0)
            else:
                i = next((i for i, p in enumerate(profiles) if p.resolve() == member.resolve()), None)
                if i is None:
                    combo.insertItem(0, ref, str(member))
                    i = 0
                combo.setCurrentIndex(i)
            own = {}
            if member is not None:
                try:
                    own = load_profile(member)[0].iss
                except FileError:
                    pass
            changes = (pset.iss or {}).get(n, {})
            for _, name in ISS_COLUMNS:
                usage = parse_target(name)
                target = self.iss_combos[n, name]
                target.clear()
                mine = absolute(own.get(usage), n)
                target.addItem(f"As in the profile ({'slot ' + str(mine) if mine else 'nothing'})", None)
                target.addItem("Nothing", ISS_NONE)
                for t in PROFILES:
                    if t != n:
                        target.addItem(f"Slot {t}", t)
                target.setCurrentIndex(max(0, target.findData(changes.get(usage))) if usage in changes else 0)
        lights = {zone: UNCHANGED for zone in lt.ZONES}
        for zone, value in (pset.lights or {}).items():
            lights[lt.ZONES[zone]] = value
        self.view.set_lights(lights)
        self.updating = False
        self.show_check(report)

    def show_check(self, report=None):
        problems = []
        if report is not None and report.errors:
            problems = [e.message for e in report.errors]
        warnings = []
        try:
            _, jobs, found = control_write.set_jobs(self.path)
        except FileError as e:
            found, jobs = [str(e)], []
        problems += [line.replace(f"{self.path}: ", "") for line in found]
        share = setting("share")
        for job in jobs:
            checked = control_write.check_job(job, share).report
            problems += [f"slot {job.slot}: {e.message}" for e in checked.errors]
            warnings += [f"slot {job.slot}: {line}" for line in checked.warning_lines()]
        if problems:
            text = f"{len(problems)} error{'s' * (len(problems) > 1)}, it cannot be applied: {problems[0]}"
        elif warnings:
            text = f"No errors · {len(warnings)} warning{'s' * (len(warnings) > 1)}: {warnings[0]}"
        else:
            text = "No errors: it can be applied (Keyboard › Apply set)"
        icon = "dialog-error" if problems else "dialog-warning" if warnings else "dialog-ok"
        self.check_icon.setPixmap(QIcon.fromTheme(icon).pixmap(16, 16))
        self.check_line.setText(text)
        self.check_line.setToolTip("\n".join(problems + warnings))

    def save(self):
        try:
            self.doc.save()
        except (OSError, FileError) as e:
            QMessageBox.warning(self, "Save", str(e))
            return
        self.saved.setText(f"Saved {time.strftime('%H:%M:%S')}")
        self.show_set()
        item = self.files.currentItem()
        if item is not None:
            warning = self.problems(self.path)
            item.setData(Qt.ItemDataRole.UserRole, (None, warning))
            item.setToolTip(warning)

    # changes, saved at once

    def profile_chosen(self, slot):
        if self.updating:
            return
        data = self.profile_combos[slot].currentData()
        if data == "missing":
            return
        if data is None:
            self.doc.set_slot(slot, None)
        else:
            path = Path(data)
            inside = path.parent.resolve() == paths.profiles_dir().resolve()
            self.doc.set_slot(slot, path.stem if inside else str(path))
        self.save()

    def iss_chosen(self, slot, name):
        if not self.updating:
            self.doc.set_iss(slot, parse_target(name), self.iss_combos[slot, name].currentData())
            self.save()

    def lights_changed(self):
        if self.updating:
            return
        for zone in lt.ZONES:
            value = self.view.lights[zone]
            self.doc.set_light(zone, None if value == UNCHANGED else value)
        self.save()

    # files

    def made(self, path, rename=False):
        self.refresh_list()
        item = self.select_path(path)
        if rename and item is not None:
            self.files.editItem(item)

    def new(self):
        self.made(edit.new_set("set", {}), rename=True)

    def new_from_keyboard(self):
        keyboard = self.window.keyboard_page.keyboard
        if keyboard is None:
            QMessageBox.information(self, "New from the keyboard", "No keyboard connected.")
            return
        slots, unknown = {}, []
        for slot in keyboard.slots:
            if slot.file is not None and slot.known and not slot.stale:
                path = Path(slot.file)
                inside = path.parent.resolve() == paths.profiles_dir().resolve()
                slots[slot.number] = path.stem if inside else str(path)
            elif slot.name != "empty":
                unknown.append(f"slot {slot.number} ({slot.name})")
        set_lights = dict(enumerate(keyboard.lights)) if keyboard.lights else None
        path = edit.new_set("keyboard", slots, set_lights=set_lights)
        self.made(path, rename=True)
        if unknown:
            QMessageBox.information(self, "New from the keyboard",
                                    f"Not one of your profiles: {', '.join(unknown)}. The set gives "
                                    f"{'it' if len(unknown) == 1 else 'them'} the empty profile: choose one, or "
                                    "import the slot in Profiles first.")

    def duplicate(self):
        if self.path is not None:
            self.made(edit.duplicate(self.path))

    def item_renamed(self, item):
        path, name = self.item_path(item), item.text().strip()
        if path is not None and name != path.stem:
            QTimer.singleShot(0, lambda: self.rename(path, name))

    def rename(self, path, name):
        try:
            new = edit.rename(path, name, profile=False)
        except (FileError, OSError) as e:
            QMessageBox.warning(self, "Rename", str(e))
            self.refresh_list()
            return
        self.path = new
        self.refresh_list()

    def delete(self):
        path = self.path
        if path is None or QMessageBox.question(self, "Delete a set", f"Delete the set {path.stem}? The file is "
                                                "removed; its profiles stay.") != QMessageBox.StandardButton.Yes:
            return
        try:
            edit.delete(path)
        except OSError as e:
            QMessageBox.warning(self, "Delete", str(e))
            return
        self.path = None
        self.refresh_list()
        if self.files.count():
            self.files.setCurrentRow(0)
        else:
            self.open_path(None)

    def open_folder(self):
        directory = paths.sets_dir()
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    # "i"

    def info_rows(self):
        if self.path is None:
            return [(None, "No set chosen.")]
        rows = [("File:", str(self.path).replace(str(Path.home()), "~", 1))]
        try:
            rows.append(("Saved:", time.strftime("%d %b %H:%M", time.localtime(self.path.stat().st_mtime))))
        except OSError:
            pass
        keyboard = self.window.keyboard_page.keyboard
        if keyboard is None:
            rows.append(("Applied:", "no keyboard connected"))
            return rows
        name = self.doc.name if self.doc is not None else self.path.stem
        applied = [(n, state.slot(keyboard.port, n)) for n in PROFILES]
        applied = [(n, e) for n, e in applied if e and e.get("set") == name]
        if not applied:
            rows.append(("Applied:", "not to this keyboard (or other slots were written since)"))
            return rows
        when = applied[-1][1]["time"]
        when = when.strftime("%d %b %H:%M") if hasattr(when, "strftime") else str(when)
        rows.append(("Applied:", f"{when}, slots {', '.join(str(n) for n, _ in applied)}"))
        changed = [str(n) for n, _ in applied if keyboard.slots[n - 1].stale or keyboard.slots[n - 1].warning]
        others = [str(n) for n in PROFILES if n not in dict(applied)]
        if others:
            rows.append(("", f"slot{'s' * (len(others) > 1)} {', '.join(others)} written alone since"))
        if changed:
            rows.append(("", f"⚠ slot{'s' * (len(changed) > 1)} {', '.join(changed)}: the slot or the profile "
                             "changed since"))
        return rows
