"""model/lights.py: zone names and values, and the lights now from those kept and `04`."""
import pytest

from mekatronik.model import lights
from mekatronik.model.lights import BACKLIGHT_KEY, DEFAULT, OTHER, SAME, LightError
from mekatronik.protocol.requests import Status


def test_parse():
    assert lights.parse([("wasd", "3"), ("arrows", "pulse"), ("keypad", "off"), ("logo", "off")]) == {
        0: 3, 1: "pulse", 2: "off", 3: "off"}
    assert lights.parse([("keys", 2), ("logo", "pulse")]) == {0: 2, 1: 2, 2: 2, 3: "pulse"}
    assert lights.parse([("arrows", "off"), ("keys", 1)]) == {0: 1, 1: "off", 2: 1}  # the zone named wins
    assert lights.parse([]) == {}


@pytest.mark.parametrize("items, message", [
    ([("logo", "3")], "logo: 3, need pulse or off"),
    ([("logo", "on")], "need pulse or off"),
    ([("wasd", "4")], "wasd: 4, need off, 0-3 or pulse"),
    ([("wasd", True)], "need off"),
    ([("wasd", 2.0)], "need off"),
    ([("keys", "Pulse")], "keys: 'Pulse'"),
    ([("numpad", "3")], "numpad: no such light zone; known: wasd, arrows, keypad, logo, keys"),
    ([("wasd", "1"), ("wasd", "2")], "wasd given twice"),
    ([("keys", "1"), ("keys", "2")], "keys given twice"),
])
def test_parse_errors(items, message):
    with pytest.raises(LightError, match=message.replace("(", r"\(")):
        lights.parse(items)


def test_apply_and_describe():
    assert lights.apply(DEFAULT, {3: "off", 1: 0}) == (3, 0, 3, "off")
    assert lights.describe((3, "pulse", "off", "off")) == "wasd 3, arrows pulse, keypad off, logo off"


def status(backlight, *zones):
    return Status(backlight, zones, 1)


KEPT = (1, "pulse", "off", "off")


def test_current_same():
    assert lights.current(KEPT, status(4, 1, 4, 0)) == lights.Current(KEPT, SAME)
    assert lights.current(DEFAULT, status(3, 3, 3, 3)) == lights.Current(DEFAULT, SAME)
    # after a power-on `04` keeps the old levels: the keyboard shows the default, nothing tells
    assert lights.current(KEPT, status(4, 1, 4, 0)).change == SAME


def test_current_backlight_key():
    """The key sets the zones that are on to its level; off zones and the logo stay."""
    assert lights.current(KEPT, status(2, 2, 2, 0)) == lights.Current((2, 2, "off", "off"), BACKLIGHT_KEY)
    assert lights.current(KEPT, status(4, 4, 4, 0)) == lights.Current(("pulse", "pulse", "off", "off"), BACKLIGHT_KEY)
    assert lights.current(KEPT, status(0, 0, 0, 0)) == lights.Current((0, 0, "off", "off"), BACKLIGHT_KEY)
    assert lights.current(DEFAULT, status(1, 1, 1, 1)) == lights.Current((1, 1, 1, "pulse"), BACKLIGHT_KEY)


def test_current_other():
    """Not the key's signature: kept lights stay the reference."""
    assert lights.current(KEPT, status(3, 3, 3, 3)) == lights.Current(KEPT, OTHER)  # a `14` after power-on
    assert lights.current(KEPT, status(2, 2, 1, 0)) == lights.Current(KEPT, OTHER)  # on zones differ
    assert lights.current(KEPT, status(2, 1, 2, 0)) == lights.Current(KEPT, OTHER)
    assert lights.current(("off", "off", "off", "pulse"), status(3, 3, 0, 0)).change == OTHER  # no zone on
    assert lights.current(KEPT, status(9, 9, 9, 0)).change == OTHER
