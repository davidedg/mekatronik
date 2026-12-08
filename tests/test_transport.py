"""Reading the keyboard (with the fake keyboard): the requests sent, the firmware rules, and
which profile a slot holds."""
import errno
import socket
import sys
from pathlib import Path

import pytest

from mekatronik.model import identify
from mekatronik.model.codec import build_image, decode_image
from mekatronik.model.events import parse_events
from mekatronik.model.keys import TKey
from mekatronik.model.profile import Macro, MacroRef, Profile
from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb
from mekatronik.protocol.notifications import Notification
from mekatronik.storage.profiles import load_profile
from mekatronik.transport import DeviceError, direct, hidraw
from mekatronik.transport.direct import Keyboard, UnsupportedFirmware

from fake_keyboard import FakeKeyboard, Hung
from test_golden import FIXTURES, HERE, captured_image, golden_pairs, load_fixture

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="hidraw: Linux only")

A2 = HERE / "fixtures" / "20261021-075704-apply-a2-gamemode-f14.toml"      # slot 1, 86 bytes
LONG = HERE / "fixtures" / "20261022-000256-longmacro-f16292.toml"        # slot 2, 5724 bytes
EMPTY = HERE / "fixtures" / "20261021-213120-gui-features2-f54548.toml"   # slot 3, empty profile


def image_of(path):
    return captured_image(load_fixture(path))


def opened(fake):
    keyboard = Keyboard(fake)
    keyboard.open()
    return keyboard


def test_read_sequence():
    fake = FakeKeyboard({1: image_of(A2), 2: image_of(LONG)})
    keyboard = opened(fake)
    reads = [keyboard.read_slot(slot) for slot in rq.PROFILES]
    assert fake.requests == [
        (0x20, 0, 0, 16),
        (0x11, 0, 1, 105), (0x19, 0, 1, 160), (0x13, 0, 1, 86), (0x17, 0, 1, 63),
        (0x11, 0, 2, 105), (0x19, 0, 2, 160),                       # 5724 bytes: no data read
        (0x11, 0, 3, 105),                                           # never written: nothing more
    ]
    assert reads[0].image == image_of(A2).as_read(1)
    assert reads[1].image.data == b"" and reads[1].image.keymap is None
    assert reads[2].erased and reads[2].image is None


def test_empty_and_invalid_index_read_no_data():
    garbage = tb.DeviceImage(tb.DEFAULT_MATRIX, bytes(tb.INDEX_SIZE))
    fake = FakeKeyboard({2: image_of(EMPTY), 3: garbage})
    keyboard = opened(fake)
    assert keyboard.read_slot(2).image.data == b""
    assert keyboard.read_slot(3).image is None and not keyboard.read_slot(3).erased
    assert all(r[0] != rq.READ_DATA for r in fake.requests)


def test_unsupported_firmware_gets_nothing_else():
    fake = FakeKeyboard(firmware=bytes.fromhex("52 53 30 03 01 36") + bytes(10))
    keyboard = Keyboard(fake)
    with pytest.raises(UnsupportedFirmware, match="01 36"):
        keyboard.open()
    with pytest.raises(DeviceError):
        keyboard.read_slot(1)
    assert fake.requests == [(0x20, 0, 0, 16)]


def test_nothing_before_the_firmware_check():
    fake = FakeKeyboard({1: image_of(A2)})
    with pytest.raises(DeviceError, match="open first"):
        Keyboard(fake).read_slot(1)
    assert fake.requests == []


def test_nothing_after_a_failure():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard = opened(fake)
    fake.errno = errno.EPIPE
    with pytest.raises(DeviceError, match="unplug"):
        keyboard.read_slot(1)
    fake.errno = None
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.active_profile()
    assert len(fake.requests) == 2


def test_protocol_errors_are_sent_again():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard = opened(fake)
    fake.failures = [errno.EIO, errno.EIO]
    assert keyboard.active_profile() == 1 and len(fake.requests) == 4
    fake.failures = [None, None, errno.EIO]  # 11, 19, then the 13 fails once
    assert keyboard.read_slot(1).image.data == image_of(A2).data
    assert [r[0] for r in fake.requests[4:]] == [0x11, 0x19, 0x13, 0x13, 0x17]
    fake.failures = [errno.EIO] * 5
    with pytest.raises(DeviceError, match="unplug"):
        keyboard.active_profile()
    assert len(fake.requests) == 9 + 5


def test_short_replies_are_sent_again():
    # seen on the Raspberry Pi: a protocol error, then the same request answered with no data
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard = opened(fake)
    fake.failures = [errno.EIO, "empty"]
    assert keyboard.read_index(1) == image_of(A2).index and len(fake.requests) == 4
    fake.failures = ["empty"] * 5
    with pytest.raises(DeviceError, match="0 bytes, expected 105"):
        keyboard.read_index(1)


