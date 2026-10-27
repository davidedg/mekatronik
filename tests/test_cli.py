"""The command line, in a temporary configuration directory: check, keys, new; list, status, read,
monitor with the fake keyboard."""
import os
import pathlib
import subprocess
import sys

import pytest

from mekatronik.cli import main
from mekatronik.layouts import xkb

GOLDEN = pathlib.Path(__file__).parent / "golden"


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.chdir(tmp_path)
    return tmp_path / "cfg" / "mekatronik"


def test_new_then_check(config, capsys):
    assert main(["new", "test"]) == 0
    assert (config / "profiles" / "test.toml").is_file()
    assert main(["check", "test"]) == 0
    assert "T1               macro hello (once)" in capsys.readouterr().out


def test_new_never_overwrites(config, capsys):
    assert main(["new", "test"]) == 0
    before = (config / "profiles" / "test.toml").read_text()
    assert main(["new", "test"]) == 1
    assert (config / "profiles" / "test.toml").read_text() == before
    assert main(["new", "a/b"]) == 2
    assert main(["new", "x", "-o", "here.toml"]) == 0 and pathlib.Path("here.toml").is_file()


def test_check_errors(capsys):
    pathlib.Path("bad.toml").write_text('schema = 1\nname = "bad"\n[keys]\nT1 = { macro = "m" }\nf13 = { key = "a" }\n'
                                        '[macros.m]\nevents = "a 3300s"\n')
    assert main(["check", "bad.toml"]) == 1
    out = capsys.readouterr().out
    assert "bad.toml:5: [keys] f13: the keyboard has no key 'f13'" in out
    assert "delay of 3300000 ms" in out


def test_check_bytes_match_the_capture(capsys):
    golden = GOLDEN / "20261021-075704-apply-a2-gamemode-f14.toml"
    assert main(["check", str(golden), "--slot", "1", "--bytes"]) == 0
    out = capsys.readouterr().out
    assert "0050: 1a 2a 44 46 4a 4c 0b 37 08 0f d8 e0 48 4b 32 38" in out     # F12 = T13, Scroll Lock = Ctrl
    assert "0000: 14 00 69 00 56 20 00 00 00 1b 20 00 1b 00 1e 11" in out
    assert "1a wValue e0e1" in out


def test_check_shared_macros(capsys):
    long = str(GOLDEN / "20261022-000256-longmacro-f16292.toml")
    assert main(["check", long, "--slot", "2"]) == 0
    assert "macro data: 1494 bytes (5724 without sharing; shared by T1+T2+T3+T4)" in capsys.readouterr().out
    assert main(["check", long, "--slot", "2", "--disable-shared-macros"]) == 0
    out = capsys.readouterr().out
    assert "macro data: 5724 bytes\n" in out and "cannot be read back" in out
    features = str(GOLDEN / "20261021-213120-gui-features2-f50080.toml")
    assert main(["check", features]) == 0
    assert "macro data: 212 bytes\n" in capsys.readouterr().out
    assert main(["check", features, "--force-shared-macros"]) == 0
    assert "155 bytes (212 without sharing; shared by T1+f12, T4+T5)" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["check", features, "--force-shared-macros", "--disable-shared-macros"])


def test_check_iss_needs_slot(capsys):
    golden = GOLDEN / "20261021-075342-apply-p1-retry-f18.toml"
    assert main(["check", str(golden), "--bytes"]) == 0
    assert "give --slot" in capsys.readouterr().out
    assert main(["check", str(golden), "--slot", "2"]) == 1
    assert "the slot itself" in capsys.readouterr().out


