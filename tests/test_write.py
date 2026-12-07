"""Writing the keyboard (with the fake keyboard): the requests of a profile write and the waits after
them, what is sent again after an error and what is not, and the verification."""
import errno

import pytest

from mekatronik.model.codec import build_image
from mekatronik.model.events import parse_events
from mekatronik.model.keys import TKey
from mekatronik.model.profile import Macro, MacroRef, Profile
from mekatronik.protocol import requests as rq
from mekatronik.transport import Busy, DeviceError, NotAnswering
from mekatronik.transport import direct
from mekatronik.transport.direct import Keyboard

from fake_keyboard import Clock, FakeKeyboard
from test_transport import A2, EMPTY, LONG, image_of

POLL = (0x15, 0, 0, 1)


def tables(image):
    return image.matrix, image.index, image.data, image.keymap


def opened(fake):
    clock = Clock()
    keyboard = Keyboard(fake, sleep=clock.sleep, clock=clock)
    keyboard.open()
    fake.requests.clear()
    return keyboard, clock


def writes(fake):
    return [r[0] for r in fake.requests if r != POLL]


def test_write_sequence():
    # a fixed wait after each table, then `15` until it answers; after 14 and 1a only a short pause
    fake = FakeKeyboard({3: image_of(EMPTY)}, active=3)
    keyboard, clock = opened(fake)
    keyboard.write_slot(1, image_of(A2), active_after=3)
    assert fake.requests == [(0x18, 0, 1, 160), POLL, (0x10, 0, 1, 105), POLL, (0x12, 0, 1, 86), POLL,
                             (0x16, 0, 1, 63), POLL, (0x14, 1, 0, 0), (0x1a, 0xE0E1, 0, 0), (0x14, 3, 0, 0)]
    assert clock.sleeps == [0.06, 0.06, 0.15, 0.06, 0.05, 0.05, 0.05]
    assert tables(fake.slots[1]) == tables(image_of(A2)) and fake.iss == {1: 0xE0E1} and fake.active == 3
    assert keyboard.verify_slot(1, image_of(A2)) == []


def test_empty_profile_has_no_data_write():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    empty, _ = build_image(Profile("empty"), 1)
    keyboard.write_slot(1, empty, active_after=1)
    assert writes(fake) == [0x18, 0x10, 0x16, 0x14, 0x1a]
    assert tables(fake.slots[1]) == tables(empty) and fake.iss == {1: 0}
    assert keyboard.verify_slot(1, empty) == []


def test_busy_keyboard_is_asked_again():
    # seen: ~50 ms after 18/10/16, up to 260 ms after a 4096-byte block
    fake = FakeKeyboard({1: image_of(A2)})
    fake.busy = {0x18: [1], 0x12: [3, 2]}
    keyboard, clock = opened(fake)
    keyboard.write_slot(2, image_of(LONG), active_after=1)
    assert clock.sleeps == [0.06, 0.025, 0.06, 0.15, 0.05, 0.05, 0.05, 0.15, 0.05, 0.05, 0.06, 0.05, 0.05, 0.05]
    assert writes(fake) == [0x18, 0x10, 0x12, 0x12, 0x16, 0x14, 0x1a, 0x14]
    assert keyboard.verify_slot(2, image_of(LONG)) == []


@pytest.mark.parametrize("failure", [errno.EIO, errno.ETIMEDOUT, "empty"])
def test_failed_poll_means_busy(failure):
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, clock = opened(fake)
    fake.failures = [None, failure]  # 18, then its first `15`
    keyboard.write_slot(1, image_of(A2), active_after=1)
    assert clock.sleeps[:2] == [0.06, 0.025] and tables(fake.slots[1]) == tables(image_of(A2))


def test_long_write_then_reads():
    # the data of a long profile is written in blocks and never read; a shorter one still is (seen)
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, clock = opened(fake)
    keyboard.write_slot(2, image_of(LONG), active_after=1)
    assert [r for r in fake.requests if r[0] == 0x12] == [(0x12, 0, 2, 4096), (0x12, 0x1000, 2, 1628)]
    assert keyboard.verify_slot(2, image_of(LONG)) == []
    assert all(r[0] != 0x13 for r in fake.requests)
    assert keyboard.read_slot(1).image.data == image_of(A2).data
    assert fake.requests[-2][:3] == (0x13, 0, 1)


def test_instant_protocol_error_is_sent_again():
    # after the fixed wait and once `15` answers
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, clock = opened(fake)
    fake.failures = [errno.EIO, None, None, None, errno.EIO]  # 18, `15`, 18 again, its `15`, then 10
    keyboard.write_slot(1, image_of(A2), active_after=1)
    assert fake.requests[:5] == [(0x18, 0, 1, 160), POLL, (0x18, 0, 1, 160), POLL, (0x10, 0, 1, 105)]
    assert writes(fake)[:5] == [0x18, 0x18, 0x10, 0x10, 0x12]
    assert clock.sleeps[:4] == [0.06, 0.06, 0.06, 0.06]
    assert tables(fake.slots[1]) == tables(image_of(A2))