def test_late_protocol_error_on_13_is_not_sent_again():
    # a `13` cut off in its data is a failed `13`: nothing but `15` afterwards; other reads are sent again
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard = opened(fake)
    fake.failures = [(errno.EIO, 0.02)]
    assert keyboard.active_profile() == 1
    fake.failures = [None, None, (errno.EIO, 0.02)]
    with pytest.raises(DeviceError, match="request 13 failed"):
        keyboard.read_slot(1)
    assert [r[0] for r in fake.requests[1:]] == [0x15, 0x15, 0x11, 0x19, 0x13]
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.active_profile()


@pytest.mark.parametrize("failure", [errno.ETIMEDOUT, errno.EPIPE, errno.EPROTO])
def test_hang_signs_are_not_sent_again(failure):
    # a timeout or a stall is how the hung keyboard answers; pyusb reports a protocol error as EIO
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard = opened(fake)
    fake.failures = [None, None, failure]
    with pytest.raises(DeviceError):
        keyboard.read_slot(1)
    assert [r[0] for r in fake.requests[1:]] == [0x11, 0x19, 0x13]
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.active_profile()


def test_no_access(monkeypatch):
    monkeypatch.setattr(direct, "WINDOWS", False)
    fake = FakeKeyboard()
    fake.errno = errno.EACCES
    with pytest.raises(DeviceError, match="udev rule"):
        Keyboard(fake).open()


def test_no_access_on_windows(monkeypatch):
    """Windows: no WinUSB on interface 1 (another port), or another program has it."""
    monkeypatch.setattr(direct, "WINDOWS", True)
    for code, message in ((errno.ENOENT, "mekatronik driver --repair"), (errno.EACCES, "in use by another program")):
        fake = FakeKeyboard()
        fake.errno = code
        with pytest.raises(DeviceError, match=message):
            Keyboard(fake).open()


def test_status():
    keyboard = opened(FakeKeyboard(active=2))
    assert keyboard.active_profile() == 2
    assert keyboard.status() == rq.Status(3, (3, 3, 3), 2)


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_every_write_reads_back(path):
    fx = load_fixture(path)
    read = opened(FakeKeyboard({fx["slot"]: captured_image(fx)})).read_slot(fx["slot"])
    profile = decode_image(read.image, "x", fx["slot"])
    assert ("data" in profile.unknown) == (len(fx["data"]) > 4096)


def test_long_profile_reads_no_data():
    read = opened(FakeKeyboard({2: image_of(LONG)})).read_slot(2)
    profile = decode_image(read.image, "x", 2)
    assert {"data", "repeat", "iss"} <= profile.unknown
    assert all(m.truncated and m.events == [] for m in profile.macros.values()) and len(profile.macros) == 5


def test_the_fake_hangs_after_a_long_read():
    # the rule the tool must never meet: after a `13` on a profile above 4096 bytes the next one hangs;
    # a partial read of a shorter profile is harmless (experiments B, 2026-10-24)
    fake = FakeKeyboard({1: image_of(A2), 2: image_of(LONG)})
    fake.ctrl_transfer(rq.REQUEST_TYPE_IN, rq.READ_DATA, 0, 1, 10)
    fake.ctrl_transfer(rq.REQUEST_TYPE_IN, rq.READ_DATA, 0, 1, 86)
    fake.ctrl_transfer(rq.REQUEST_TYPE_IN, rq.READ_DATA, 0, 2, 4096)
    with pytest.raises(Hung, match="above 4096"):
        fake.ctrl_transfer(rq.REQUEST_TYPE_IN, rq.READ_DATA, 0, 1, 86)


def test_complete_reads_one_after_the_other():
    # seen on the keyboard (experiment A, 2026-10-24): the same profile read whole twice
    fake = FakeKeyboard({1: image_of(A2), 3: image_of(EMPTY)})
    keyboard = opened(fake)
    for _ in range(2):
        assert keyboard.read_slot(1).image.data == image_of(A2).data


@pytest.mark.parametrize("golden, fixture", golden_pairs(), ids=lambda p: p.stem)
def test_identify_the_written_profile(golden, fixture):
    # the raw Windows bytes, leftovers included, match the profile they stand for
    fx = load_fixture(fixture)
    read = opened(FakeKeyboard({fx["slot"]: captured_image(fx)})).read_slot(fx["slot"])
    profile, _ = load_profile(golden)
    assert identify.compare(read.image, profile, fx["slot"]).exact


