"""The Windows keyboard layouts (KLID, 8 hex digits) that have an xkb equivalent, so that a profile names
its layout the same way on both systems: files keep the xkb name ("it"), and a Windows layout with no
equivalent its KLID ("0000041A"). Pure data: the common layouts, written by hand and checked by comparing
the characters of each Windows layout DLL with xkb (milestone 10, stage 1). A pair is kept when, alone and
with Shift, every key makes the same character on both systems, except where one of them has a dead key or
nothing, and except the ISO key next to left Shift (pc105 xkb puts < > there where some Windows layouts do
not). The AltGr levels differ more (xkb has many more): a text is turned into keys with the layout of the
system it is applied on, and what that one cannot type is reported. Left out: Japanese (the DLL's own tables
are the 101-key ones), Ukrainian and Lithuanian (00010427): digits and letters elsewhere."""
import re

from mekatronik.layouts.base import LayoutError

KLID_TO_XKB = {
    "00000409": "us",                # US
    "00020409": "us(intl)",          # United States-International
    "00010409": "us(dvorak)",        # United States-Dvorak
    "00000809": "gb",                # United Kingdom
    "00001809": "ie",                # Irish
    "00000410": "it",                # Italian
    "00000407": "de",                # German
    "00000807": "ch",                # Swiss German
    "0000100C": "ch(fr)",            # Swiss French
    "0000040C": "fr",                # French (Legacy, AZERTY)
    "0000080C": "be",                # Belgian French
    "00000413": "nl",                # Dutch
    "0000040A": "es",                # Spanish
    "0000080A": "latam",             # Latin American
    "00000816": "pt",                # Portuguese
    "00000416": "br",                # Portuguese (Brazil ABNT)
    "00000406": "dk",                # Danish
    "00000414": "no",                # Norwegian
    "0000041D": "se",                # Swedish
    "0000040B": "fi",                # Finnish
    "0000040F": "is",                # Icelandic
    "00000415": "pl",                # Polish (Programmers)
    "00000405": "cz",                # Czech
    "0000041B": "sk",                # Slovak
    "0000040E": "hu",                # Hungarian
    "0000041A": "hr",                # Croatian
    "00000424": "si",                # Slovenian
    "00000425": "ee",                # Estonian
    "00010426": "lv",                # Latvian (QWERTY)
    "00020427": "lt(std)",           # Lithuanian Standard
    "00000419": "ru",                # Russian
    "00000408": "gr",                # Greek
    "0000041F": "tr",                # Turkish Q
    "00001009": "ca",                # Canadian French
    "00011009": "ca(multix)",        # Canadian Multilingual Standard
    "00000412": "kr",                # Korean
}

XKB_TO_KLID = {xkb: klid for klid, xkb in KLID_TO_XKB.items()}


def is_klid(name):
    return bool(re.fullmatch(r"[0-9A-Fa-f]{8}", name))


def to_klid(name):
    """A layout name of a file -> the Windows layout (KLID)."""
    if is_klid(name):
        return name.upper()
    klid = XKB_TO_KLID.get(name.strip())
    if klid is None:
        raise LayoutError(f"layout {name!r}: no Windows keyboard layout is known to match it; "
                          "choose a Windows layout")
    return klid


def to_xkb(name):
    """A layout name of a file -> the xkb layout."""
    if not is_klid(name):
        return name
    xkb = KLID_TO_XKB.get(name.upper())
    if xkb is None:
        raise LayoutError(f"layout {name!r}: a Windows keyboard layout with no Linux equivalent; "
                          "choose a Linux layout")
    return xkb


def file_name(klid):
    """How a file names a Windows layout: its xkb name when it has one, else the KLID."""
    return KLID_TO_XKB.get(klid.upper(), klid.upper())
