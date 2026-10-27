"""The lights by name: zones wasd, arrows, keypad (each off, a level 0-3 or pulse) and the logo (pulse
or off), always all four, as (wasd, arrows, keypad, logo); the bytes are in protocol.requests.

The keyboard forgets them at power-on, and `04` cannot show the logo, cannot tell off from level 0,
and still reports the old levels after a power-on, so the lights kept on the computer are the
reference. current() checks them against `04`: the backlight key may have changed them since.
"""
from dataclasses import dataclass

from mekatronik.protocol import requests as rq

ZONES = rq.LIGHT_ZONES
KEYS = "keys"                        # the three key zones at once (not the logo)
OFF, PULSE = rq.LIGHT_OFF, rq.LIGHT_PULSE
DEFAULT = (3, 3, 3, PULSE)           # at power-on
SAME, BACKLIGHT_KEY, OTHER = "same", "backlight key", "other"


class LightError(ValueError):
    pass


def check(name, value):
    """A zone name and its value from the command line ("3") or a file (3, "pulse") -> off | 0-3 | pulse;
    LightError (without the name) when not valid."""
    if name != KEYS and name not in ZONES:
        raise LightError(f"no such light zone; known: {', '.join(ZONES + (KEYS,))}")
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    try:
        for zone in range(rq.LOGO) if name == KEYS else [ZONES.index(name)]:
            rq.light_request(zone, value)
    except ValueError:
        need = "pulse or off" if name == ZONES[rq.LOGO] else "off, 0-3 or pulse"
        raise LightError(f"{value!r}, need {need}") from None
    return value


def parse(items):
    """[(name, value)] -> {zone 0-3: value}. `keys` gives zones 0-2; a zone named too wins over it."""
    named, keys = {}, None
    for name, value in items:
        try:
            value = check(name, value)
        except LightError as e:
            raise LightError(f"{name}: {e}") from None
        if name == KEYS:
            if keys is not None:
                raise LightError(f"{KEYS} given twice")
            keys = value
        elif ZONES.index(name) in named:
            raise LightError(f"{name} given twice")
        else:
            named[ZONES.index(name)] = value
    changes = {zone: keys for zone in range(rq.LOGO)} if keys is not None else {}
    changes.update(named)
    return changes


def apply(lights, changes):
    """lights with the zones of changes replaced."""
    return tuple(changes.get(zone, value) for zone, value in enumerate(lights))


def describe(lights):
    return ", ".join(f"{name} {value}" for name, value in zip(ZONES, lights))


@dataclass(frozen=True)
class Current:
    lights: tuple
    change: str      # SAME: `04` reads what was set; BACKLIGHT_KEY: the key changed the zones that are on
                     # (lights has its level); OTHER: `04` reads something else (lights is what was set)


def current(kept, status):
    """The lights now, from those kept (DEFAULT when none) and the `04` status.

    The backlight key sets every zone that is on (level 0 included) to its level, reported in byte 1
    of `04`; zones that are off and the logo stay. So when `04` differs from what was kept, it is the
    key only if the zones kept off read 0 and those kept on all read byte 1. Anything else (another
    program, or a `14` after a power-on, which reads the default levels) is reported, and the kept
    lights stay the reference. A power-on alone shows no difference: `04` keeps the old levels."""
    if tuple(status.zones) == rq.status_levels(kept):
        return Current(kept, SAME)
    on = [zone for zone in range(rq.LOGO) if kept[zone] != OFF]
    level = status.backlight
    if (on and level in range(5) and all(status.zones[z] == (level if z in on else 0) for z in range(rq.LOGO))):
        value = PULSE if level == 4 else level
        return Current(tuple(value if zone in on else kept[zone] for zone in range(rq.LOGO)) + kept[rq.LOGO:],
                       BACKLIGHT_KEY)
    return Current(kept, OTHER)