def test_identify_takes_both_launch_forms():
    # a slot written with the slot in its launch keys (settings launch_slot_in_key) is the same profile
    profile, _ = load_profile(HERE / "golden" / "20261021-075342-apply-p1-retry-f18.toml")
    for launch_slot in (False, True):
        image = build_image(profile, 2, iss={}, launch_slot=launch_slot)[0]
        assert identify.compare(image.as_read(2), profile, 2).exact


def test_identify_tells_profiles_apart():
    read = opened(FakeKeyboard({1: image_of(A2)})).read_slot(1)
    retry, _ = load_profile(HERE / "golden" / "20261021-075342-apply-p1-retry-f18.toml")  # A2 without F12, remap
    match = identify.compare(read.image, retry, 1)
    assert not match.exact and match.same == 3 and match.total == 5
    # a change in data that cannot be read shows in the index lengths
    long, _ = load_profile(HERE / "golden" / "20261022-000256-longmacro-f16292.toml")
    read = opened(FakeKeyboard({2: image_of(LONG)})).read_slot(2)
    assert identify.compare(read.image, long, 2).exact
    long.macros["euro"] = Macro(long.macros["euro"].events + parse_events("a"))
    assert not identify.compare(read.image, long, 2).exact


def test_identify_shared_and_copied_data():
    # the same profile written by Windows (copies, data not readable) and by us (shared, readable)
    long, _ = load_profile(HERE / "golden" / "20261022-000256-longmacro-f16292.toml")
    shared, _ = build_image(long, 2)
    for image in (image_of(LONG), shared):
        read = opened(FakeKeyboard({2: image})).read_slot(2)
        assert identify.compare(read.image, long, 2).exact
    assert opened(FakeKeyboard({2: shared})).read_slot(2).image.data == shared.data


def test_identify_empty_profile():
    read = opened(FakeKeyboard({3: image_of(EMPTY)})).read_slot(3)
    assert identify.compare(read.image, Profile("empty"), 3).exact
    p = Profile("one")
    p.macros["m"] = Macro(parse_events("a"))
    p.keys[TKey(1)] = MacroRef("m")
    assert identify.compare(read.image, p, 3) == identify.Match(0, 1, False)


@linux_only
def test_hidraw_nodes(tmp_path):
    devices = tmp_path / "devices" / "1-1.3"
    for name, interface in (("hidraw0", "1-1.3:1.0"), ("hidraw1", "1-1.3:1.1"), ("hidraw2", "1-1.3:1.2"),
                            ("hidraw3", "../1-1.4/1-1.4:1.0")):
        node = devices / interface / "0003:060B:5253.0001" / "hidraw" / name
        node.mkdir(parents=True)
        (tmp_path / "class").mkdir(exist_ok=True)
        (tmp_path / "class" / name).symlink_to(node)
    assert hidraw.nodes("1-1.3", tmp_path / "class") == {0: Path("/dev/hidraw0"), 1: Path("/dev/hidraw1")}
    assert hidraw.nodes("1-1", tmp_path / "class") == {}


@linux_only
def test_hidraw_reports_only_notifications():
    pairs = {i: socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET) for i in (0, 1)}
    fds = {pairs[i][0].fileno(): hidraw.PARSERS[i] for i in (0, 1)}
    for i, report in ((0, "00 00 04 00 00 00 00 00"), (0, "00 00 f2 00 00 00 00 00"), (0, "02 00 f3 00 00 00 00 00"),
                      (1, "e9 00 00 00"), (1, "fd 0d 00 00"), (0, "00 00 f8 00 00 00 00 00"), (0, "00 00 fc 00 00 00 00 00")):
        pairs[i][1].send(bytes.fromhex(report))
    got = []
    with pytest.raises(DeviceError, match="gone"):
        for note in hidraw.read_reports(fds):
            got.append(note)
            if len(got) == 5:
                pairs[0][1].close()
    assert sorted(got, key=repr) == sorted([Notification("profile", 2), Notification("profile", 3, 0x02),
                                            Notification("launch", 13), Notification("mode", "game"),
                                            Notification("backlight", 2)], key=repr)
    for a, b in pairs.values():
        a.close()
        b.close()


def test_libusb_of_the_windows_package(tmp_path, monkeypatch):
    """The Windows package brings the libusb DLL alone: found next to Python's files, nowhere else."""
    monkeypatch.setattr(direct, "WINDOWS", True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert direct.bundled_libusb() is None                    # a package without the DLL: the usual search
    (tmp_path / "libusb-1.0.dll").write_bytes(b"")
    assert direct.bundled_libusb() == tmp_path / "libusb-1.0.dll"
    monkeypatch.setattr(direct, "WINDOWS", False)
    assert direct.bundled_libusb() is None
    monkeypatch.setattr(direct, "WINDOWS", True)
    monkeypatch.delattr(sys, "_MEIPASS")
    assert direct.bundled_libusb() is None                    # from a source tree
