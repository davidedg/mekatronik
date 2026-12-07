"""layouts/: text -> keys with the system layouts (skipped without libxkbcommon or the layouts). The same
tests run on Linux (xkb) and Windows (the layout DLLs): both backends must agree."""
import sys

import pytest

from mekatronik import layouts
from mekatronik.layouts import klids, xkb
from mekatronik.model import keys
from mekatronik.model.keytable import USAGE_TO_CODE

CODES = {USAGE_TO_CODE[u] for u in keys.POSITIONS if u in USAGE_TO_CODE}
KEY_E, KEY_Q, KEY_2, KEY_APOSTROPHE, KEY_102ND, KEY_ENTER, KEY_KP1, KEY_1 = 18, 16, 3, 40, 86, 28, 79, 2
KEY_LEFTBRACE, KEY_SEMICOLON, KEY_TAB, KEY_KPENTER, KEY_KPSLASH, KEY_KPASTERISK = 26, 39, 15, 96, 98, 55
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows layouts")


def layout(name, codes=CODES):
    if not layouts.available():
        pytest.skip("no keyboard layouts on this system (libxkbcommon)")
    try:
        return layouts.load(name, codes)
    except layouts.LayoutError as e:
        pytest.skip(str(e))


def test_italian():
    it = layout("it")
    strokes, missing = it.strokes("<€#È\n")
    assert [it.character(*stroke) for stroke in strokes] == ["<", "€", "#", "\n"]
    assert strokes[0] == (KEY_102ND, False, False) and strokes[2:] == [(KEY_APOSTROPHE, False, True),
                                                                        (KEY_ENTER, False, False)]
    assert strokes[1] in ((KEY_E, False, True), (6, False, True))    # Windows has € on AltGr+5 too
    assert missing == "È"
    assert it.character(KEY_102ND, shift=True) == ">" and it.character(KEY_E, altgr=True) == "€"


def test_us_has_no_third_level():
    us = layout("us")
    assert us.strokes("@")[0] == [(KEY_2, True, False)]
    assert all(not us.character(c, altgr=True) or us.character(c, altgr=True) == us.character(c) for c in CODES)


def test_main_block_before_keypad():
    us = layout("us")
    assert us.strokes("1")[0] == [(KEY_1, False, False)]
    assert us.character(KEY_KP1) in ("", "1")
    assert us.strokes("\t\n/*")[0] == [(KEY_TAB, False, False), (KEY_ENTER, False, False), (53, False, False),
                                       (9, True, False)]
    assert us.character(KEY_KPENTER) == "\n" and us.character(KEY_KPSLASH) == "/"
    assert us.character(KEY_KPASTERISK) == "*"


def test_only_given_codes():
    small = layout("us", {KEY_Q})
    assert small.strokes("qa") == ([(KEY_Q, False, False)], "a")


def test_names():
    assert xkb.split_name("it") == ("it", "")
    assert xkb.split_name("de(nodeadkeys)") == ("de", "nodeadkeys")
    with pytest.raises(layouts.LayoutError):
        xkb.split_name("it;rm -rf")
    assert layouts.LayoutError is xkb.LayoutError
    if layouts.available():
        with pytest.raises(layouts.LayoutError):
            layouts.load("nosuchlayout", CODES)


def test_windows_names_in_files():
    """Files name a layout by its xkb name; a Windows layout with no xkb equivalent by its KLID."""
    assert klids.to_klid("it") == "00000410" and klids.to_klid("0000041a") == "0000041A"
    assert klids.to_xkb("00000410") == "it" and klids.to_xkb("de(nodeadkeys)") == "de(nodeadkeys)"
    assert klids.file_name("00000410") == "it" and klids.file_name("0001041f") == "0001041F"
    with pytest.raises(layouts.LayoutError, match="no Linux equivalent"):
        klids.to_xkb("0001041F")
    with pytest.raises(layouts.LayoutError, match="no Windows keyboard layout"):
        klids.to_klid("de(nodeadkeys)")
    assert len(set(klids.KLID_TO_XKB.values())) == len(klids.KLID_TO_XKB)
    assert all(k == k.upper() and klids.is_klid(k) for k in klids.KLID_TO_XKB)


def test_klid_in_a_file_on_this_system():
    it = layout("00000410")
    assert it.strokes("ò")[0] == [(KEY_SEMICOLON, False, False)]


@windows_only
def test_windows_dead_keys_and_caps_rows():
    fr = layout("fr")            # not installed for the user: read from KBDFR.DLL all the same
    assert fr.character(KEY_LEFTBRACE) == ""                   # dead circumflex and diaeresis
    assert fr.strokes("^¨") == ([(10, False, True)], "¨")      # ^ also on AltGr+9, ¨ only dead
    sg = layout("ch")            # Swiss German: rows for Caps Lock (SGCAPS) are not the characters
    assert sg.character(KEY_LEFTBRACE) == "ü" and sg.character(KEY_SEMICOLON) == "ö"


@windows_only
def test_windows_lists():
    names = dict(layouts.names())
    assert names["it"] and names["us"] and "0001041F" in names
    assert layouts.system_layout() in names
