"""Profile <-> the tables of a slot (protocol docs: formats/).

Encoding choices: where our form was not tried on the keyboard, the bytes are the ones the
Windows software writes (`87 00 01` after the end event, single key `uu 00 00`, ids and repeat
bytes of the macro-key map). Each delay of the profile is one `87`, adjacent delays merged
into one; the tool adds no delay of its own.
Identical macros share one copy of their data (SHARE_AUTO) only when the profile would hold more
than 4096 bytes without it, the most `13` can read back; the Windows software never shares.
"""
from mekatronik.model.keys import StdKey, TKey, key_name, key_of_position
from mekatronik.model.profile import (ISS_NEXT, ISS_PREV, REPEAT_HOLD, REPEAT_ONCE, REPEAT_TOGGLE, Delay,
                                      Launch, Macro, MacroRef, Press, Profile, Release, SingleKey)
from mekatronik.protocol import tables as tb

# written by Windows after the end event: a 50 ms pause between the runs of a held or toggled
# macro, and once after the last run of "N times"
WINDOWS_TRAILER = tb.delay_event(1)
SHARE_AUTO, SHARE_ALWAYS, SHARE_NEVER = "auto", "always", "never"
REPEAT_BYTES = {REPEAT_ONCE: tb.REPEAT_ONCE, REPEAT_HOLD: tb.REPEAT_HOLD, REPEAT_TOGGLE: tb.REPEAT_TOGGLE}


def delay_units(ms):
    return round(ms / tb.DELAY_UNIT_MS)


def merged_delays(events):
    """Delays of a macro as encoded: the ms of each run of adjacent delays."""
    out, run = [], None
    for ev in events:
        if isinstance(ev, Delay):
            run = (run or 0) + ev.ms
        elif run is not None:
            out.append(run)
            run = None
    return out + ([run] if run is not None else [])


def macro_bytes(events, count=1):
    out, run = bytearray(), None
    for ev in events:
        if isinstance(ev, Delay):
            run = (run or 0) + ev.ms
            continue
        if run is not None:
            out += tb.delay_event(delay_units(run))
            run = None
        out += tb.key_event(ev.usage, isinstance(ev, Press))
    if run is not None:
        out += tb.delay_event(delay_units(run))
    return bytes(out + tb.end_event(count) + WINDOWS_TRAILER)


def allocate_slots(profile):
    """Standard keys with a function -> k (T13+k), in file order."""
    keys = [key for key in profile.keys if isinstance(key, StdKey)]
    return {key: k for k, key in enumerate(keys)}


def iss_targets(iss, slot):
    """{modifier: target} -> (modifier to p+1, modifier to p+2) for slot p."""
    to = {1: 0, 2: 0}
    for modifier, target in iss.items():
        step = 1 if target == ISS_NEXT else 2 if target == ISS_PREV else (target - slot) % 3
        to[step] = modifier
    return to[1], to[2]


def build_image(profile, slot, iss=None, share=SHARE_AUTO, launch_slot=False):
    """Profile + slot -> (DeviceImage, {launch key number: command}). The profile must be valid.
    iss: the Instant Shift of a set, replacing the profile's. Without a slot, an Instant Shift with
    absolute slots leaves DeviceImage.iss None. share: SHARE_AUTO, SHARE_ALWAYS or SHARE_NEVER.
    launch_slot: launch keys also hold the slot (protocol/tables.launch_data; settings launch_slot_in_key).
    ValueError if the macro data is too long."""
    matrix = bytearray(tb.DEFAULT_MATRIX)
    for key, usage in profile.remaps.items():
        for pos in key.positions:
            matrix[pos] = usage
    slots = allocate_slots(profile)
    entries = [(tb.FUNC_NONE, b"")] * tb.ENTRIES
    pairs = [(i, tb.REPEAT_UNSET) for i in range(tb.T_KEYS)] + [(0, tb.REPEAT_UNSET)] * tb.SLOT_KEYS
    launches = {}
    for key, function in profile.keys.items():
        if isinstance(key, TKey):
            entry = key.number - 1
        else:
            entry = tb.T_KEYS + slots[key]
            for pos in key.positions:
                matrix[pos] = tb.SLOT_CODE + slots[key]
        key_id = entry if entry < tb.T_KEYS else tb.SLOT_CODE + entry - tb.T_KEYS
        if isinstance(function, MacroRef):
            count = function.repeat if isinstance(function.repeat, int) else 1
            repeat = REPEAT_BYTES.get(function.repeat, tb.REPEAT_ONCE)
            entries[entry] = (tb.FUNC_MACRO, macro_bytes(profile.macros[function.name].events, count))
        elif isinstance(function, SingleKey):
            repeat = tb.REPEAT_UNSET
            entries[entry] = (tb.FUNC_SINGLE_KEY, tb.single_key_data(function.usage))
        else:
            repeat = tb.REPEAT_ONCE
            entries[entry] = (tb.FUNC_LAUNCH, tb.launch_data(entry, slot if launch_slot else None))
            launches[entry + 1] = function.command
        pairs[entry] = (key_id, repeat)
    unshared = sum(len(chunk) for _, chunk in entries)
    index, data = tb.encode_index(entries, share == SHARE_ALWAYS or (share == SHARE_AUTO and unshared > tb.DATA_BLOCK))
    iss = profile.iss if iss is None else iss
    if slot is None and any(target not in (ISS_NEXT, ISS_PREV) for target in iss.values()):
        value = None  # absolute slots: the value depends on the slot
    else:
        value = tb.encode_iss(*iss_targets(iss, slot))
    return tb.DeviceImage(bytes(matrix), index, data, tb.encode_keymap(pairs), value), launches