def test_check_set(config, capsys):
    (config / "profiles").mkdir(parents=True)
    for name in ("one", "two"):
        (config / "profiles" / f"{name}.toml").write_text(f'schema = 1\nname = "{name}"\n[iss]\nleftshift = 2\n')
    pathlib.Path("home.toml").write_text('schema = 1\n[slots]\n1 = "one"\n3 = "two"\n'
                                         '[iss]\n1 = { leftctrl = 3 }\n')
    assert main(["check", "home.toml"]) == 0
    out = capsys.readouterr().out
    assert "profile 'one' for slot 1" in out and "leftctrl         Instant Shift to slot 3" in out
    assert "profile 'two' for slot 3" in out
    assert main(["check", "home.toml", "--slot", "1"]) == 2
    pathlib.Path("lit.toml").write_text('schema = 1\n[slots]\n1 = "one"\n[lights]\nlogo = "off"\n')
    assert main(["check", "lit.toml"]) == 0
    assert "  lights: logo off (the other zones stay as they are)" in capsys.readouterr().out
    pathlib.Path("bad.toml").write_text('schema = 1\n[slots]\n1 = "one"\n[lights]\nlogo = 2\n')
    assert main(["check", "bad.toml"]) == 1
    assert "bad.toml:5: [lights] logo: 2, need pulse or off" in capsys.readouterr().out


def test_missing_file(capsys):
    assert main(["check", "nothing"]) == 2
    assert "no such file" in capsys.readouterr().err


def test_keys(capsys):
    assert main(["keys"]) == 0
    out = capsys.readouterr().out
    assert "102nd                0x64   key" in out and "f13                  0x68   target only" in out
    if xkb.available():
        assert main(["keys", "--layout", "us"]) == 0
        assert main(["keys", "--layout", "nosuchlayout"]) == 2


# --- commands that read the keyboard (fake keyboard) ---

def keyboards(monkeypatch, *fakes):
    from fake_keyboard import Clock
    from mekatronik.transport import direct
    clock = Clock()
    monkeypatch.setattr(direct, "find", lambda: [direct.Keyboard(f, sleep=clock.sleep, clock=clock) for f in fakes])


def fake_with_slots():
    from fake_keyboard import FakeKeyboard
    from test_transport import A2, LONG, image_of
    return FakeKeyboard({1: image_of(A2), 2: image_of(LONG)}, active=2)


def test_status(config, monkeypatch, capsys):
    (config / "profiles").mkdir(parents=True)
    for name in ("20261021-075704-apply-a2-gamemode-f14", "20261021-075342-apply-p1-retry-f18"):
        (config / "profiles" / f"{name}.toml").write_text((GOLDEN / f"{name}.toml").read_text())
    keyboards(monkeypatch, fake_with_slots())
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "firmware 1.35" in out and "active slot: 2" in out
    assert ("lights: wasd 3, arrows 3, keypad 3, logo pulse\n          not set by mekatronik: the power-on default"
            in out and "04:" not in out)
    assert "slot 1: profile 'p1 game'" in out and "4 keys with a function, 1 remaps, 86 bytes" in out
    assert "slot 2: not one of the profiles" in out and "5724 bytes of macro data (not readable: more than 4096)" in out
    assert "slot 3: never written" in out


def test_read(config, monkeypatch, capsys):
    from mekatronik.storage.profiles import load_profile
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["read", "--slot", "1", "-o", "p1.toml"]) == 0
    profile, report = load_profile("p1.toml")
    assert not report.errors and profile.name == "p1" and len(profile.keys) == 4
    assert "# Read from slot 1 of the keyboard on port 1-1.3 (firmware 1.35)." in pathlib.Path("p1.toml").read_text()
    sent = len(fake.requests)
    assert main(["read", "--slot", "1", "-o", "p1.toml"]) == 1 and len(fake.requests) == sent  # never overwritten
    assert main(["read", "--slot", "3"]) == 3
    assert "never written" in capsys.readouterr().err
    assert main(["new", "long", "--from-slot", "2"]) == 0
    text = (config / "profiles" / "long.toml").read_text()
    assert 'name = "long"' in text and "not readable: the profile has more than 4096 bytes" in text