def test_instant_protocol_error_then_busy():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, clock = opened(fake)
    lines = []
    keyboard.log = lines.append
    fake.failures = [None, None, errno.EIO, errno.EPIPE, errno.EPIPE]  # 18, `15`, 10, then two `15` refused
    keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake)[:4] == [0x18, 0x10, 0x10, 0x12] and clock.sleeps[1:5] == [0.06, 0.25, 0.25, 0.06]
    assert any(line.endswith("protocol error at once; then 15: EPIPE x2, answered in 0 ms; sent again")
               for line in lines)
    assert tables(fake.slots[1]) == tables(image_of(A2))


def test_instant_protocol_error_then_silent():
    # a keyboard that does not answer after an instant error gets no data
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    fake.failures = [None, None, None, None, errno.EIO] + [errno.EPIPE] * 50  # 18, `15`, 10, `15`, then 12
    with pytest.raises(NotAnswering, match="request 12 failed at once .* did not answer for 10 s"):
        keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake) == [0x18, 0x10, 0x12]
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.select(1)


def test_too_long_busy_writes_the_slot_again():
    fake = FakeKeyboard({1: image_of(A2)})
    fake.busy = {0x12: [60]}  # 2.5 s of refused polls, then more until it answers
    keyboard, _ = opened(fake)
    retries = []
    keyboard.write_slot(1, image_of(A2), active_after=1, on_retry=retries.append)
    assert retries == ["the keyboard was still busy 2.5 s after request 12: written again (1 of 2)"]
    assert writes(fake) == [0x18, 0x10, 0x12, 0x18, 0x10, 0x12, 0x16, 0x14, 0x1a]
    assert tables(fake.slots[1]) == tables(image_of(A2)) and keyboard.verify_slot(1, image_of(A2)) == []


def test_refused_write_writes_the_slot_again():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    fake.failures = [None, None, errno.EPIPE]  # 18, its `15`, then 10
    retries = []
    keyboard.write_slot(1, image_of(A2), active_after=1, on_retry=retries.append)
    assert retries == ["request 10 refused (stall): written again (1 of 2)"]
    assert writes(fake) == [0x18, 0x10, 0x18, 0x10, 0x12, 0x16, 0x14, 0x1a]
    assert tables(fake.slots[1]) == tables(image_of(A2))


def test_always_busy_gives_up():
    fake = FakeKeyboard({1: image_of(A2)})
    fake.busy = {0x12: [60, 60, 60]}
    keyboard, _ = opened(fake)
    with pytest.raises(Busy, match="also after writing the slot 3 times"):
        keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake).count(0x18) == 3
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.select(1)


def test_busy_then_silent():
    fake = FakeKeyboard({1: image_of(A2)})
    fake.busy = {0x12: [1000]}  # refuses for longer than RECOVER_S
    keyboard, _ = opened(fake)
    with pytest.raises(NotAnswering, match="no answer for 10 s"):
        keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake).count(0x18) == 1


@pytest.mark.parametrize("failure", [(errno.EIO, 0.02), errno.ETIMEDOUT])
def test_write_failures_stop(failure):
    # a late protocol error may come after part of the data was stored; a timeout is how a hung
    # keyboard answers: nothing more is sent but `15`
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    fake.failures = [None, None, None, None, failure]  # 18, `15`, 10, `15`, then 12
    with pytest.raises(DeviceError, match="request 12 failed"):
        keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake) == [0x18, 0x10, 0x12]
    assert keyboard.answers() and fake.requests[-1] == POLL
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.select(1)


def test_no_access_is_not_retried(monkeypatch):
    monkeypatch.setattr(direct, "WINDOWS", False)
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    fake.failures = [errno.EACCES]
    with pytest.raises(DeviceError, match="no access"):
        keyboard.write_slot(1, image_of(A2), active_after=1)
    assert writes(fake) == [0x18]


def test_too_much_data_is_not_sent():
    fake = FakeKeyboard({1: image_of(A2)})
    keyboard, _ = opened(fake)
    p = Profile("x")
    p.macros["m"] = Macro(parse_events("a " * 2720 + "50ms"))  # 16329 bytes
    p.keys[TKey(1)] = MacroRef("m")
    image, _ = build_image(p, 1)
    with pytest.raises(ValueError, match="16329 bytes of macro data, at most 16326"):
        keyboard.write_slot(1, image, active_after=1)
    assert fake.requests == []


def test_only_known_writes_are_sent():
    fake = FakeKeyboard()
    keyboard, clock = opened(fake)
    with pytest.raises(ValueError):
        keyboard._write(rq.SET_MODE, 0x10, 0)  # the bootloader mode
    with pytest.raises(ValueError):
        keyboard._write(0x03, 0, 0)
    assert fake.requests == []
    keyboard.set_mode(rq.MODE_GAME)
    keyboard.select(2)
    assert fake.mode == rq.MODE_GAME and fake.active == 2
    assert POLL not in fake.requests and clock.sleeps == [0.05, 0.05]  # never `15` at once after 02, 14


