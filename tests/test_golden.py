"""The writes of the Windows vendor software (tests/fixtures, extracted from USB captures) against
our encoder and decoder, table by table.

Windows bytes that the encoder does not reproduce are listed in each fixture ([leftovers]) and
normalised to what we write: bytes 2-3 of a single key (left-over memory, we write 00), the key
map pair of a cleared key (Windows keeps the old one, we reset it), an index entry of T13+ with
no key in the matrix (not expressible in a profile: only the matrix is compared). Windows never
shares macro data, so the encoder is compared with sharing off (SHARE_NEVER).
The expected profiles (tests/golden) are written from the documented intent of each capture.
"""
import pathlib
import tomllib

import pytest

from mekatronik import layouts
from mekatronik.model import codec
from mekatronik.model.keys import parse_key
from mekatronik.model.keytable import USAGE_TO_CODE
from mekatronik.model.profile import Launch, MacroRef, Press, Release
from mekatronik.model.validate import check_profile
from mekatronik.protocol import tables as tb
from mekatronik.storage.profiles import CODE_TO_USAGE, load_profile

HERE = pathlib.Path(__file__).parent
FIXTURES = sorted((HERE / "fixtures").glob("*.toml"))
GOLDEN = sorted((HERE / "golden").glob("*.toml"))
TABLES = ("matrix", "index", "data", "keymap", "iss")


def load_fixture(path):
    fx = tomllib.loads(path.read_text())
    for table in ("matrix", "index", "data", "keymap"):
        fx[table] = bytes.fromhex(fx[table])
    fx.setdefault("leftovers", {})
    return fx


def captured_image(fx):
    return tb.DeviceImage(fx["matrix"], fx["index"], fx["data"], fx["keymap"], fx["iss"])


def expected(fx):
    """The captured tables with the listed Windows leftovers replaced by our bytes."""
    data, keymap = bytearray(fx["data"]), bytearray(fx["keymap"])
    _, entries = tb.decode_index(fx["index"])
    for name in fx["leftovers"].get("single_key_tail", []):
        e = entries[int(name[1:]) - 1]
        data[e.offset + 1:e.offset + 3] = b"\x00\x00"
    for name in fx["leftovers"].get("stale_repeat", []):
        n = int(name[1:]) - 1
        keymap[1 + 2 * n:3 + 2 * n] = bytes([n if n < tb.T_KEYS else 0, 0])
    return {"matrix": fx["matrix"], "index": fx["index"], "data": bytes(data), "keymap": bytes(keymap),
            "iss": fx["iss"]}


def compare(image, fx, tables=TABLES):
    want = expected(fx)
    got = {t: getattr(image, t) for t in tables}
    diff = {t: (got[t].hex(" ") if isinstance(got[t], bytes) else got[t]) for t in tables if got[t] != want[t]}
    assert not diff, f"tables differing from {fx['source']} frame {fx['frame']}: {diff}"
    if "data" in tables:
        assert [[o, len(b)] for o, b in tb.data_blocks(image.data)] == fx["blocks"]


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_decode_then_encode(path):
    fx = load_fixture(path)
    profile = codec.decode_image(captured_image(fx), "x", slot=fx["slot"])
    image, _ = codec.build_image(profile, fx["slot"], share=codec.SHARE_NEVER)
    if "orphan_entry" in fx["leftovers"]:
        assert "T14 without a key" in profile.unknown
        compare(image, fx, ("matrix",))
    else:
        assert profile.unknown <= {"launch"}
        compare(image, fx)


def golden_pairs():
    return [(g, HERE / "fixtures" / g.name) for g in GOLDEN]


@pytest.mark.parametrize("golden, fixture", golden_pairs(), ids=lambda p: p.stem)
def test_profile_encodes_to_capture(golden, fixture):
    fx = load_fixture(fixture)
    profile, report = load_profile(golden)
    assert not report.errors, [e.message for e in report.errors]
    report, image = check_profile(profile, slot=fx["slot"], share=codec.SHARE_NEVER)
    assert not report.errors and image is not None, [e.message for e in report.errors]
    compare(image, fx)


@pytest.mark.parametrize("golden, fixture", golden_pairs(), ids=lambda p: p.stem)
def test_capture_decodes_to_profile(golden, fixture):
    fx = load_fixture(fixture)
    want, _ = load_profile(golden)
    got = codec.decode_image(captured_image(fx), "x", slot=fx["slot"])
    assert set(got.keys) == set(want.keys)
    for key, function in want.keys.items():
        if isinstance(function, MacroRef):
            assert got.keys[key].repeat == function.repeat, key
            assert got.macros[got.keys[key].name].events == want.macros[function.name].events, key
        elif isinstance(function, Launch):
            assert got.keys[key] == Launch(None)
        else:
            assert got.keys[key] == function
    assert got.remaps == want.remaps
    assert got.iss == want.iss


