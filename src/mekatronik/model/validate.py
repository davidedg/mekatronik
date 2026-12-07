"""Checks before writing a profile. Errors refuse the write and cannot be overridden; warnings are
shown and the write goes on only if the user accepts them. One warning per kind per profile.
"""
from dataclasses import dataclass, field

from mekatronik.model.codec import SHARE_ALWAYS, SHARE_AUTO, SHARE_NEVER, build_image, delay_units, merged_delays
from mekatronik.model.keys import StdKey, TKey, usage_name
from mekatronik.model.profile import (ISS_MODIFIERS, ISS_NEXT, ISS_PREV, REPEAT_HOLD, REPEAT_ONCE,
                                      REPEAT_TOGGLE, Delay, Launch, MacroRef, SingleKey)
from mekatronik.protocol import tables as tb

GAME_MODE_LAST_USAGE = 0x6F  # the NKRO report of Game mode covers usages 00-6f
MODIFIERS = range(0xE0, 0xE8)
TYPES_NOTHING = (0x66, 0x85)
DELAY_MAX_MS = 0xFFFF * tb.DELAY_UNIT_MS  # one `87`: the high byte works (device test 2026-10-24)

WARNINGS = {
    "game_mode_stop": "key codes above 6f end the macro in Game mode",
    "types_nothing": "key codes 66 and 85 type nothing",
    "delay_rounded": "delays rounded to a multiple of 50 ms",
    "game_mode_only": "functions and remaps on standard keys work in Game mode only",
    "not_readable": "macro data of more than 4096 bytes cannot be read back from the keyboard",
    "untypeable": "characters the layout cannot type are left out",
}


@dataclass
class Issue:
    kind: str
    message: str


@dataclass
class Report:
    errors: list = field(default_factory=list)
    warnings: dict = field(default_factory=dict)  # kind -> list of details

    def error(self, message, kind="error"):
        self.errors.append(Issue(kind, message))

    def warn(self, kind, detail):
        self.warnings.setdefault(kind, []).append(detail)

    def merge(self, other):
        self.errors += other.errors
        for kind, details in other.warnings.items():
            self.warnings.setdefault(kind, []).extend(details)

    def warning_lines(self):
        """One line per kind: the message, how many, and the first details."""
        lines = []
        for kind, details in self.warnings.items():
            shown = ", ".join(details[:5]) + (", ..." if len(details) > 5 else "")
            lines.append(f"{WARNINGS[kind]}: {len(details)} ({shown})")
        return lines


def _check_iss(profile, iss, slot, report):
    targets = {}
    for modifier, target in iss.items():
        if modifier not in ISS_MODIFIERS:
            report.error(f"Instant Shift: {usage_name(modifier)} cannot be used, only leftctrl, leftshift, leftalt")
        if target in (ISS_NEXT, ISS_PREV):
            step = 1 if target == ISS_NEXT else 2
        elif target not in (1, 2, 3):
            report.error(f"Instant Shift: {usage_name(modifier)} = {target!r}, need a slot 1-3, 'next' or 'prev'")
            continue
        elif slot is None:
            continue
        elif target == slot:
            report.error(f"Instant Shift: {usage_name(modifier)} targets slot {slot}, the slot itself")
            continue
        else:
            step = (target - slot) % 3
        if step in targets:
            report.error(f"Instant Shift: {usage_name(targets[step])} and {usage_name(modifier)} reach the same slot")
        targets[step] = modifier
    if len(iss) > 2:
        report.error("Instant Shift: at most two modifiers (one for each other slot)")