def test_verify_finds_differences():
    fake = FakeKeyboard()
    keyboard, _ = opened(fake)
    keyboard.write_slot(1, image_of(A2), active_after=1)
    fake.slots[1] = image_of(EMPTY)
    assert keyboard.verify_slot(1, image_of(A2)) == ["index", "matrix", "keymap", "data"]


LIGHTS = (1, "pulse", "off", "off")
LIGHT_REQUESTS = [(0x31, 0x0001, 0, 0), (0x31, 0x0104, 1, 0), (0x31, 0x0000, 0x82, 0), (0x31, 0x0000, 0x83, 0)]


def test_lights():
    # the four `31` in zone order, each followed by the Windows gap, no `15`; `04` reads the zones back
    fake = FakeKeyboard()
    keyboard, clock = opened(fake)
    keyboard.set_lights(LIGHTS)
    assert fake.requests == LIGHT_REQUESTS and clock.sleeps == [0.07] * 4
    assert fake.status[4:7] == bytes([1, 4, 0]) and fake.logo == "off"
    assert keyboard.verify_lights(LIGHTS) == []
    assert keyboard.verify_lights((1, "pulse", 3, "off")) == ["keypad"]


def test_lights_gap():
    fake = FakeKeyboard()
    keyboard, clock = opened(fake)
    keyboard.set_lights(LIGHTS, gap=0)
    assert fake.requests == LIGHT_REQUESTS and clock.sleeps == [0] * 4


def test_lights_instant_protocol_error_is_sent_again():
    fake = FakeKeyboard()
    keyboard, clock = opened(fake)
    fake.failures = [None, errno.EIO]  # the second `31`, then `15` answers
    keyboard.set_lights(LIGHTS)
    assert fake.requests == LIGHT_REQUESTS[:2] + [POLL] + LIGHT_REQUESTS[1:]
    assert clock.sleeps == [0.07] * 5  # also before the `15`: nothing inside the busy time after a `31`


def test_lights_refused_are_sent_again():
    fake = FakeKeyboard()
    keyboard, _ = opened(fake)
    fake.failures = [None, None, errno.EPIPE]
    retries = []
    keyboard.set_lights(LIGHTS, on_retry=retries.append)
    assert retries == ["request 31 refused (stall): lights sent again (1 of 2)"]
    assert writes(fake) == [0x31] * 7 and keyboard.verify_lights(LIGHTS) == []


def test_slow_light_is_not_applied(monkeypatch):
    # test 6: a `31` sent while the keyboard is busy completed 5 s later, without error and not applied
    monkeypatch.setattr(direct, "LIGHT_LOST_MS", 5)
    fake = FakeKeyboard()
    keyboard, _ = opened(fake)
    fake.failures = [None, ("lost", 0.02)]
    retries = []
    keyboard.set_lights(LIGHTS, on_retry=retries.append)
    assert retries == ["request 31 took 0.0 s: not applied: lights sent again (1 of 2)"]
    assert writes(fake) == [0x31] * 6 and keyboard.verify_lights(LIGHTS) == []


def test_nothing_inside_the_busy_time_after_a_light():
    # test 6b: a `15` sent at once after a `31` stalled the keyboard for seconds; every request after a
    # `31` comes after LIGHT_GAP, also the `15` after a refused one
    fake = FakeKeyboard()
    keyboard, clock = opened(fake)
    fake.failures = [None, errno.EPIPE]
    fake.clock = clock
    keyboard.set_lights(LIGHTS)
    keyboard.verify_lights(LIGHTS)
    assert writes(fake) == [0x31, 0x31, 0x31, 0x31, 0x31, 0x31, 0x04]
    for (request, at), then in zip(zip(fake.requests, fake.times), fake.times[1:]):
        if request[0] == 0x31:
            assert then - at >= 0.07


def test_lights_failure_stops():
    fake = FakeKeyboard()
    keyboard, _ = opened(fake)
    fake.failures = [None, errno.ETIMEDOUT]
    with pytest.raises(DeviceError, match="request 31 failed"):
        keyboard.set_lights(LIGHTS)
    assert writes(fake) == [0x31, 0x31]
    with pytest.raises(DeviceError, match="not sent"):
        keyboard.set_lights(LIGHTS)


def test_only_known_lights_are_sent():
    fake = FakeKeyboard()
    keyboard, _ = opened(fake)
    with pytest.raises(ValueError):
        keyboard.set_lights((3, 3, 3, 3))  # a level on the logo
    with pytest.raises(ValueError):
        keyboard._write(rq.SET_LIGHT, 0x0100, 0x80)  # Windows' off form with Pulse: not ours
    assert fake.requests == []
