"""storage/: profile and set files, paths, the template."""
import sys

import pytest

from mekatronik import layouts
from mekatronik.model import codec
from mekatronik.model.keys import TKey, parse_key
from mekatronik.model.profile import Delay, Launch, MacroRef, Press, Release, SingleKey
from mekatronik.model.validate import check_profile
from mekatronik.storage import files, paths, template
from mekatronik.model.profile import ProfileSet
from mekatronik.storage.profiles import FileError, dump_profile, dump_set, loads_profile, loads_set

from test_model import profile_p1

GAMING = '''\
# a comment
schema = 1
name = "Gaming"

[iss]
leftshift = 2
leftctrl = "prev"

[keys]
T1 = { macro = "ab" }
T2 = { macro = "ab", repeat = 3 }
T3 = { launch = "kate" }
T8 = { key = "x" }
F11 = { launch = "konsole" }

[remap]
scrolllock = "leftctrl"
capslock = "esc"
insert = "None"

[macros.ab]
events = "a 50ms b"
'''


def errors(text):
    return [e.message for e in loads_profile(text, "p.toml")[1].errors]


def test_load_profile():
    p, report = loads_profile(GAMING, "gaming.toml")
    assert not report.errors
    assert p.name == "Gaming" and p.iss == {0xE1: 2, 0xE0: "prev"}
    assert p.keys[TKey(2)] == MacroRef("ab", 3) and p.keys[TKey(8)] == SingleKey(0x1B)
    assert p.keys[parse_key("f11")] == Launch("konsole")
    assert p.remaps == {parse_key("scrolllock"): 0xE0, parse_key("capslock"): 0x29, parse_key("insert"): 0}
    assert p.macros["ab"].events == [Press(4), Release(4), Delay(50), Press(5), Release(5)]
    report, image = check_profile(p, slot=1)
    assert not report.errors and image.iss == 0xE0E1


def test_error_lines():
    text = GAMING.replace('T8 = { key = "x" }', 'F13 = { key = "x" }')
    assert errors(text) == ["p.toml:13: [keys] F13: the keyboard has no key 'F13'"]
    text = GAMING.replace('events = "a 50ms b"', 'events = "a 50ms bb"')
    assert errors(text) == ["p.toml:22: [macros.ab] events: unknown key name 'bb'"]


@pytest.mark.parametrize("change, message", [
    (("schema = 1", "schema = 2"), "need 'schema = 1'"),
    (("schema = 1", "schema = 1\ncolour = 1"), "unknown field 'colour'"),
    (('T1 = { macro = "ab" }', 'T1 = { macro = "ab", key = "a" }'), "need one of"),
    (('T1 = { macro = "ab" }', 'T1 = { macro = "ab", times = 2 }'), "unknown field 'times'"),
    (('T8 = { key = "x" }', 'key_x1 = { key = "x" }'), "unknown key name"),
    (('T8 = { key = "x" }', 't1 = { key = "x" }'), "given twice"),
    (('capslock = "esc"', 'KEY_SCROLLLOCK = "esc"'), "given twice"),
    (('leftctrl = "prev"', 'leftctrl = "up"'), "need a slot"),
    (('events = "a 50ms b"', 'events = "a"\ntext = "x"'), "either 'events' or 'text'"),
    (('events = "a 50ms b"', 'text = "x"'), "needs 'layout'"),
    (('T8 = { key = "x" }', 'T8 = { key = "none" }'), "unknown key name 'none'"),
    (('events = "a 50ms b"', 'events = "a none"'), "unknown key name 'none'"),
])
def test_errors(change, message):
    found = errors(GAMING.replace(*change))
    assert any(message in e for e in found), found


def test_not_toml():
    with pytest.raises(FileError):
        loads_profile("schema = = 1", "bad.toml")


def test_text():
    if not layouts.available():
        pytest.skip("no keyboard layouts on this system (libxkbcommon)")
    text = GAMING.replace('events = "a 50ms b"', 'text = "A<È"\nlayout = "it"')
    p, report = loads_profile(text, "p.toml")
    if report.errors:
        pytest.skip(report.errors[0].message)
    shift, a, iso = 0xE1, 0x04, 0x64
    assert p.macros["ab"].events == [Press(shift), Press(a), Release(a), Release(shift), Press(iso), Release(iso)]
    assert p.macros["ab"].untypeable == "È"
    report, _ = check_profile(p, slot=1)
    assert "untypeable" in report.warnings
    assert 'text = "A<È"' in dump_profile(p)


def test_dump_round_trip():
    p1 = profile_p1()
    p1.remaps[parse_key("insert")] = 0
    image, _ = codec.build_image(p1, 1)
    back = codec.decode_image(image, "from keyboard", slot=1)
    text = dump_profile(back)
    assert "not known" in text and "launch" in text and 'insert = "none"' in text
    again, report = loads_profile(text, "x.toml")
    assert [e.message for e in report.errors] == []
    again.keys[TKey(3)] = Launch("kate")
    assert codec.build_image(again, 1)[0] == image