def test_keyboard_choice(monkeypatch, capsys):
    from fake_keyboard import FakeKeyboard
    keyboards(monkeypatch, FakeKeyboard(port=(1, 3)), FakeKeyboard(port=(1, 4), active=3))
    assert main(["list"]) == 0
    assert capsys.readouterr().out.splitlines() == ["1-1.3        firmware 1.35, slot 1 active",
                                                    "1-1.4        firmware 1.35, slot 3 active"]
    assert main(["status"]) == 2 and "--keyboard: 1-1.3, 1-1.4" in capsys.readouterr().err
    assert main(["status", "--keyboard", "1-1.4"]) == 0 and "active slot: 3" in capsys.readouterr().out
    assert main(["status", "--keyboard", "2-1"]) == 3
    keyboards(monkeypatch)
    assert main(["list"]) == 3 and "no MEKA G-Unit connected" in capsys.readouterr().err


def test_verbose(monkeypatch, capsys):
    keyboards(monkeypatch, fake_with_slots())
    assert main(["read", "--slot", "1", "-v"]) == 0
    err = capsys.readouterr().err
    assert "< c0 20 0000 0000 0010  52 53 30 03 01 35" in err and "< c0 13 0000 0001 0056  84 04 01" in err


def test_monitor(monkeypatch, capsys):
    from mekatronik.protocol.notifications import Notification
    from mekatronik.transport import hidraw

    def notifications(port):
        assert port == "1-1.3"
        yield Notification("profile", 2)
        yield Notification("launch", 13)
        raise KeyboardInterrupt
    monkeypatch.setattr(hidraw, "notifications", notifications)
    keyboards(monkeypatch, fake_with_slots())
    assert main(["monitor"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line[10:] for line in lines] == ["slot 2 active", "launch key T13"]


def test_offline_commands_do_not_load_pyusb():
    code = "import sys; from mekatronik.cli import main; main(['keys']); assert 'usb' not in sys.modules"
    src = pathlib.Path(__file__).parent.parent / "src"
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, env={**os.environ, "PYTHONPATH": str(src)})


# --- commands that write the keyboard (fake keyboard) ---

def put_profiles(config, *names):
    (config / "profiles").mkdir(parents=True, exist_ok=True)
    for name in names:
        (config / "profiles" / f"{name}.toml").write_text((GOLDEN / f"{name}.toml").read_text())


RETRY = "20261021-075342-apply-p1-retry-f18"     # T1-T3, Shift -> slot 2
A2_GOLDEN = "20261021-075704-apply-a2-gamemode-f14"  # + F12, remap (Game mode warning), Ctrl -> slot 3


def test_apply(config, monkeypatch, capsys):
    from mekatronik.storage import state
    from test_transport import A2, image_of
    put_profiles(config, RETRY)
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["apply", RETRY, "--slot", "1"]) == 0
    out = capsys.readouterr().out
    assert "slot 1: 'p1' written and verified" in out and fake.active == 2
    assert [r[0] for r in fake.requests if r[0] in (0x10, 0x14, 0x1a)] == [0x10, 0x14, 0x1a, 0x14]
    assert fake.iss[1] == 0x00E1
    entry = state.slot("1-1.3", 1)
    assert entry["status"] == "ok" and entry["profile"] == "p1" and entry["launch"] == {"3": "notepad"}
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "slot 1: profile 'p1'" in out and "written by mekatronik: 'p1'" in out
    assert main(["apply", RETRY, "--slot", "1", "--activate"]) == 0 and fake.active == 1
    assert fake.slots[1].index != image_of(A2).index
    fake.slots[1] = image_of(A2)  # changed by another program
    assert main(["status"]) == 0
    assert "differs from 'p1' as mekatronik wrote it" in capsys.readouterr().out


LONG_GOLDEN = "20261022-000256-longmacro-f16292"  # T1-T4 the same 1410-byte macro


