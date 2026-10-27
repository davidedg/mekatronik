"""Which profile a slot holds: the readback compared with what writing a profile there would leave,
element by element (keys with their function, remaps), and the macro index byte for byte (it also
pins the macro lengths when the data cannot be read). What cannot be read back does not count:
Instant Shift, launch commands, repeat modes of profiles 2-3, data of more than 4096 bytes.
The comparison is on meaning, so a profile written by the Windows software (left-over bytes after
a single key, stale repeat bytes) still matches. The index is compared with both encodings, with
and without shared macro data, whichever the slot was written with.
"""
from dataclasses import dataclass

from mekatronik.model.codec import SHARE_ALWAYS, SHARE_NEVER, build_image, decode_image
from mekatronik.model.profile import MacroRef, SingleKey


def elements(profile):
    """What a readback can tell of a profile: {("key", key) | ("remap", key): value}."""
    out = {}
    for key, function in profile.keys.items():
        if isinstance(function, MacroRef):
            macro = profile.macros[function.name]
            out[("key", key)] = ("macro", tuple(macro.events), function.repeat, macro.truncated)
        elif isinstance(function, SingleKey):
            out[("key", key)] = ("key", function.usage)
        else:
            out[("key", key)] = ("launch",)
    for key, usage in profile.remaps.items():
        out[("remap", key)] = usage
    return out


@dataclass(frozen=True)
class Match:
    same: int       # elements equal in both
    total: int      # elements in either
    exact: bool


def compare(read, profile, slot):
    """read: the DeviceImage read back from a slot; profile: a valid candidate -> Match.
    ValueError when the readback is not a profile this tool can decode."""
    got = elements(decode_image(read, "", slot))
    best, tried = None, []
    for share in (SHARE_NEVER, SHARE_ALWAYS):
        expected = build_image(profile, slot, iss={}, share=share)[0].as_read(slot)
        if expected in tried:
            continue
        tried.append(expected)
        want = elements(decode_image(expected, "", slot))
        same = sum(1 for k, v in want.items() if got.get(k) == v)
        match = Match(same, len(got.keys() | want.keys()), got == want and read.index == expected.index)
        if best is None or (match.exact, match.same) > (best.exact, best.same):
            best = match
    return best
