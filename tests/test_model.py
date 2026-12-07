"""model/: key names, event strings, profile <-> tables, validation."""
import pytest

from mekatronik.model import codec
from mekatronik.model.events import EventSyntaxError, format_events, parse_events
from mekatronik.model.keys import KeyNameError, StdKey, TKey, key_name, parse_key, parse_target, usage_name
from mekatronik.model.profile import Delay, Launch, Macro, MacroRef, Press, Profile, Release, SingleKey
from mekatronik.model.validate import check_profile
from mekatronik.protocol import tables as tb

from test_protocol import A_THEN_B, MIX, ONE_TWO_3_TIMES, h


# --- key names

def test_names():
    assert parse_key("A") == parse_key("KEY_a") == StdKey((0x30,))
    assert parse_key("f12") == StdKey((0x5A,)) and parse_key("scrolllock") == StdKey((0x5B,))
    assert parse_key("102nd") == StdKey((0x4F,))
    assert parse_key("t7") == TKey(7)
    assert parse_target("leftctrl") == 0xE0 and parse_target("0x64") == 0x64 and parse_target("f13") == 0x68


def test_shared_name():
    # backslash: usages 31 (ANSI key, position 64) and 32 (ISO key, position 5e)
    assert parse_key("backslash") == StdKey((0x5E, 0x64))
    assert parse_key("0x32") == StdKey((0x5E,))
    assert parse_target("backslash") == 0x31
    assert key_name(StdKey((0x5E, 0x64))) == "backslash" and key_name(StdKey((0x5E,))) == "0x32"
    assert usage_name(0x31) == "backslash" and usage_name(0x32) == "0x32"


@pytest.mark.parametrize("name", ["f13", "t13", "T20", "0xb4", "0xcc", "nosuchkey", "profile1"])
def test_bad_keys(name):
    with pytest.raises(KeyNameError):
        parse_key(name)


def test_target_not_a_t_key():
    with pytest.raises(KeyNameError):
        parse_target("T1")


def test_every_key_has_a_name():
    for pos in range(0x90):
        code = tb.DEFAULT_MATRIX[pos]
        if code and not tb.is_dedicated_code(code):
            assert parse_key(key_name(StdKey((pos,)))) == StdKey((pos,))


# --- event strings

def test_events():
    ev = parse_events("a 50ms +leftshift b -leftshift 1.5s")
    assert ev == [Press(4), Release(4), Delay(50), Press(0xE1), Press(5), Release(5), Release(0xE1), Delay(1500)]
    assert format_events(ev) == "a 50ms +leftshift b -leftshift 1500ms"
    assert parse_events(format_events(ev)) == ev


@pytest.mark.parametrize("text", ["a 1.0001s", "nosuchkey", "a 5x", "T1"])
def test_bad_events(text):
    with pytest.raises(EventSyntaxError):
        parse_events(text)


# --- profile -> tables, against formats/*.md

def profile_p1():
    """The profile 1 of the macro-index example: macros on T1, T2, launch on T3, macro on T13 (F12)."""
    p = Profile("p1")
    p.macros["ab"] = Macro(parse_events("+a 150ms -a 1900ms +b 50ms -b"))
    p.macros["onetwo"] = Macro(parse_events("+1 50ms -1 1000ms +2 50ms -2 0ms"))
    p.keys[TKey(1)] = MacroRef("ab")
    p.keys[TKey(2)] = MacroRef("onetwo", 3)
    p.keys[TKey(3)] = Launch("kate")
    p.keys[parse_key("f12")] = MacroRef("ab")
    return p


def test_macro_bytes():
    assert codec.macro_bytes(parse_events("+a 150ms -a 1900ms +b 50ms -b")) == A_THEN_B
    assert codec.macro_bytes(parse_events("+1 50ms -1 1000ms +2 50ms -2 0ms"), 3) == ONE_TWO_3_TIMES
    mix = "+1 450ms +3 100ms -3 100ms -1 0ms +leftctrl 50ms +c 50ms -c 50ms -leftctrl 0ms +pageup 50ms -pageup 0ms"
    assert codec.macro_bytes(parse_events(mix)) == MIX


def test_delay_rules():
    # adjacent delays merged; a delay rounding to 0 is still written; no delay added
    assert codec.macro_bytes(parse_events("a 20ms 30ms b")) == h("84 04 01 84 04 00 87 00 01 84 05 01 84 05 00"
                                                                 "86 00 01 87 00 01")
    assert codec.macro_bytes(parse_events("a 20ms")) == h("84 04 01 84 04 00 87 00 00 86 00 01 87 00 01")
    assert codec.macro_bytes(parse_events("a 75ms")) == h("84 04 01 84 04 00 87 00 02 86 00 01 87 00 01")


def test_launch_number_byte():
    assert tb.launch_data(2, 2) == h("43 fd") and tb.launch_data(19, 3) == h("74 fd") and tb.launch_data(2) == h("03 fd")
    assert tb.launch_number(0x43) == (3, 2) and tb.launch_number(0x74) == (20, 3) and tb.launch_number(0x03) == (3, None)