def test_apply_shared_macros(config, monkeypatch, capsys):
    from test_transport import EMPTY, image_of
    put_profiles(config, LONG_GOLDEN)
    fake = fake_with_slots()
    fake.slots[3] = image_of(EMPTY)  # the Instant Shift goes to slot 3
    keyboards(monkeypatch, fake)
    assert main(["apply", LONG_GOLDEN, "--slot", "2"]) == 0
    assert [r for r in fake.requests if r[0] == 0x12] == [(0x12, 0, 2, 1494)]
    assert (0x13, 0, 2, 1494) in fake.requests  # read back whole
    assert "written and verified" in capsys.readouterr().out
    assert main(["status"]) == 0
    assert "slot 2: profile 'long'" in capsys.readouterr().out
    fake.requests.clear()
    assert main(["apply", LONG_GOLDEN, "--slot", "2", "--disable-shared-macros", "-y"]) == 0
    assert [r[3] for r in fake.requests if r[0] == 0x12] == [4096, 1628]
    assert all(r[0] != 0x13 for r in fake.requests)
    assert main(["status"]) == 0
    assert "slot 2: profile 'long'" in capsys.readouterr().out


def test_apply_refuses(config, monkeypatch, capsys):
    put_profiles(config, A2_GOLDEN)
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    pathlib.Path("bad.toml").write_text('schema = 1\n[keys]\nT1 = { macro = "nope" }\n')
    assert main(["apply", "bad.toml", "--slot", "1"]) == 1 and fake.requests == []  # errors: the keyboard is not opened
    pathlib.Path("bad2.toml").write_text('schema = 1\ncolour = "red"\n')  # an error of the file only
    assert main(["apply", "bad2.toml", "--slot", "1"]) == 1 and fake.requests == []
    assert main(["apply", A2_GOLDEN, "--slot", "1"]) == 1  # Ctrl -> slot 3, never written
    assert "slot 3, which was never written" in capsys.readouterr().out
    fake.slots[3] = fake.slots[1]
    fake.requests.clear()
    assert main(["apply", A2_GOLDEN, "--slot", "1"]) == 4  # warnings, no terminal, no --yes
    assert "--yes" in capsys.readouterr().err and all(r[0] in (0x20, 0x11) for r in fake.requests)
    assert main(["apply", A2_GOLDEN, "--slot", "1", "-y"]) == 0


def test_apply_failure_leaves_the_slot_incomplete(config, monkeypatch, capsys):
    import errno
    from mekatronik.storage import state
    put_profiles(config, RETRY)
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    fake.failures = [None] * 5 + [errno.ETIMEDOUT]  # 20, 11 of slot 2, 15, 18, its `15`, then 10
    assert main(["apply", RETRY, "--slot", "1"]) == 3
    assert "The keyboard still answers: write the slot again" in capsys.readouterr().err
    assert state.slot("1-1.3", 1)["status"] == "incomplete"
    assert main(["status"]) == 0 and "did not end" in capsys.readouterr().out
    fake.failures = [None] * 5 + [errno.ETIMEDOUT] + [errno.EPIPE] * 50  # no answer for 10 s
    assert main(["apply", RETRY, "--slot", "1"]) == 3
    assert "does not answer any more: unplug it" in capsys.readouterr().err
    fake.failures = []
    fake.busy = {0x12: [1000]}  # refuses for longer than 2.5 s, then 10 s
    assert main(["apply", RETRY, "--slot", "1"]) == 3
    assert "no answer for 10 s: unplug the keyboard and plug it back, then write slot 1 again" in (
        capsys.readouterr().err)


def test_apply_busy_shows_the_retry(config, monkeypatch, capsys):
    put_profiles(config, RETRY)
    fake = fake_with_slots()
    fake.busy = {0x12: [60]}
    keyboards(monkeypatch, fake)
    assert main(["apply", RETRY, "--slot", "1"]) == 0
    out = capsys.readouterr().out
    assert "slot 1: the keyboard was still busy 2.5 s after request 12: written again (1 of 2)" in out
    assert "slot 1: 'p1' written and verified" in out


