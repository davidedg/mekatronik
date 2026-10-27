"""layouts/: text -> keys with the system layouts (skipped without libxkbcommon or the layouts)."""
import pytest

from mekatronik.layouts import xkb
from mekatronik.model import keys
from mekatronik.model.keytable import USAGE_TO_CODE

CODES = {USAGE_TO_CODE[u] for u in keys.POSITIONS if u in USAGE_TO_CODE}
KEY_E, KEY_Q, KEY_2, KEY_APOSTROPHE, KEY_102ND, KEY_ENTER, KEY_KP1, KEY_1 = 18, 16, 3, 40, 86, 28, 79, 2


def layout(name):
    if not xkb.available():
        pytest.skip("libxkbcommon not installed")
    try:
        return xkb.Layout(name, CODES)
    except xkb.LayoutError as e:
        pytest.skip(str(e))


def test_italian():
    it = layout("it")
    strokes, missing = it.strokes("<€#È\n")
    assert strokes == [(KEY_102ND, False, False), (KEY_E, False, True), (KEY_APOSTROPHE, False, True),
                       (KEY_ENTER, False, False)]
    assert missing == "È"
    assert it.character(KEY_102ND, shift=True) == ">"


def test_us_has_no_third_level():
    us = layout("us")
    assert us.strokes("@")[0] == [(KEY_2, True, False)]
    assert all(not us.character(c, altgr=True) or us.character(c, altgr=True) == us.character(c) for c in CODES)


def test_main_block_before_keypad():
    us = layout("us")
    assert us.strokes("1")[0] == [(KEY_1, False, False)]
    assert us.character(KEY_KP1) in ("", "1")


def test_only_given_codes():
    if not xkb.available():
        pytest.skip("libxkbcommon not installed")
    small = xkb.Layout("us", {KEY_Q})
    assert small.strokes("qa") == ([(KEY_Q, False, False)], "a")


def test_names():
    assert xkb.split_name("it") == ("it", "")
    assert xkb.split_name("de(nodeadkeys)") == ("de", "nodeadkeys")
    with pytest.raises(xkb.LayoutError):
        xkb.split_name("it;rm -rf")
    if xkb.available():
        with pytest.raises(xkb.LayoutError):
            xkb.Layout("nosuchlayout", CODES)