def test_set():
    pset, report = loads_set('schema = 1\nname = "home"\n[slots]\n1 = "work"\n2 = "gaming.toml"\n'
                             '[iss]\n1 = { leftshift = 2, leftctrl = "none" }\n', "home.toml")
    assert not report.errors
    assert pset.slots == {1: "work", 2: "gaming.toml"}
    assert pset.iss == {1: {0xE1: 2, 0xE0: "none"}}            # slot 2: as in its profile
    _, report = loads_set('schema = 1\n[slots]\n4 = "x"\n[iss]\n1 = { leftshift = "next" }\n', "s.toml")
    assert len(report.errors) == 2


def test_set_iss_over_the_profiles():
    """A set changes the Instant Shift of a slot modifier by modifier: "none" turns one off, the ones it
    does not give stay as in the profile."""
    from mekatronik.model.profile import merged_iss
    own = {0xE1: "next", 0xE0: 3}
    assert merged_iss(own, None) is None and merged_iss(own, {}) is None
    assert merged_iss(own, {0xE1: 1, 0xE2: 2}) == {0xE1: 1, 0xE0: 3, 0xE2: 2}
    assert merged_iss(own, {0xE0: "none"}) == {0xE1: "next"}
    _, report = loads_set('schema = 1\n[slots]\n1 = "a"\n[iss]\n1 = { leftshift = "next" }\n', "s.toml")
    assert "a slot 1-3 or 'none'" in report.errors[0].message


def test_set_lights():
    text = 'schema = 1\n[slots]\n1 = "a"\n[lights]\nlogo = "off"\nkeys = 2\narrows = "pulse"\n'
    pset, report = loads_set(text, "s.toml")
    assert not report.errors and pset.lights == {0: 2, 1: "pulse", 2: 2, 3: "off"}
    assert loads_set('schema = 1\n[slots]\n1 = "a"\n', "s.toml")[0].lights is None
    text = 'schema = 1\n[slots]\n1 = "a"\n[lights]\nwasd = "3"\nlogo = 3\nnumpad = 1\nkeypad = true\n'
    pset, report = loads_set(text, "s.toml")
    assert [e.message for e in report.errors] == [
        "s.toml:6: [lights] logo: 3, need pulse or off",
        "s.toml:7: [lights] numpad: no such light zone; known: wasd, arrows, keypad, logo, keys",
        "s.toml:8: [lights] keypad: True, need off, 0-3 or pulse"]
    assert pset.lights == {}
    assert loads_set('schema = 1\nlights = 3\n', "s.toml")[1].errors


def test_set_lights_round_trip():
    pset = ProfileSet("home", {1: "a"}, lights={0: 3, 1: "pulse", 2: "off", 3: "off"})
    text = dump_set(pset)
    assert '[lights]\nwasd = 3\narrows = "pulse"\nkeypad = "off"\nlogo = "off"\n' in text
    assert loads_set(text)[0] == pset


def test_state_lights(tmp_path, monkeypatch):
    from mekatronik.storage import state
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert state.lights("1-1.3") is None
    state.record("1-1.3", 2, "ok", profile="p")
    state.record_lights("1-1.3", (3, "pulse", "off", "off"), "light")
    state.record("1-1.3", 1, "ok", profile="q")
    kept = state.lights("1-1.3")
    assert kept["lights"] == (3, "pulse", "off", "off") and kept["source"] == "light" and kept["time"]
    assert state.slot("1-1.3", 2)["profile"] == "p" and state.lights("1-2") is None
    state.record_lights("1-1.3", (0, 1, 2, "pulse"), "set home")
    assert state.lights("1-1.3")["lights"] == (0, 1, 2, "pulse")
    text = state.state_path().read_text()
    state.state_path().write_text(text.replace("logo = \"pulse\"", "logo = 3"))  # not valid: as if never set
    assert state.lights("1-1.3") is None


def test_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert paths.profiles_dir() == tmp_path / "mekatronik" / "profiles"
    paths.profiles_dir().mkdir(parents=True)
    (paths.profiles_dir() / "work.toml").write_text("")
    assert paths.find("work", paths.profiles_dir()) == paths.profiles_dir() / "work.toml"
    assert paths.find("nothing", paths.profiles_dir()) is None
    assert paths.find("./work", paths.profiles_dir()) is None


def test_template():
    text = template.render('My "best"', "best.toml")
    p, report = loads_profile(text, "best.toml")
    assert not report.errors and p.name == 'My "best"' and TKey(1) in p.keys
    assert not check_profile(p)[0].errors


def _record_slots(config, port, first, count):
    import os
    os.environ["XDG_CONFIG_HOME"] = config
    from mekatronik.storage import state
    for n in range(first, first + count):
        state.record(port, n, "ok", profile=f"p{n}")