def test_apply_set(config, monkeypatch, capsys):
    put_profiles(config, RETRY)
    (config / "sets").mkdir(parents=True)
    (config / "sets" / "home.toml").write_text(f'schema = 1\nname = "home"\n[slots]\n1 = "{RETRY}"\n3 = "{RETRY}"\n'
                                               '[iss]\n1 = { leftshift = 3 }\n3 = { leftshift = "none" }\n')
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["apply-set", "home", "-y"]) == 0
    assert [r[2] for r in fake.requests if r[0] == 0x18] == [1, 2, 3]  # all three slots, in order
    assert fake.iss == {1: 0xE100, 2: 0, 3: 0}  # Shift -> slot 3 = two slots on from slot 1
    assert fake.slots[2].index[3:5] == b"\x00\x00" and fake.active == 2
    assert main(["apply", "home", "--slot", "1"]) == 2


def test_apply_set_lights(config, monkeypatch, capsys):
    from mekatronik.storage import state
    put_profiles(config, RETRY)
    (config / "sets").mkdir(parents=True)
    (config / "sets" / "lit.toml").write_text(f'schema = 1\nname = "lit"\n[slots]\n1 = "{RETRY}"\n'
                                              '[lights]\nkeypad = "off"\nlogo = "off"\n')
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["light", "keys=1"]) == 0
    fake.requests.clear()
    assert main(["apply-set", "lit", "-y"]) == 0
    assert "lights: wasd 1, arrows 1, keypad off, logo off (verified)" in capsys.readouterr().out
    order = [r[0] for r in fake.requests]
    assert order.index(0x31) < order.index(0x18) and order.count(0x31) == 4  # before the slots
    assert order[order.index(0x31) - 1] == 0x04 and 0x14 not in order[:order.index(0x31)]
    assert state.lights("1-1.3") == {**state.lights("1-1.3"), "lights": (1, 1, "off", "off"), "source": "set lit"}
    assert main(["light"]) == 0 and "set by the set 'lit'" in capsys.readouterr().out
    (config / "sets" / "bad.toml").write_text(f'schema = 1\n[slots]\n1 = "{RETRY}"\n2 = "nothing"\n'
                                              '[lights]\nlogo = "off"\n')
    fake.requests.clear()
    assert main(["apply-set", "bad", "-y"]) == 1 and 0x31 not in [r[0] for r in fake.requests]


def test_init(config, monkeypatch, capsys):
    from mekatronik.storage import state
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["init", "-y"]) == 0
    assert {r[2] for r in fake.requests if r[0] in (0x18, 0x10, 0x16)} == {3}
    assert state.slot("1-1.3", 3)["profile"] == "empty"
    capsys.readouterr()
    assert main(["status"]) == 0 and "written by mekatronik: 'empty'" in capsys.readouterr().out
    assert main(["init"]) == 0 and "nothing to do" in capsys.readouterr().out
    assert main(["init", "--slot", "1"]) == 4 and "slot 1 holds a profile" in capsys.readouterr().out
    assert main(["init", "--slot", "1", "-y"]) == 0 and fake.slots[1].index[3:5] == b"\x00\x00"


def lights_sent(fake):
    return [(r[1], r[2]) for r in fake.requests if r[0] == 0x31]