def test_build_image_p1():
    image, launches = codec.build_image(profile_p1(), 1)
    assert image.index == h("14 00 69 00 56 | 20 00 00 00 1b | 20 00 1b 00 1e | 11 00 39 00 02"
                            + " 00 00 00 00 00" * 9 + "| 20 00 3b 00 1b" + " 00 00 00 00 00" * 7)
    assert image.data == A_THEN_B + ONE_TWO_3_TIMES + h("03 fd") + A_THEN_B
    with_slot = codec.build_image(profile_p1(), 1, launch_slot=True)[0]
    assert with_slot.data == A_THEN_B + ONE_TWO_3_TIMES + h("23 fd") + A_THEN_B    # T3 of slot 1: 1 << 5 | 3
    assert with_slot.index == image.index
    assert image.matrix[0x5A] == 0xD8 and image.matrix[:0x5A] == tb.DEFAULT_MATRIX[:0x5A]
    assert tb.decode_keymap(image.keymap)[:4] == [(0, 1), (1, 1), (2, 1), (3, 0)]
    assert tb.decode_keymap(image.keymap)[12] == (0xD8, 1)
    assert launches == {3: "kate"} and image.iss == 0


def test_build_image_iss_and_remap():
    p = Profile("x", iss={0xE1: 2, 0xE0: 3})
    p.remaps[parse_key("scrolllock")] = 0xE0
    image, _ = codec.build_image(p, 1)
    assert image.iss == 0xE0E1 and image.matrix[0x5B] == 0xE0
    image, _ = codec.build_image(Profile("y", iss={0xE1: 3, 0xE2: 1}), 2)
    assert image.iss == 0xE2E1
    image, _ = codec.build_image(Profile("z", iss={0xE1: "next", 0xE2: "prev"}), None)
    assert image.iss == 0xE2E1
    image, _ = codec.build_image(Profile("w", iss={0xE1: 2}), None)
    assert image.iss is None


def test_empty_profile():
    # formats/README.md "An empty profile"
    image, _ = codec.build_image(Profile("empty"), 3)
    assert image.matrix == tb.DEFAULT_MATRIX and image.data == b"" and image.iss == 0
    assert image.index == h("14 00 69 00 00") + bytes(100)
    assert image.keymap == h("14 | 00 00 01 00 02 00 03 00 04 00 05 00 06 00 07 00 08 00 09 00 0a 00 0b 00"
                             + " 00 00" * 8) + bytes(22)


def test_shared_name_one_slot():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a"))
    p.keys[parse_key("backslash")] = MacroRef("m")
    image, _ = codec.build_image(p, 1)
    assert image.matrix[0x5E] == image.matrix[0x64] == 0xD8


def test_decode_round_trip():
    p = profile_p1()
    image, _ = codec.build_image(p, 1)
    back = codec.decode_image(image, "p1", slot=1)
    assert back.unknown == {"launch"}
    assert back.keys[TKey(3)] == Launch(None)
    assert back.keys[TKey(2)] == MacroRef("t2", 3)
    assert back.macros["t1"].events == p.macros["ab"].events
    assert back.keys[parse_key("f12")] == MacroRef("t1") and set(back.macros) == {"t1", "t2"}
    back.keys[TKey(3)] = Launch("kate")
    assert codec.build_image(back, 1)[0] == image


def test_decode_readback():
    image, _ = codec.build_image(profile_p1(), 2)
    read = tb.DeviceImage(image.matrix, image.index, image.data[:30])   # no key map, no ISS, partial data
    back = codec.decode_image(read, "r")
    assert {"repeat", "iss", "data", "launch"} <= back.unknown
    assert back.macros["t2"].truncated


def test_decode_single_key_and_remap():
    p = Profile("x")
    p.keys[TKey(8)] = SingleKey(0x1B)
    p.remaps[parse_key("backslash")] = 0x04
    p.remaps[parse_key("tab")] = 0x04
    back = codec.decode_image(codec.build_image(p, 3)[0], "x")
    assert back.keys == {TKey(8): SingleKey(0x1B)}
    assert back.remaps == {parse_key("backslash"): 4, parse_key("tab"): 4}


# --- validation

def test_valid_profile():
    report, image = check_profile(profile_p1(), slot=1)
    assert not report.errors and image is not None
    assert list(report.warnings) == ["game_mode_only"]


def test_one_warning_per_kind():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a 20ms b 120ms c 30ms 40ms"))
    p.keys[TKey(1)] = MacroRef("m")
    report, image = check_profile(p)
    assert list(report.warnings) == ["delay_rounded"] and len(report.warnings["delay_rounded"]) == 3
    assert len(report.warning_lines()) == 1


