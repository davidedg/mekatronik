"""What the keys of a profile do, for the drawn keyboard: the drawn key <-> the model key (however the
file spells it), the colour category, and a short line for a tooltip."""
from mekatronik.gui import geometry as geo
from mekatronik.gui.key_picker import key_label
from mekatronik.gui.widgets import ANOTHER, DISABLED, LAUNCH, MACRO
from mekatronik.model.keys import TKey, parse_key, parse_target
from mekatronik.model.profile import (REPEAT_HOLD, REPEAT_ONCE, REPEAT_TOGGLE, Delay, Launch, MacroRef, Press,
                                      Release, SingleKey)

SHOWN_EVENTS = 30      # in a tooltip of a macro read back (no name to show)
MODIFIER_NAMES = {0xE0: "Ctrl", 0xE1: "Shift", 0xE2: "Alt", 0xE3: "Win", 0xE4: "Ctrl", 0xE5: "Shift", 0xE6: "AltGr",
                  0xE7: "Win"}
REPEATS = {REPEAT_HOLD: "while held", REPEAT_TOGGLE: "until pressed again"}


_MODEL_KEYS = {}


def model_key(key):
    """The model key (TKey, StdKey) of a drawn key that can be programmed."""
    if key.id not in _MODEL_KEYS:
        _MODEL_KEYS[key.id] = parse_key(key.id)
    return _MODEL_KEYS[key.id]


def same_key(a, b):
    """The same key, however the file spells it (a raw usage is one position of a shared name)."""
    if isinstance(a, TKey) or isinstance(b, TKey):
        return a == b
    return bool(set(a.positions) & set(b.positions))


def found(table, key):
    """(the key as the profile gives it, its value) of a drawn key's model key, or (None, None)."""
    return next(((k, v) for k, v in table.items() if same_key(k, key)), (None, None))


def category(profile, key):
    function = found(profile.keys, key)[1]
    remap = found(profile.remaps, key)[1]
    if isinstance(function, MacroRef):
        return MACRO
    if isinstance(function, SingleKey) or (remap is not None and remap != 0):
        return ANOTHER
    if isinstance(function, Launch):
        return LAUNCH
    if remap == 0:
        return DISABLED
    return None


def bindings(profile):
    return {key.id: c for key in geo.KEYS if key.programmable and (c := category(profile, model_key(key)))}


def events_text(events, legends, shown=SHOWN_EVENTS):
    """A macro's events in short: a tap as its key, a tap inside held modifiers as Shift+C, +key / -key,
    200ms; the first few only."""
    out, i = [], 0
    while i < len(events) and len(out) <= shown:
        held = []
        while i + len(held) < len(events) and isinstance(events[i + len(held)], Press) \
                and events[i + len(held)].usage in MODIFIER_NAMES:
            held.append(events[i + len(held)].usage)
        j = i + len(held)
        tail = [Release(u) for u in reversed(held)]
        if j + 1 < len(events) and isinstance(events[j], Press) and events[j + 1] == Release(events[j].usage) \
                and events[j + 2:j + 2 + len(held)] == tail:
            out.append("".join(MODIFIER_NAMES[u] + "+" for u in held) + key_label(events[j].usage, legends))
            i = j + 2 + len(held)
            continue
        ev = events[i]
        if isinstance(ev, Delay):
            out.append(f"{ev.ms}ms")
        elif isinstance(ev, Press) and i + 1 < len(events) and events[i + 1] == Release(ev.usage):
            out.append(key_label(ev.usage, legends))
            i += 1
        else:
            out.append(("+" if isinstance(ev, Press) else "−") + key_label(ev.usage, legends))
        i += 1
    return " ".join(out[:shown]) + (" …" if len(out) > shown else "")


def tooltip(profile, key, legends, named=True):
    """One short line: what a drawn key does in the profile ("" for a key that cannot be programmed or does
    its own function).
    named: the macro names are the user's (False: read back, the events are shown instead)."""
    if not key.programmable:
        return ""
    name = key.id if key.kind == geo.T else key_label(parse_target(key.id), legends)
    mkey = model_key(key)
    function = found(profile.keys, mkey)[1]
    remap = found(profile.remaps, mkey)[1]
    if isinstance(function, MacroRef):
        macro = profile.macros.get(function.name)
        what = f"macro {function.name}" if named or macro is None else f"macro: {events_text(macro.events, legends)}"
        repeat = function.repeat
        if isinstance(repeat, int) and repeat > 1:
            what += f" · {repeat} times"
        elif repeat != REPEAT_ONCE:
            what += f" · {REPEATS.get(repeat, repeat)}"
    elif isinstance(function, SingleKey):
        what = f"types {key_label(function.usage, legends)}"
    elif isinstance(function, Launch):
        what = f"launches {function.command}" if function.command else "launches a program"
    elif remap == 0:
        what = "types nothing"
    elif remap is not None:
        what = f"types {key_label(remap, legends)}"
    else:
        return ""
    return f"{name}: {what}" + ("" if key.kind == geo.T else " (Game mode)")