def test_light(config, monkeypatch, capsys):
    from mekatronik.storage import state
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["light"]) == 0 and lights_sent(fake) == []
    assert "lights: wasd 3, arrows 3, keypad 3, logo pulse\n  not set by mekatronik" in capsys.readouterr().out
    assert main(["light", "logo=off"]) == 0  # the other zones as they are: the power-on default
    assert lights_sent(fake) == [(3, 0), (3, 1), (3, 2), (0, 0x83)] and fake.logo == "off"
    assert "lights: wasd 3, arrows 3, keypad 3, logo off (verified, but for the logo)" in capsys.readouterr().out
    assert state.lights("1-1.3")["lights"] == (3, 3, 3, "off") and state.lights("1-1.3")["source"] == "light"
    fake.requests.clear()
    assert main(["light", "keys=1", "arrows=pulse"]) == 0
    assert lights_sent(fake) == [(1, 0), (0x104, 1), (1, 2), (0, 0x83)]
    assert bytes(fake.status[4:7]) == b"\x01\x04\x01"
    capsys.readouterr()
    assert main(["light", "-v"]) == 0
    out = capsys.readouterr().out
    assert "lights: wasd 1, arrows pulse, keypad 1, logo off\n  set by mekatronik light, 20" in out
    assert "--restore sends them again" in out and "04: backlight 1, zones 1 4 1" in out
    fake.requests.clear()
    assert main(["light", "--default", "wasd=off"]) == 0
    assert lights_sent(fake) == [(0, 0x80), (3, 1), (3, 2), (0x104, 3)]
    assert state.lights("1-1.3")["lights"] == ("off", 3, 3, "pulse")


def test_light_restore(config, monkeypatch, capsys):
    from mekatronik.storage import state
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["light", "--restore"]) == 0 and lights_sent(fake) == []
    assert "never set by mekatronik on this keyboard: nothing sent" in capsys.readouterr().out
    assert main(["light", "wasd=1", "arrows=off", "keypad=pulse", "logo=off"]) == 0
    fake.requests.clear()
    fake.status[1], fake.status[4:7] = 2, b"\x02\x00\x02"  # the backlight key, level 2
    assert main(["light"]) == 0
    assert ("wasd 2, arrows off, keypad 2, logo off\n  set by mekatronik light, 20" in capsys.readouterr().out
            and lights_sent(fake) == [])
    assert state.lights("1-1.3")["source"] == "light"  # showing them writes nothing
    assert main(["light", "--restore"]) == 0
    assert lights_sent(fake) == [(2, 0), (0, 0x81), (2, 2), (0, 0x83)]
    assert state.lights("1-1.3")["source"] == "backlight key"
    capsys.readouterr()
    fake.status[1], fake.status[4:7] = 3, b"\x03\x03\x03"  # a `14` after a power-on: not the key
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "lights: wasd 2, arrows off, keypad 2, logo off\n          as set by the backlight key" in out
    assert "the keyboard reports other levels" in out
    fake.requests.clear()
    assert main(["light", "--restore"]) == 0 and lights_sent(fake) == [(2, 0), (0, 0x81), (2, 2), (0, 0x83)]


def test_moved_keyboard_takes_its_lights(config, monkeypatch, capsys):
    from mekatronik.storage import state
    state.record_lights("2-2", (1, "off", "pulse", "off"), "light")   # kept while on another port
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["light", "--restore"]) == 0
    assert "taken from other ports of the state file (newer there): lights" in capsys.readouterr().err
    assert lights_sent(fake) == [(1, 0), (0, 0x81), (0x104, 2), (0, 0x83)]


def test_light_refuses(config, monkeypatch, capsys):
    from mekatronik.storage import state
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    for args, message in ((["logo=3"], "logo: 3, need pulse or off"), (["wasd"], "give ZONE=VALUE"),
                          (["numpad=1"], "no such light zone"), (["--restore", "wasd=1"], "give no zones")):
        assert main(["light"] + args) == 2 and message in capsys.readouterr().err
    assert fake.requests == []
    fake.failures = [None] * 3 + [("lost", 0)]  # `20`, `04`, `31`, then one completes at once but is not applied
    assert main(["light", "keys=1"]) == 3
    err = capsys.readouterr().err
    assert "lights: read back, the keyboard reports another level for arrows: send them again" in err
    assert state.lights("1-1.3") is None


def test_select_and_mode(monkeypatch, capsys):
    fake = fake_with_slots()
    keyboards(monkeypatch, fake)
    assert main(["select", "3"]) == 0 and fake.active == 3
    assert main(["mode", "game"]) == 0 and fake.mode == 3
    assert main(["mode", "normal"]) == 0 and fake.mode == 1