def test_import_remaps():
    # remaps set in the vendor software for this write: Tab->A, Q->B, Space->C, kp0->D, Insert->Z,
    # Pause->Y (they typed "abcdzy" in Game mode); F11 launches a program (T13)
    fx = load_fixture(HERE / "fixtures" / "20261022-084252-import-keys-f14668.toml")
    got = codec.decode_image(captured_image(fx), "x", slot=fx["slot"])
    remaps = {"tab": 0x04, "q": 0x05, "space": 0x06, "kp0": 0x07, "insert": 0x1D, "pause": 0x1C}
    assert got.remaps == {parse_key(k): v for k, v in remaps.items()}
    assert got.keys[parse_key("f11")] == Launch(None)


def typed_text(events, layout):
    """What the events type, with the Windows rule that Ctrl+Alt is AltGr."""
    held, out = set(), ""
    for ev in events:
        if isinstance(ev, Press):
            held.add(ev.usage)
            if ev.usage < 0xE0:
                shift = bool(held & {0xE1, 0xE5})
                altgr = 0xE6 in held or {0xE0, 0xE2} <= held
                out += layout.character(USAGE_TO_CODE[ev.usage], shift, altgr)
        elif isinstance(ev, Release):
            held.discard(ev.usage)
    return out


def test_long_macro_types_the_documented_text():
    # recorded in the vendor software: 3 x supercalifragilistichespiralidoso, 1234567890, !, then €
    # with AltGr (left Ctrl + right Alt) and with Ctrl+Alt
    if not layouts.available():
        pytest.skip("no keyboard layouts on this system (libxkbcommon)")
    it = layouts.load("it", CODE_TO_USAGE)
    fx = load_fixture(HERE / "fixtures" / "20261022-000256-longmacro-f16292.toml")
    got = codec.decode_image(captured_image(fx), "x", slot=fx["slot"])
    word = "supercalifragilistichespiralidoso"
    assert {got.keys[parse_key(key)].name for key in ("T1", "T2", "T3", "T4")} == {"t1"}  # one macro, 4 keys
    assert typed_text(got.macros["t1"].events, it) == word * 3 + "1234567890!€€"
    assert typed_text(got.macros["t7"].events, it) == "€€"


LONG = "20261022-000256-longmacro-f16292"


def test_long_profile_shares_its_macro():
    # T1-T4 hold the same 1410-byte macro: shared, the profile fits in one readable block
    profile, _ = load_profile(HERE / "golden" / f"{LONG}.toml")
    fx = load_fixture(HERE / "fixtures" / f"{LONG}.toml")
    report, image = check_profile(profile, slot=2)
    assert not report.errors and "not_readable" not in report.warnings
    total, entries = tb.decode_index(image.index)
    assert total == len(image.data) == 5724 - 3 * 1410 == 1494
    assert len({(e.offset, e.length) for e in entries[:4]}) == 1 and entries[0].length == 1410
    assert image.data == fx["data"][:1410] + fx["data"][4 * 1410:]
    back = codec.decode_image(image, "x", slot=2)
    assert back.macros["t1"].events == profile.macros["lunga"].events and set(back.macros) == {"t1", "t7"}
    assert codec.build_image(back, 2, share=codec.SHARE_NEVER)[0].data == fx["data"]


def test_share_modes():
    # gui-features2 f50080: T1 = T13 (F12) and T4 = T5 (hold and toggle) hold the same macros
    profile, _ = load_profile(HERE / "golden" / "20261021-213120-gui-features2-f50080.toml")
    never, _ = codec.build_image(profile, 1, share=codec.SHARE_NEVER)
    auto, _ = codec.build_image(profile, 1)
    always, _ = codec.build_image(profile, 1, share=codec.SHARE_ALWAYS)
    assert auto == never and len(never.data) == 212  # small: as Windows
    _, entries = tb.decode_index(always.index)
    assert entries[0] == entries[12] and entries[3] == entries[4]
    assert len(always.data) == 212 - 27 - 30
    assert codec.decode_image(always, "x", slot=1).keys == codec.decode_image(never, "x", slot=1).keys