@pytest.mark.parametrize("change, message", [
    (lambda p: p.keys.update({parse_key(k): MacroRef("m") for k in "abcdefghi"}), "standard keys"),
    (lambda p: p.remaps.update({parse_key("a"): 0x70}), "above 6f"),
    (lambda p: p.remaps.update({TKey(1): 0x04}), "T key"),
    (lambda p: p.keys.update({TKey(2): MacroRef("nope")}), "not defined"),
    (lambda p: p.keys.update({TKey(2): MacroRef("m", 0)}), "repeat"),
    (lambda p: p.keys.update({TKey(2): MacroRef("m", "sometimes")}), "repeat"),
    (lambda p: p.keys.update({TKey(2): Launch(" ")}), "command"),
    (lambda p: p.keys.update({parse_key("f5"): SingleKey(0x1B)}), '[remap] f5 = "x"'),
    (lambda p: p.iss.update({0xE1: 1}), "slot itself"),
    (lambda p: p.iss.update({0xE5: 2}), "only leftctrl"),
    (lambda p: p.iss.update({0xE1: 2, 0xE0: 2}), "same slot"),
    (lambda p: p.macros.update({"m": Macro(parse_events("a 3300s"))}), "at most 3276750"),
    (lambda p: p.macros.update({"m": Macro(parse_events("50ms"))}), "no key events"),
    (lambda p: (p.remaps.update({parse_key("f1"): 4}), p.keys.update({parse_key("f1"): MacroRef("m")})),
     "both"),
])
def test_errors(change, message):
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a"))
    p.keys[TKey(1)] = MacroRef("m")
    change(p)
    report, image = check_profile(p, slot=1)
    assert image is None and any(message in e.message for e in report.errors), report.errors


def test_data_size():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a " * 700))   # 1400 events, 4206 bytes
    p.keys[TKey(1)] = MacroRef("m")
    report, image = check_profile(p)
    assert not report.errors and "not_readable" in report.warnings
    p.macros["m"] = Macro(parse_events("a " * 2720))  # 16326 bytes: the limit
    report, image = check_profile(p)
    assert len(image.data) == tb.DATA_LIMIT == 16326 and not report.errors
    p.macros["m"] = Macro(parse_events("a " * 2720 + "50ms"))
    report, image = check_profile(p)
    assert image is None and report.errors[0].message == (
        "16329 bytes of macro data, at most 16326 (the largest tried on the keyboard)")


def test_data_size_shared():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a " * 2200))  # 13206 bytes
    p.keys[TKey(1)] = MacroRef("m")
    p.keys[TKey(2)] = MacroRef("m")
    report, image = check_profile(p, share=codec.SHARE_NEVER)
    assert image is None and report.errors[0].message == (
        "26412 bytes of macro data (13206 with shared macros), at most 16326 (the largest tried on the keyboard)")
    report, image = check_profile(p)  # shared: one copy
    assert len(image.data) == 13206 and "not_readable" in report.warnings
    for n in range(3, 6):
        p.keys[TKey(n)] = MacroRef("m")
    report, image = check_profile(p, share=codec.SHARE_NEVER)  # x 5 keys: above the index
    assert image is None and "65535" in report.errors[0].message


def test_shared_only_with_the_same_bytes():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a b"))
    p.keys[TKey(1)] = MacroRef("m")
    p.keys[TKey(2)] = MacroRef("m", "hold")    # count 1 in the data, like once: shared
    p.keys[TKey(3)] = MacroRef("m", 3)         # 86 00 03: its own copy
    p.keys[TKey(4)] = SingleKey(0x04)
    p.keys[TKey(5)] = SingleKey(0x04)          # only macros are shared
    image, _ = codec.build_image(p, 1, share=codec.SHARE_ALWAYS)
    _, e = tb.decode_index(image.index)
    assert e[0] == e[1] and e[2].offset != e[0].offset and e[3].offset != e[4].offset
    back = codec.decode_image(image, "x", slot=1)
    assert {back.keys[TKey(n)].name for n in (1, 2, 3)} == {"t1"} and back.keys[TKey(3)].repeat == 3


def test_truncated_macros_are_not_merged():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a " * 700))
    p.keys[TKey(1)] = MacroRef("m")
    p.keys[TKey(2)] = MacroRef("m", 2)
    image, _ = codec.build_image(p, 1)  # 2 x 4206 bytes, not shared (the counts differ)
    back = codec.decode_image(image.as_read(1), "x", slot=1)  # data not readable
    assert set(back.macros) == {"t1", "t2"} and all(m.truncated for m in back.macros.values())


def test_usage_warnings():
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a 0x85 power"))
    p.keys[TKey(1)] = MacroRef("m")
    report, image = check_profile(p)
    assert set(report.warnings) == {"game_mode_stop", "types_nothing"}


def test_long_delay_uses_the_high_byte():
    # 87 01 00 played 12.8 s on the keyboard (device test 2026-10-24)
    assert codec.macro_bytes(parse_events("a 13s b")) == h("84 04 01 84 04 00 87 01 04 84 05 01 84 05 00 86 00 01 87 00 01")
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a 3276750ms"))
    p.keys[TKey(1)] = MacroRef("m")
    assert not check_profile(p)[0].errors
