"""Operations shared by the CLI, the GUI and the agent (control/)."""
import pytest

from fake_keyboard import Clock, FakeKeyboard
from mekatronik.control import lights as control
from mekatronik.control import slots, write
from mekatronik.model.events import parse_events
from mekatronik.model.keys import TKey
from mekatronik.model.profile import Macro, MacroRef, Profile
from mekatronik.model.validate import Report
from mekatronik.storage import paths, state
from mekatronik.storage.profiles import dump_profile, load_profile
from mekatronik.transport import DeviceError, NotAuthorized, direct


@pytest.fixture
def keyboard(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    clock = Clock()
    keyboard = direct.Keyboard(FakeKeyboard(), sleep=clock.sleep, clock=clock)
    keyboard.open()
    return keyboard


def sent(keyboard):
    return [(r[1], r[2]) for r in keyboard.dev.requests if r[0] == 0x31]


def test_restore_nothing_kept(keyboard):
    assert control.restore(keyboard) is None and sent(keyboard) == []


def test_restore(keyboard):
    control.send_lights(keyboard, (1, "off", "pulse", "off"), "light")
    keyboard.dev.requests.clear()
    assert control.restore(keyboard) == (1, "off", "pulse", "off")
    assert sent(keyboard) == [(1, 0), (0, 0x81), (0x104, 2), (0, 0x83)]
    assert state.lights(keyboard.port)["source"] == "light"


def test_adopt_backlight(keyboard):
    assert control.adopt_backlight(keyboard) is None  # nothing kept: nothing recorded
    assert state.lights(keyboard.port) is None
    control.send_lights(keyboard, (1, "off", 1, "off"), "set home")
    keyboard.dev.status[1], keyboard.dev.status[4:7] = 2, b"\x02\x00\x02"  # the key, level 2
    assert control.adopt_backlight(keyboard) == (2, "off", 2, "off")
    assert state.lights(keyboard.port)["source"] == "backlight key"
    keyboard.dev.status[4:7] = b"\x03\x03\x03"  # not the key's pattern: kept lights stay
    assert control.adopt_backlight(keyboard) is None
    assert state.lights(keyboard.port)["lights"] == (2, "off", 2, "off")
    assert sent(keyboard) == [(1, 0), (0, 0x81), (1, 2), (0, 0x83)]  # adopting sends nothing


def test_restore_sends_the_lights_kept_meanwhile(keyboard, monkeypatch):
    # the GUI keeps other lights while the agent sends the old ones: the agent sends theirs too
    control.send_lights(keyboard, (1, 1, 1, "off"), "light")
    real = keyboard.set_lights
    calls = []

    def set_lights(zones, **kwargs):
        calls.append(zones)
        real(zones, **kwargs)
        if len(calls) == 1:
            state.record_lights(keyboard.port, (2, "off", 2, "pulse"), "light")
    monkeypatch.setattr(keyboard, "set_lights", set_lights)
    assert control.restore(keyboard) == (2, "off", 2, "pulse")
    assert calls == [(1, 1, 1, "off"), (2, "off", 2, "pulse")]
    assert state.lights(keyboard.port)["lights"] == (2, "off", 2, "pulse")


def test_adoption_keeps_the_lights_kept_meanwhile(keyboard, monkeypatch):
    control.send_lights(keyboard, (1, "off", 1, "off"), "light")
    keyboard.dev.status[1], keyboard.dev.status[4:7] = 2, b"\x02\x00\x02"  # the backlight key, level 2
    real = keyboard.status

    def status():
        result = real()
        state.record_lights(keyboard.port, (3, 3, 3, "off"), "light")   # the GUI, between read and record
        return result
    monkeypatch.setattr(keyboard, "status", status)
    assert control.adopt_backlight(keyboard) is None
    assert state.lights(keyboard.port)["lights"] == (3, 3, 3, "off")


def test_record_lights_only_if(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert state.record_lights("1-1", (1, 1, 1, "off"), "light", only_if=None)
    kept = state.lights("1-1")
    assert not state.record_lights("1-1", (2, 2, 2, "off"), "light", only_if=None)   # no longer none kept
    mtime = state.state_path().stat().st_mtime_ns
    assert not state.record_lights("1-1", (2, 2, 2, "off"), "light", only_if={**kept, "source": "x"})
    assert state.state_path().stat().st_mtime_ns == mtime   # nothing written
    assert state.record_lights("1-1", (2, 2, 2, "off"), "backlight key", only_if=kept)
    assert state.lights("1-1")["lights"] == (2, 2, 2, "off")


def written_keyboard(tmp_path, monkeypatch, slots=None):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    clock = Clock()
    keyboard = direct.Keyboard(FakeKeyboard(slots), sleep=clock.sleep, clock=clock)
    keyboard.open()
    return keyboard


def macro_profile(name, events="a b"):
    profile = Profile(name)
    profile.macros["m"] = Macro(parse_events(events))
    profile.keys[TKey(1)] = MacroRef("m")
    return profile


def test_write_slots_and_identify(tmp_path, monkeypatch):
    keyboard = written_keyboard(tmp_path, monkeypatch)
    paths.profiles_dir().mkdir(parents=True)
    file = paths.profiles_dir() / "typing.toml"
    file.write_text(dump_profile(macro_profile("typing")))
    profile, report = load_profile(file)
    checked = [write.check_job(write.Job(1, profile, report, file)), write.check_job(write.empty_job(2))]
    assert all(item.image is not None for item in checked)
    assert list(write.erased_targets(keyboard, checked)) == []
    done = []
    write.write_slots(keyboard, checked, after=1, on_written=lambda job: done.append(job.slot))
    assert done == [1, 2] and state.slot(keyboard.port, 1)["status"] == "ok"
    assert state.slot(keyboard.port, 2)["profile"] == "empty"
    found = slots.candidates()
    content = slots.identify_slot(keyboard.read_slot(1), found)
    assert content.state == slots.READ and [p.name for _, p in content.exact] == ["typing"]
    back = slots.read_profile(keyboard, 1, "back")   # macros read back are named after their key
    assert list(back.keys) == [TKey(1)] and back.macros[back.keys[TKey(1)].name].events == profile.macros["m"].events
    entry = state.slot(keyboard.port, 1)
    assert slots.written(keyboard.read_slot(1), entry) == slots.Written(entry, False, False, True)
    file.write_text(dump_profile(macro_profile("typing", "a c")))   # the file changed since
    assert slots.written(keyboard.read_slot(1), entry).differs
    assert slots.identify_slot(keyboard.read_slot(3), found).state == slots.ERASED
    with pytest.raises(DeviceError, match="never written"):
        slots.read_profile(keyboard, 3, "x")


def test_write_refused_keeps_the_slot_entry(tmp_path, monkeypatch):
    """The service refused the write (password prompt closed): nothing was sent, the slot is as it was."""
    keyboard = written_keyboard(tmp_path, monkeypatch)
    write.write_slots(keyboard, [write.check_job(write.empty_job(1))], after=1)
    before = state.slot(keyboard.port, 1)

    def refused(*args, **kwargs):
        raise NotAuthorized("not authorized (io.github.davidedg.mekatronik.write)")
    monkeypatch.setattr(keyboard, "write_slot", refused)
    with pytest.raises(NotAuthorized, match=r"^not authorized"):
        write.write_slots(keyboard, [write.check_job(write.empty_job(1)), write.check_job(write.empty_job(2))],
                          after=1)
    assert state.slot(keyboard.port, 1) == before and state.slot(keyboard.port, 2) is None


def test_erased_target_of_instant_shift(tmp_path, monkeypatch):
    keyboard = written_keyboard(tmp_path, monkeypatch)
    profile = Profile("shift", iss={0xE1: 2})
    checked = [write.check_job(write.Job(1, profile, Report()))]
    assert list(write.erased_targets(keyboard, checked)) == [(1, 2)]