def decode_macro(data):
    """Macro data -> (events, count, complete). Stops at the end event."""
    events = []
    for code, b1, b2 in tb.iter_events(data):
        if code == tb.EV_KEY:
            events.append(Press(b1) if b2 else Release(b1))
        elif code == tb.EV_DELAY:
            events.append(Delay((b1 << 8 | b2) * tb.DELAY_UNIT_MS))
        elif code == tb.EV_END:
            return events, b2, True
        else:
            raise ValueError(f"unknown macro event {code:02x} {b1:02x} {b2:02x}")
    return events, 1, False


def decode_image(image, name, slot=None):
    """DeviceImage -> Profile with what the tables hold. Parts the image lacks (read back: key map
    of profiles 2-3, ISS, launch commands, data of more than 4096 bytes) are listed in Profile.unknown."""
    total, entries = tb.decode_index(image.index)
    unknown = set()
    pairs = tb.decode_keymap(image.keymap) if image.keymap is not None else None
    if pairs is None:
        unknown.add("repeat")
    if len(image.data) < total:
        unknown.add("data")
    profile = Profile(name)

    slot_keys, remapped = {}, {}
    for pos in range(tb.MATRIX_SIZE):
        code, default = image.matrix[pos], tb.DEFAULT_MATRIX[pos]
        if code == default:
            continue
        if tb.SLOT_CODE <= code < tb.SLOT_CODE + tb.SLOT_KEYS:
            slot_keys.setdefault(code - tb.SLOT_CODE, []).append(pos)
        else:
            remapped[pos] = code
    done = set()
    for pos, code in remapped.items():
        if pos in done:
            continue
        group = key_of_position(pos)
        if all(remapped.get(p) == code for p in group.positions):
            done.update(group.positions)
            profile.remaps[group] = code
        else:
            done.add(pos)
            profile.remaps[StdKey((pos,))] = code

    for entry, e in enumerate(entries):
        if e.function == tb.FUNC_NONE:
            continue
        if entry < tb.T_KEYS:
            key = TKey(entry + 1)
        elif entry - tb.T_KEYS in slot_keys:
            key = StdKey(tuple(slot_keys[entry - tb.T_KEYS]))
        else:
            unknown.add(f"T{entry + 1} without a key")
            continue
        chunk = image.data[e.offset:e.offset + e.length]
        if e.function == tb.FUNC_MACRO:
            events, count, complete = decode_macro(chunk)
            repeat = REPEAT_ONCE if count == 1 else count
            if pairs is not None:
                repeat = {tb.REPEAT_HOLD: REPEAT_HOLD, tb.REPEAT_TOGGLE: REPEAT_TOGGLE}.get(pairs[entry][1], repeat)
            # keys with the same macro (shared data or a copy) get one macro; never a truncated one
            same = [n for n, m in profile.macros.items() if complete and not m.truncated and m.events == events]
            macro_name = same[0] if same else key_name(key).lower()
            if not same:
                profile.macros[macro_name] = Macro(events, truncated=not complete)
            profile.keys[key] = MacroRef(macro_name, repeat)
        elif e.function == tb.FUNC_SINGLE_KEY:
            if not chunk:
                unknown.add("data")
                continue
            profile.keys[key] = SingleKey(chunk[0])
        elif e.function == tb.FUNC_LAUNCH:
            unknown.add("launch")
            profile.keys[key] = Launch(None)
        else:
            raise ValueError(f"unknown function {e.function:02x} for T{entry + 1}")

    if image.iss is None:
        unknown.add("iss")
    else:
        for step, modifier in zip((1, 2), tb.decode_iss(image.iss)):
            if modifier:
                if slot is None:
                    profile.iss[modifier] = ISS_NEXT if step == 1 else ISS_PREV
                else:
                    profile.iss[modifier] = (slot - 1 + step) % 3 + 1
    profile.unknown = frozenset(unknown)
    return profile
