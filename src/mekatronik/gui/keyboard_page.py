"""The Keyboard tab: the keyboard worked on, its mode, its three slots (what they hold, apply a profile or
a set, reset), and its lights, changed on the drawing."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton,
                               QSizePolicy, QStackedWidget, QToolTip, QVBoxLayout, QWidget)

from mekatronik.control import lights as control_lights
from mekatronik.control import write as control_write
from mekatronik.gui import bindings as bd
from mekatronik.gui.native import WINDOWS
from mekatronik.gui.widgets import (CATEGORIES, DISABLED, GAME_RED, R, BindingView, Confirm, InfoPopup, KeyboardView,
                                    chip, dim, font, icon_label, info_button, segmented, theme_icon)
from mekatronik.model import lights as lt
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import paths, settings, state
from mekatronik.storage.profiles import FileError, load_profile

ZONES = lt.ZONES
STALE = "#d01f2b"      # the name of the profile written last, when the slot no longer holds it


class Stopped(Exception):
    """The user asked to stop after the slot being written."""


def files(directory):
    return sorted(directory.glob("*.toml"), key=lambda p: p.stem.lower()) if directory.is_dir() else []


def setting(name):
    try:
        return settings.get("keyboard", name)
    except FileError:
        return settings.DEFAULTS["keyboard"][name]


class SlotCard(QFrame):
    """One slot: the same buttons on every card (disabled when they cannot work), so the three line up."""

    def __init__(self, page, number):
        super().__init__()
        self.page, self.number = page, number
        self.setObjectName("slot")
        self.setStyleSheet("#slot { border: 1px solid palette(mid); border-radius: 6px; }")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.title = font(QLabel(f"Slot {number}"), 1.1, True)
        top.addWidget(self.title)
        top.addStretch()
        self.warning = icon_label("dialog-warning")
        top.addWidget(self.warning)
        layout.addLayout(top)
        self.name = font(QLabel("…"), 1.6, True)
        layout.addWidget(self.name)
        layout.addStretch()
        grid = QGridLayout()
        self.activate = QPushButton("Activate")
        self.activate.clicked.connect(lambda: page.activate(number))
        self.apply = QPushButton("Apply")
        self.apply.setToolTip("Write a profile to this slot")
        self.apply_menu = QMenu(self.apply)
        self.apply_menu.aboutToShow.connect(self._fill_menu)
        self.apply.setMenu(self.apply_menu)
        self.edit = QPushButton("Edit")
        self.edit.clicked.connect(lambda: page.window.edit_profile(self.file))
        self.reset = QPushButton("Reset…")
        self.reset.setToolTip("Write an empty profile: every key back to its own function")
        self.reset.clicked.connect(lambda: page.reset(number))
        for c, button in enumerate((self.activate, self.apply, self.edit)):
            grid.addWidget(button, 0, c)
        grid.addWidget(self.reset, 1, 0)
        layout.addLayout(grid)
        self.file = None

    def _fill_menu(self):
        self.apply_menu.clear()
        profiles = files(paths.profiles_dir())
        if not profiles:
            self.apply_menu.addAction("No profiles yet").setEnabled(False)
        for path in profiles:
            self.apply_menu.addAction(path.stem, lambda path=path: self.page.apply_profile(self.number, path))

    def show_slot(self, slot, active, enabled):
        self.title.setStyleSheet("background: palette(highlight); color: palette(highlighted-text); "
                                 "border-radius: 9px; padding: 1px 10px;" if active else "")
        self.name.setText(slot.name)
        self.name.setForegroundRole(R.WindowText if slot.known or slot.stale else R.PlaceholderText)
        self.name.setStyleSheet(f"color: {STALE};" if slot.stale else "")
        f = self.name.font()
        f.setItalic(slot.stale)
        self.name.setFont(f)
        self.name.setToolTip(slot.warning if slot.stale else "")
        self.warning.setVisible(bool(slot.warning))
        self.warning.setToolTip(slot.warning)
        self.file = slot.file
        self.activate.setEnabled(enabled and not active)
        for button in (self.apply, self.reset):
            button.setEnabled(enabled)
        self.edit.setEnabled(enabled and slot.file is not None)


class ActiveBindings(BindingView):
    """What the keys of the active slot do, as read from the keyboard (nothing can be changed here); the
    key under the mouse says it at once in a tooltip."""

    def __init__(self):
        super().__init__()
        self.profile, self.named = None, False
        self.setMouseTracking(True)
        self.shown = None

    def show_profile(self, profile, named):
        self.profile, self.named = profile, named
        self.set_bindings(bd.bindings(profile) if profile is not None else {})

    def mousePressEvent(self, event):
        pass

    def mouseMoveEvent(self, event):
        key = self.key_at(event.position())
        text = bd.tooltip(self.profile, key, self.legends, self.named) if key and self.profile else ""
        if text != self.shown:
            self.shown = text
            if text:
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
            else:
                QToolTip.hideText()

    def leaveEvent(self, event):
        self.shown = None
        QToolTip.hideText()


class KeyboardPage(QStackedWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.devices = window, window.devices
        self.port = None
        self.applied = None
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.apply_lights)
        self.none = dim("No MEKA G-Unit connected.", False)
        self.none.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.addWidget(self.none)
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QGridLayout()      # the view switch in the middle of the row
        left, right = QHBoxLayout(), QHBoxLayout()
        mode, self.mode_buttons = segmented(("Normal", "Game"), colors={"Game": GAME_RED})
        self.mode_buttons["Game"].setToolTip("Functions and remaps on standard keys work only in Game mode")
        for name, button in self.mode_buttons.items():
            button.clicked.connect(lambda _=False, name=name: self.set_mode(name.lower()))
        left.addWidget(mode)
        if WINDOWS:       # Windows does not show the mode key to programs (the mode may be out of date)
            warning = icon_label("dialog-warning", 16)
            warning.setToolTip("On Windows, Mekatronik is not told when the mode key on the keyboard is pressed: "
                               "these buttons show the mode last chosen here or in the tray menu, which may be out "
                               "of date after the key. Click the mode you want to be sure of it.")
            left.addSpacing(4)
            left.addWidget(warning)
        left.addStretch()
        views, self.view_buttons = segmented(("Bindings", "Lights"), "Bindings")
        self.view_buttons["Bindings"].setToolTip("What the keys of the active slot do (as read from the keyboard)")
        self.view_buttons["Lights"].setToolTip("The lights, changed on the keys")
        for name, button in self.view_buttons.items():
            button.clicked.connect(lambda _=False, name=name: self.show_view(name))
        right.addStretch()
        self.sent = dim("", False)
        right.addWidget(self.sent)
        self.apply_set = QPushButton(theme_icon("document-send"), "Apply set")
        self.sets_menu = QMenu(self.apply_set)
        self.sets_menu.aboutToShow.connect(self._fill_sets)
        self.apply_set.setMenu(self.sets_menu)
        right.addWidget(self.apply_set)
        self.apply_button = QPushButton(theme_icon("dialog-ok-apply"), "Apply lights")
        self.apply_button.setToolTip("Send the changed lights to the keyboard")
        self.apply_button.clicked.connect(self.apply_lights)
        right.addWidget(self.apply_button)
        self.info = InfoPopup(self, "Keyboard", self.info_rows, [("Read again", self.read_again),
                                                          ("Send the lights again", self.restore_lights)])
        right.addWidget(info_button(self.info))
        top.addLayout(left, 0, 0)
        top.addWidget(views, 0, 1)
        top.addLayout(right, 0, 2)
        top.setColumnStretch(0, 1)
        top.setColumnStretch(2, 1)
        layout.addLayout(top)
        cards = QHBoxLayout()
        self.cards = [SlotCard(self, n) for n in PROFILES]
        for card in self.cards:
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        self.views = QStackedWidget()
        bindings_page = QWidget()
        box = QVBoxLayout(bindings_page)
        box.setContentsMargins(0, 0, 0, 0)
        self.bindings = ActiveBindings()
        box.addWidget(self.bindings, 1)
        legend = QHBoxLayout()
        for name, label, color in CATEGORIES:
            legend.addWidget(chip(color, hatch=name == DISABLED))
            legend.addWidget(QLabel(label))
            legend.addSpacing(10)
        legend.addWidget(chip(outline=QColor(GAME_RED)))
        legend.addWidget(QLabel("Game mode only"))
        legend.addStretch()
        self.bindings_note = dim("", False)
        legend.addWidget(self.bindings_note)
        box.addLayout(legend)
        self.views.addWidget(bindings_page)
        lights_page = QWidget()
        box = QVBoxLayout(lights_page)
        box.setContentsMargins(0, 0, 0, 0)
        self.view = KeyboardView()
        self.view.changed.connect(self.lights_changed)
        box.addWidget(self.view, 1)
        hint = QHBoxLayout()
        hint.addSpacing(chip().sizeHint().width())     # the legend's height: the drawing stays in place
        hint.addStrut(chip().sizeHint().height())
        hint.addWidget(dim("Lit zones: left click or wheel up raises, right click or wheel down lowers", False))
        hint.addStretch()
        box.addLayout(hint)
        self.views.addWidget(lights_page)
        layout.addWidget(self.views, 1)
        self.addWidget(page)
        self.devices.updated.connect(lambda port: port == self.port and self.show_keyboard())
        self.stop_asked = []
        window.overlay_stop.connect(lambda: self.stop_asked.append(True))

    @property
    def keyboard(self):
        return self.devices.keyboards.get(self.port)

    def set_port(self, port):
        self.port = port
        self.applied = None
        self.show_keyboard()

    def show_keyboard(self):
        keyboard = self.keyboard
        if keyboard is None:
            self.none.setText(self.window.no_keyboard())
            self.setCurrentIndex(0)
            return
        self.setCurrentIndex(1)
        enabled = not keyboard.error and keyboard.active is not None
        for name, button in self.mode_buttons.items():
            button.setChecked(keyboard.mode == name.lower())
            button.setEnabled(enabled)
        self.apply_set.setEnabled(enabled)
        for card, slot in zip(self.cards, keyboard.slots):
            card.show_slot(slot, slot.number == keyboard.active, enabled)
        self.show_bindings()
        if keyboard.lights is not None:
            now = dict(zip(ZONES, keyboard.lights))
            if self.applied is None or self.view.lights == self.applied:   # nothing pending: follow the keyboard
                self.view.set_lights(now, now)
            self.applied = now
            self.view.applied = now
            self.view.update()
        self.lights_changed(sent=False)

    # views

    def show_view(self, name):
        self.view_buttons[name].setChecked(True)
        self.views.setCurrentIndex(name == "Lights")

    def show_bindings(self):
        keyboard = self.keyboard
        slot = keyboard.slots[keyboard.active - 1] if keyboard and keyboard.active else None
        self.bindings.show_profile(slot.profile if slot else None, slot.named if slot else False)
        if slot is None:
            note = ""
        elif slot.profile is None:
            note = f"Slot {slot.number}: {slot.name.lower()}, nothing to show"
        else:
            note = f"Slot {slot.number} as read from the keyboard · hover a key"
        self.bindings_note.setText(note)

    # mode and slots

    def set_mode(self, mode):
        self.devices.set_mode(self.port, mode)

    def activate(self, slot):
        self.devices.select(self.port, slot)

    def _fill_sets(self):
        self.sets_menu.clear()
        sets = files(paths.sets_dir())
        if not sets:
            self.sets_menu.addAction("No sets yet").setEnabled(False)
        for path in sets:
            self.sets_menu.addAction(path.stem, lambda path=path: self.apply_set_file(path))

    def apply_profile(self, slot, path):
        try:
            profile, report = load_profile(path)
        except FileError as e:
            QMessageBox.warning(self, "Apply a profile", str(e))
            return
        name = self.keyboard.slots[slot - 1].name
        notes = (["it has changes in Profiles that are not saved: the file as saved is written"]
                 if self.window.profiles_page.unsaved(path) else [])
        self.write("Apply a profile", f"Write {profile.name} to slot {slot}? It replaces {name}.", "Apply",
                   [control_write.Job(slot, profile, report, path)], after=slot, notes=notes)

    def reset(self, slot):
        name = self.keyboard.slots[slot - 1].name
        self.write("Reset the slot", f"Reset slot {slot}? {name} is replaced by an empty profile (every key does its "
                   "own function).", "Reset", [control_write.empty_job(slot)], after=slot)

    def apply_set_file(self, path):
        try:
            pset, jobs, problems = control_write.set_jobs(path)
        except FileError as e:
            QMessageBox.warning(self, "Apply a set", str(e))
            return
        if problems:
            QMessageBox.warning(self, "Apply a set", "\n".join(problems))
            return
        lights_text = " and the lights" if pset.lights else ""
        self.write("Apply a set", f"Apply the set {pset.name}? It writes the three slots{lights_text}.", "Apply",
                   jobs, light_changes=pset.lights, set_name=pset.name)

    def write(self, title, text, action, jobs, after=None, light_changes=None, set_name=None, notes=()):
        """Check every slot, ask (with the warnings), then write with the overlay over the window."""
        keyboard = self.keyboard
        share, verify = setting("share"), setting("verify")
        checked = [control_write.check_job(job, share, setting("launch_slot_in_key")) for job in jobs]
        errors = [f"slot {item.job.slot}: {e.message}" for item in checked for e in item.report.errors]
        if errors:
            QMessageBox.warning(self, title, "Nothing was written:\n\n" + "\n".join(errors))
            return
        warnings = list(notes) + [f"slot {item.job.slot}: {line}" if len(checked) > 1 else line
                                  for item in checked for line in item.report.warning_lines()]
        device = keyboard.device

        def erased_check():
            return next(control_write.erased_targets(device, checked), None)

        def checked_done(erased, error):
            if error is not None:
                QMessageBox.warning(self, title, str(error))
                return
            if erased:
                QMessageBox.warning(self, title, f"Slot {erased[0]}: Instant Shift to slot {erased[1]}, which was "
                                    "never written: it would play its erased memory. Reset that slot first.")
                return
            dialog = Confirm(self, title, text, action, warnings)
            dialog.accepted.connect(lambda: self._run_write(device, checked, after, verify, light_changes, set_name))
            dialog.open()
        self.devices.background(erased_check, checked_done)

    def _run_write(self, device, checked, after, verify, light_changes, set_name):
        overlay, port = self.window.overlay, self.port
        stop = self.stop_asked = []
        steps = len(checked) + (1 if light_changes else 0)
        overlay.start("Writing…", steps, can_stop=len(checked) > 1)
        main = self.devices._main.emit

        def work():
            active = device.active_profile()
            target = after if after is not None and setting("active_after") == "written" else active
            if light_changes:
                main(lambda: overlay.step("Lights"))
                control_write.send_set_lights(device, light_changes, set_name, verify,
                                              on_retry=lambda line: main(lambda: overlay.step(line=line)))
            items = list(checked)
            main(lambda: overlay.step(f"Writing slot {items[0].job.slot}: {items[0].job.profile.name}"))

            def written(job):
                rest = [i for i in items if i.job.slot > job.slot]
                if rest and stop:
                    raise Stopped(job.slot)
                if rest:
                    nxt = rest[0].job
                    main(lambda: overlay.step(f"Writing slot {nxt.slot}: {nxt.profile.name}"))
            control_write.write_slots(device, items, target, verify,
                                      on_retry=lambda slot, line: main(lambda: overlay.step(line=f"slot {slot}: {line}")),
                                      on_written=written)

        def done(_, error):
            overlay.hide()
            if isinstance(error, Stopped):
                QMessageBox.information(self, "Stopped", f"Stopped after slot {error.args[0]}: the other slots were "
                                        "not written.")
            elif error is not None:
                QMessageBox.warning(self, "Writing", str(error))
            self.devices.read(port)
        self.devices.background(work, done)

    # lights

    def zones(self):
        return tuple(self.view.lights[zone] for zone in ZONES)

    def lights_changed(self, sent=True):
        pending = self.applied is not None and self.view.lights != self.applied
        at_once = setting("lights_at_once")
        self.apply_button.setVisible(not at_once)
        self.apply_button.setEnabled(pending)
        if sent:
            self.sent.setText("")
        if pending and at_once and sent:   # sent once the choice stops changing
            self.timer.start(setting("lights_delay_ms"))

    def apply_lights(self):
        keyboard = self.keyboard
        if keyboard is None or self.view.lights == self.applied:
            return
        zones, device = self.zones(), keyboard.device
        self.apply_button.setEnabled(False)

        def done(_, error):
            if error is not None:
                self.sent.setText("")
                QMessageBox.warning(self, "Lights", str(error))
                self.devices.read_lights(self.port)
                return
            self.sent.setText("Lights sent")
            keyboard.kept = state.lights(keyboard.port)
            keyboard.lights = zones
            self.applied = dict(zip(ZONES, zones))
            self.view.set_lights(self.view.lights, self.applied)
            self.lights_changed(sent=False)
        self.devices.background(lambda: control_lights.send_lights(device, zones, "light", setting("verify")), done)

    def restore_lights(self):
        keyboard = self.keyboard
        if keyboard is None:
            return

        def done(_, error):
            if error is not None:
                QMessageBox.warning(self, "Lights", str(error))
            self.applied = None
            self.devices.read_lights(self.port)
        self.devices.background(lambda: control_lights.restore(keyboard.device, setting("verify")), done)

    def read_again(self):
        self.devices.read(self.port)

    def info_rows(self):
        keyboard = self.keyboard
        if keyboard is None:
            return []
        rows = []
        for slot in keyboard.slots:
            lines = slot.details or ["not read yet"]
            rows.append((f"Slot {slot.number}:", lines[0]))
            rows += [("", line) for line in lines[1:]]
        kept = keyboard.kept
        if keyboard.lights is not None:
            source = (f"set by {kept['source']}, {kept['time'].strftime('%d %b %H:%M')}" if kept and
                      hasattr(kept.get("time"), "strftime") else "not set by this program: the power-on default")
            rows.append(("Lights:", f"{lt.describe(keyboard.lights)} · {source}"))
        mode = {"unknown": "not known until the mode key is pressed or a mode is chosen here"}.get(keyboard.mode,
                                                                                                    keyboard.mode)
        rows.append(("Mode:", mode))
        rows.append(("Keyboard:", f"MEKA G-Unit · port {keyboard.port} · firmware {keyboard.firmware or '?'}"))
        if keyboard.error:
            rows.append(("Problem:", keyboard.error))
        rows.append((None, f"Slots read at {keyboard.read_at or '…'}. The keyboard forgets the lights when it loses "
                           "power: Mekatronik Agent sends them again."))
        return rows
