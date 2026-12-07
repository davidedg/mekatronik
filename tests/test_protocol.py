"""protocol/ against the examples published in the protocol docs (mekatronik-protocol)."""
import pytest

from mekatronik.protocol import notifications as nt
from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb


def h(text):
    return bytes.fromhex(text.replace("|", " "))


def entries(**used):
    """20 index entries, nothing assigned except used = {"T1": (function, data), ...}."""
    out = [(tb.FUNC_NONE, b"")] * tb.ENTRIES
    for name, value in used.items():
        out[int(name[1:]) - 1] = value
    return out


# formats/macro-data.md, examples
A_THEN_B = h("84 04 01 87 00 03 84 04 00 87 00 26 84 05 01 87 00 01 84 05 00 86 00 01 87 00 01")
ONE_TWO_3_TIMES = h("84 1e 01 87 00 01 84 1e 00 87 00 14 84 1f 01 87 00 01 84 1f 00 87 00 00 86 00 03 87 00 01")
MIX = h("84 1e 01 87 00 09 84 20 01 87 00 02 84 20 00 87 00 02 84 1e 00 87 00 00"
        "84 e0 01 87 00 01 84 06 01 87 00 01 84 06 00 87 00 01 84 e0 00 87 00 00"
        "84 4b 01 87 00 01 84 4b 00 87 00 00 86 00 01 87 00 01")


def build(events, count):
    out = bytearray()
    for kind, value in events:
        out += tb.key_event(value, kind == "+") if kind in "+-" else tb.delay_event(value)
    return bytes(out + tb.end_event(count) + tb.delay_event(1))


def test_macro_events_a_then_b():
    events = [("+", 0x04), ("d", 3), ("-", 0x04), ("d", 0x26), ("+", 0x05), ("d", 1), ("-", 0x05)]
    assert build(events, 1) == A_THEN_B


def test_macro_events_count():
    events = [("+", 0x1E), ("d", 1), ("-", 0x1E), ("d", 0x14), ("+", 0x1F), ("d", 1), ("-", 0x1F), ("d", 0)]
    assert build(events, 3) == ONE_TWO_3_TIMES


def test_iter_events():
    ev = list(tb.iter_events(MIX))
    assert ev[0] == (0x84, 0x1E, 0x01) and ev[1] == (0x87, 0x00, 0x09)
    assert ev[-2:] == [(0x86, 0x00, 0x01), (0x87, 0x00, 0x01)]
    assert len(ev) == len(MIX) // 3


def test_event_limits():
    with pytest.raises(ValueError):
        tb.end_event(0)
    with pytest.raises(ValueError):
        tb.end_event(256)
    with pytest.raises(ValueError):
        tb.delay_event(0x10000)
    assert tb.delay_event(0x100) == h("87 01 00")


def test_launch_and_single_key_data():
    assert tb.launch_data(2) == h("03 fd")      # T3
    assert tb.launch_data(12) == h("0d fd")     # T13
    assert tb.single_key_data(0x1B)[0] == 0x1B  # T8 types X


def test_index_profile1_example():
    # formats/macro-index.md: macro on T1 (27), T2 (30), launch on T3, macro on T13 (27)
    index, data = tb.encode_index(entries(
        T1=(tb.FUNC_MACRO, bytes(27)), T2=(tb.FUNC_MACRO, bytes(30)),
        T3=(tb.FUNC_LAUNCH, tb.launch_data(2)), T13=(tb.FUNC_MACRO, bytes(27))))
    assert index == h("14 00 69 00 56 | 20 00 00 00 1b | 20 00 1b 00 1e | 11 00 39 00 02"
                      + " 00 00 00 00 00" * 9 + "| 20 00 3b 00 1b" + " 00 00 00 00 00" * 7)
    assert len(data) == 0x56


def test_index_profile3_example():
    # single key on T8, launch on T13
    index, data = tb.encode_index(entries(
        T8=(tb.FUNC_SINGLE_KEY, tb.single_key_data(0x1B)), T13=(tb.FUNC_LAUNCH, tb.launch_data(12))))
    assert index == h("14 00 69 00 05" + " 00 00 00 00 00" * 7 + "| 10 00 00 00 03"
                      + " 00 00 00 00 00" * 4 + "| 11 00 03 00 02" + " 00 00 00 00 00" * 7)
    assert data == h("1b 00 00 0d fd")