def check_profile(profile, slot=None, iss=None, share=SHARE_AUTO, launch_slot=False):
    """Validate a profile; with no errors, encode it. -> (Report, DeviceImage or None).
    slot: needed to check and encode the Instant Shift with absolute slots; iss: a set's ISS;
    share: shared macro data, launch_slot: the slot in launch keys (codec.build_image)."""
    report = Report()
    std_functions = [k for k in profile.keys if isinstance(k, StdKey)]
    if len(std_functions) > tb.SLOT_KEYS:
        report.error(f"{len(std_functions)} standard keys with a function, at most {tb.SLOT_KEYS}")
    for key in std_functions:
        report.warn("game_mode_only", str(key))
    for key, usage in profile.remaps.items():
        if isinstance(key, TKey):
            report.error(f"{key}: a T key cannot be remapped")
            continue
        report.warn("game_mode_only", str(key))
        if key in profile.keys:
            report.error(f"{key}: both a remap and a function")
        if usage > GAME_MODE_LAST_USAGE and usage not in MODIFIERS:
            report.error(f"{key} = {usage_name(usage)}: remap targets above 6f do not work in Game mode")

    for key, function in profile.keys.items():
        if isinstance(function, MacroRef):
            macro = profile.macros.get(function.name)
            if macro is None:
                report.error(f"{key}: macro {function.name!r} is not defined")
                continue
            if isinstance(function.repeat, int) and not 1 <= function.repeat <= 255:
                report.error(f"{key}: repeat {function.repeat}, need 1-255 times")
            elif not isinstance(function.repeat, int) and function.repeat not in (
                    REPEAT_ONCE, REPEAT_HOLD, REPEAT_TOGGLE):
                report.error(f"{key}: repeat {function.repeat!r}, need once, hold, toggle or a number")
        elif isinstance(function, SingleKey):
            if isinstance(key, StdKey):
                report.error(f"{key}: {{ key = ... }} only on T1-T12; for a standard key use "
                             f"[remap] {key} = \"{usage_name(function.usage)}\"")
                continue
            _check_usage(function.usage, str(key), report)
        elif isinstance(function, Launch) and not (function.command or "").strip():
            report.error(f"{key}: launch without a command")

    used = {f.name for f in profile.keys.values() if isinstance(f, MacroRef)}
    for name, macro in profile.macros.items():
        if name not in used:
            continue
        if not any(not isinstance(ev, Delay) for ev in macro.events):
            report.error(f"macro {name!r} has no key events")
        for ev in macro.events:
            if not isinstance(ev, Delay):
                _check_usage(ev.usage, f"macro {name}", report)
        for ms in merged_delays(macro.events):
            if ms > DELAY_MAX_MS:
                report.error(f"macro {name!r}: delay of {ms} ms, at most {DELAY_MAX_MS} ms")
            elif ms != delay_units(ms) * tb.DELAY_UNIT_MS:
                report.warn("delay_rounded", f"{name}: {ms} ms -> {delay_units(ms) * tb.DELAY_UNIT_MS} ms")
        if macro.untypeable:
            report.warn("untypeable", f"{name}: {macro.untypeable!r}")

    _check_iss(profile, profile.iss if iss is None else iss, slot, report)
    if report.errors:
        return report, None

    try:
        image, _ = build_image(profile, slot, iss, share, launch_slot)
    except ValueError as e:
        report.error(str(e))
        return report, None
    size = len(image.data)
    if size > tb.DATA_LIMIT:
        shared = len(build_image(profile, slot, iss, SHARE_ALWAYS)[0].data) if share == SHARE_NEVER else size
        hint = f" ({shared} with shared macros)" if shared <= tb.DATA_LIMIT else ""
        report.error(f"{size} bytes of macro data{hint}, at most {tb.DATA_LIMIT} (the largest tried on the keyboard)")
        return report, None
    if size > tb.DATA_BLOCK:
        report.warn("not_readable", f"{size} bytes")
    return report, image


def _check_usage(usage, where, report):
    if usage > GAME_MODE_LAST_USAGE and usage not in MODIFIERS:
        report.warn("game_mode_stop", f"{where}: {usage_name(usage)}")
    if usage in TYPES_NOTHING:
        report.warn("types_nothing", f"{where}: {usage_name(usage)}")