def test_state_two_writers_lose_nothing(tmp_path, monkeypatch):
    """The CLI and the agent write the state file at the same time: each change is kept."""
    import multiprocessing
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    context = multiprocessing.get_context("spawn")
    writers = [context.Process(target=_record_slots, args=(str(tmp_path), "1-1", first, 40)) for first in (0, 100)]
    for w in writers:
        w.start()
    for w in writers:
        w.join(30)
        assert w.exitcode == 0
    from mekatronik.storage import state
    slots = state.load()["keyboards"]["1-1"]["slots"]
    assert sorted(int(n) for n in slots) == list(range(40)) + list(range(100, 140))
    assert not list(tmp_path.glob("mekatronik/*.new"))


def test_settings(tmp_path, monkeypatch):
    from mekatronik.storage import settings
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert settings.get("agent", "launch_when_locked") is False      # no file
    assert settings.get("agent", "icons") == "default"
    assert settings.get("keyboard", "launch_slot_in_key") is (sys.platform == "win32")   # only Windows needs it
    path = tmp_path / "mekatronik" / "settings.toml"
    path.parent.mkdir()
    path.write_text("[other]\nx = 1\n")
    assert settings.get("agent", "launch_when_locked") is False
    path.write_text("[agent]\nlaunch_when_locked = true  # one person uses this computer\n")
    assert settings.get("agent", "launch_when_locked") is True
    path.write_text('[agent]\nicons = "electronic1"\n')
    assert settings.get("agent", "icons") == "electronic1"
    for bad, message in (("[agent]\nlaunch_when_locked = 1\n", "must be bool"),
                         ("agent = 3\n", "is not a table"), ("[agent\n", "not a valid TOML")):
        path.write_text(bad)
        with pytest.raises(FileError, match=message):
            settings.get("agent", "launch_when_locked")


def test_follow_takes_the_newest_entries_of_other_ports(tmp_path, monkeypatch):
    from mekatronik.storage import state
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert state.follow("1-2") == []                                   # no file: nothing, none written
    assert not state.state_path().exists()
    path = state.state_path()
    path.parent.mkdir()
    path.write_text("""schema = 1
[keyboards."1-2".slots.1]
status = "ok"
profile = "old"
time = 2026-10-24T10:00:00
[keyboards."1-1".slots.1]
status = "ok"
profile = "new"
time = 2026-10-25T10:00:00
launch = {3 = "konsole"}
[keyboards."1-1".slots.2]
status = "ok"
profile = "two"
time = 2026-10-20T10:00:00
[keyboards."1-1".lights]
wasd = 3
arrows = 3
keypad = 3
logo = "off"
time = 2026-10-25T11:00:00
source = "light"
[keyboards."1-3".lights]
wasd = 1
arrows = 1
keypad = 1
logo = "pulse"
time = 2026-10-21T11:00:00
source = "light"
""")
    assert state.follow("1-2") == ["lights", "slot 1", "slot 2"]
    assert state.slot("1-2", 1)["profile"] == "new" and state.slot("1-2", 1)["launch"] == {"3": "konsole"}
    assert state.slot("1-2", 2)["profile"] == "two" and state.lights("1-2")["lights"] == (3, 3, 3, "off")
    assert state.slot("1-1", 1)["profile"] == "new"                    # the other ports stay
    before = path.read_text()
    assert state.follow("1-2") == [] and path.read_text() == before     # nothing newer: not rewritten
    state.record("1-2", 2, "ok", profile="mine")
    assert state.follow("1-1") == ["slot 2"] and state.slot("1-1", 2)["profile"] == "mine"


def test_config_dir_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "WINDOWS", True)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.config_dir() == tmp_path / "Mekatronik"
    assert paths.shown("profiles") == "%APPDATA%\\Mekatronik\\profiles"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "x"))       # the tests' way: counts there too
    assert paths.config_dir() == tmp_path / "x" / "mekatronik"


def test_replace_tried_again_on_windows(monkeypatch, tmp_path):
    """Windows: another process may hold the file a moment (antivirus, indexer): the replace waits."""
    real, calls = files.os.replace, []

    def busy(source, target):
        calls.append(target)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        real(source, target)

    monkeypatch.setattr(files.os, "replace", busy)
    monkeypatch.setattr(files, "REPLACE_WAIT", 0)
    monkeypatch.setattr(files, "WINDOWS", True)
    files.write_atomic(tmp_path / "a.toml", "x = 1\n")
    assert (tmp_path / "a.toml").read_text() == "x = 1\n" and len(calls) == 3
    monkeypatch.setattr(files, "WINDOWS", False)                          # Linux: no reason to wait
    calls.clear()
    with pytest.raises(PermissionError):
        files.write_atomic(tmp_path / "b.toml", "x = 1\n")
    assert len(calls) == 1 and list(tmp_path.iterdir()) == [tmp_path / "a.toml"]


def test_lock_waits_for_the_other(tmp_path):
    import threading
    import time
    order = []

    def other():
        with files.locked(tmp_path / "f.lock"):
            order.append("other")

    with files.locked(tmp_path / "f.lock"):
        t = threading.Thread(target=other)
        t.start()
        time.sleep(0.2)
        order.append("first")
    t.join(5)
    assert order == ["first", "other"]