def test_index_shared_data():
    # a macro with the same bytes as an earlier one points at its data (formats/macro-index.md)
    m = (tb.FUNC_MACRO, bytes(27))
    index, data = tb.encode_index(entries(T1=m, T2=(tb.FUNC_MACRO, bytes(30)), T3=m, T13=m), share=True)
    assert index == h("14 00 69 00 39 | 20 00 00 00 1b | 20 00 1b 00 1e | 20 00 00 00 1b"
                      + " 00 00 00 00 00" * 9 + "| 20 00 00 00 1b" + " 00 00 00 00 00" * 7)
    assert len(data) == 0x39
    assert tb.encode_index(entries(T1=m, T3=m))[1] == bytes(54)


def test_index_empty_and_decode():
    index, data = tb.encode_index(entries())
    assert index == h("14 00 69 00 00") + bytes(100) and data == b""
    total, ents = tb.decode_index(index)
    assert total == 0 and all(e == tb.IndexEntry(0, 0, 0) for e in ents)


def test_index_erased():
    erased = b"\xff" * tb.INDEX_SIZE
    assert tb.is_erased(erased)
    with pytest.raises(ValueError):
        tb.decode_index(erased)


def test_index_rejects_data_without_function():
    with pytest.raises(ValueError):
        tb.encode_index(entries(T1=(tb.FUNC_NONE, b"\x00")))


def test_keymap_examples():
    # formats/key-map.md
    pairs = [(i, 0) for i in range(12)] + [(0, 0)] * 8
    assert tb.encode_keymap(pairs) == h("14 | 00 00 01 00 02 00 03 00 04 00 05 00 06 00 07 00 08 00 09 00 0a 00 0b 00"
                                         + " 00 00" * 8) + bytes(22)
    pairs = [(0, 1), (1, 1), (2, 1), (3, 2), (4, 3), (5, 1), (6, 1), (7, 0), (8, 0), (9, 0), (10, 0), (11, 0),
             (0xD8, 1)] + [(0, 0)] * 7
    written = tb.encode_keymap(pairs)
    assert written == h("14 | 00 01 01 01 02 01 03 02 04 03 05 01 06 01 07 00 08 00 09 00 0a 00 0b 00"
                        "| d8 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00") + bytes(22)
    assert tb.decode_keymap(written) == pairs
    assert tb.decode_keymap(written[1:41]) == pairs   # the 40 bytes of `17`


def test_iss_examples():
    # host-to-device/1a/1a.md
    assert tb.encode_iss(0xE1, 0) == 0x00E1
    assert tb.encode_iss(0xE1, 0xE0) == 0xE0E1
    assert tb.encode_iss(0xE1, 0xE2) == 0xE2E1
    assert tb.decode_iss(0xE2E1) == (0xE1, 0xE2)


def test_default_matrix():
    m = tb.DEFAULT_MATRIX
    assert len(m) == tb.MATRIX_SIZE and m[0x90:] == bytes(16)
    assert (m[0x5A], m[0x5B], m[0x02], m[0x1E], m[0x23]) == (0x45, 0x47, 0xCC, 0xD7, 0xF1)
    assert sorted(m[p] for p in range(0x90) if tb.T_CODE <= m[p] < tb.SLOT_CODE) == list(range(0xCC, 0xD8))
    assert tb.is_dedicated_code(0xB4) and tb.is_dedicated_code(0xF2) and not tb.is_dedicated_code(0xE0)


def test_data_blocks():
    data = bytes(5724)
    assert [(o, len(b)) for o, b in tb.data_blocks(data)] == [(0, 4096), (4096, 1628)]
    assert tb.data_blocks(b"") == []


def test_device_image_sizes():
    tb.DeviceImage(tb.DEFAULT_MATRIX, bytes(tb.INDEX_SIZE))
    with pytest.raises(ValueError):
        tb.DeviceImage(tb.DEFAULT_MATRIX[:144], bytes(tb.INDEX_SIZE))


def test_firmware():
    assert rq.firmware_version(h("52 53 30 03 01 35 38 00 c0 00 00 64 00 a0 01 00")) == "1.35"
    assert rq.firmware_version(h("52 53 30 03 01 36 38 00")) is None


def test_notifications():
    # device-to-host/81, 82
    assert nt.parse_boot_report(h("00 00 f3 00 00 00 00 00")) == nt.Notification("profile", 3)
    assert not nt.parse_boot_report(h("00 00 f3 00 00 00 00 00")).instant_shift
    iss = nt.parse_boot_report(h("01 00 f3 00 00 00 00 00"))  # left Ctrl held: Instant Shift (Normal mode)
    assert iss == nt.Notification("profile", 3, 0x01) and iss.instant_shift
    assert not nt.parse_boot_report(h("10 00 f3 00 00 00 00 00")).instant_shift  # right Ctrl: not an ISS key
    assert nt.parse_boot_report(h("00 00 f8 00 00 00 00 00")) == nt.Notification("mode", "game")
    assert nt.parse_boot_report(h("00 00 f9 00 00 00 00 00")) == nt.Notification("mode", "normal")
    assert nt.parse_boot_report(h("00 00 fe 00 00 00 00 00")) == nt.Notification("backlight", 4)
    assert nt.parse_boot_report(h("00 00 45 00 00 00 00 00")) is None
    assert nt.parse_boot_report(h("08 00 00 00 00 00 00 00")) is None
    assert nt.parse_consumer_report(h("fd 03 00 00")) == nt.Notification("launch", 3)
    assert nt.parse_consumer_report(h("fd 43 00 00")) == nt.Notification("launch", 3, slot=2)   # written by us
    assert nt.parse_consumer_report(h("e2 00 00 00")) is None
    assert nt.parse_consumer_report(h("00 00 00 00")) is None


# the Light Option rows of the `31` page (Windows); a zone that is off is sent here with wValue 0000,
# where Windows sends 0100 when Pulse is chosen (both seen working in test 5)
LIGHT_ROWS = [
    ((0, 0, 0, "off"), "0000 0000, 0000 0001, 0000 0002, 0000 0083"),
    ((1, 1, 1, "off"), "0001 0000, 0001 0001, 0001 0002, 0000 0083"),
    ((2, 2, 2, "off"), "0002 0000, 0002 0001, 0002 0002, 0000 0083"),
    ((3, 3, 3, "off"), "0003 0000, 0003 0001, 0003 0002, 0000 0083"),
    (("pulse", "pulse", "pulse", "off"), "0104 0000, 0104 0001, 0104 0002, 0000 0083"),
    (("pulse", "pulse", "pulse", "pulse"), "0104 0000, 0104 0001, 0104 0002, 0104 0003"),
    (("off", "pulse", "off", "off"), "0000 0080, 0104 0001, 0000 0082, 0000 0083"),  # Windows 0100 0080, 0100 0082
    (("pulse", "off", "off", "off"), "0104 0000, 0000 0081, 0000 0082, 0000 0083"),  # Windows 0100 0081, 0100 0082
]


@pytest.mark.parametrize("zones, sent", LIGHT_ROWS)
def test_light_requests(zones, sent):
    requests = rq.light_requests(zones)
    assert ", ".join(f"{v:04x} {i:04x}" for v, i in requests) == sent
    assert all(rq.is_light_request(v, i) for v, i in requests)


@pytest.mark.parametrize("zones", [(3, 3, 3, 3), (3, 3, 3, 0), (4, 3, 3, "off"), (-1, 3, 3, "off"),
                                   ("dim", 3, 3, "off"), (True, 3, 3, "off"), (3, 3, 3)])
def test_light_requests_refused(zones):
    # the logo takes only pulse or off: a level left it dark in test 5
    with pytest.raises(ValueError):
        rq.light_requests(zones)


@pytest.mark.parametrize("wvalue, windex", [(0x0003, 3), (0x0100, 0x80), (0x0004, 0), (0x0104, 4), (0x0001, 0x84),
                                            (0x0000, 0x40)])
def test_light_forms_not_sent(wvalue, windex):
    assert not rq.is_light_request(wvalue, windex)


def test_status_levels():
    assert rq.status_levels(("off", 0, "pulse", "pulse")) == (0, 0, 4)
