"""The command line, in a temporary configuration directory: check, keys, new; list, status, read,
monitor with the fake keyboard."""
import os
import pathlib
import subprocess
import sys

import pytest

from mekatronik import layouts
from mekatronik.cli import main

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


def test_check_launch_slot_in_key(config, capsys):
    # T3 launch of slot 3: the key number, or with the slot (3 << 5 | 3); the option over the setting
    golden = str(GOLDEN / "20261021-075342-apply-p1-retry-f18.toml")
    last = "0030: 87 00 00 86 00 03 87 00 01 "
    config.mkdir(parents=True)
    for setting, option, byte in ((False, [], "03"), (True, [], "63"), (True, ["--no-launch-slot-in-key"], "03"),
                                  (False, ["--launch-slot-in-key"], "63")):
        (config / "settings.toml").write_text(f"[keyboard]\nlaunch_slot_in_key = {str(setting).lower()}\n")
        assert main(["check", golden, "--slot", "3", "--bytes"] + option) == 0
        assert f"{last}{byte} fd" in capsys.readouterr().out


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
    if layouts.available():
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
    if sys.platform == "win32":          # consumer reports and `04` there
        from mekatronik.transport import winsources
        monkeypatch.setattr(winsources, "notifications", lambda keyboard: notifications(keyboard.port))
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


# --- driver (Windows) ---

@pytest.mark.skipif(sys.platform == "win32", reason="the command exists on Windows")
def test_driver_only_on_windows(capsys):
    assert main(["driver"]) == 2
    assert "only on Windows" in capsys.readouterr().err


class FakeDriver:
    """transport/windriver with nodes in memory: repair binds the connected ones, restore all."""

    def __init__(self, *nodes):
        from mekatronik.transport.windriver import Node
        self.Node, self.done, self.vendor = Node, [], False
        self.list = [Node(f"USB\\VID_060B&PID_5253&MI_01\\{i}", service, f"Port_#000{i}", present)
                     for i, (service, present) in enumerate(nodes, 1)]

    def nodes(self, present_only=True):
        return [n for n in self.list if n.present or not present_only]

    def bind(self, instance):
        if instance.endswith("3"):
            from mekatronik.transport import DeviceError
            raise DeviceError("DiInstallDevice failed (error 5)")
        self.done.append(("bind", instance))
        return [f"{instance}: WinUsb Device (Microsoft) installed"]

    def restore(self, instance):
        self.done.append(("restore", instance))
        return ["pnputil /remove-device: done"]

    def forget(self, instance):
        self.done.append(("forget", instance))
        return ["pnputil /remove-device: done"]

    def rescan(self):
        self.done.append("rescan")
        return ["pnputil /scan-devices: done"]

    def vendor_driver(self):
        return self.vendor


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_driver_change():
    from mekatronik.cli.main import EXIT_DEVICE, EXIT_OK, driver_change
    fake = FakeDriver(("HidUsb", True), ("WINUSB", True), ("WINUSB", False))
    lines, code = driver_change(fake, repair=True)
    assert code == EXIT_OK and fake.done == [("bind", fake.list[0].instance)] and "installed" in lines[0]
    fake.done.clear()
    lines, code = driver_change(fake, repair=False)            # every WinUSB node, connected or not
    assert code == EXIT_OK and fake.done == [("restore", fake.list[1].instance), ("restore", fake.list[2].instance)]
    assert driver_change(FakeDriver(("WINUSB", True)), repair=True)[0] == ["nothing to do: every keyboard has WinUSB"]
    lines, code = driver_change(FakeDriver(("HidUsb", True), ("HidUsb", True), ("HidUsb", True)), repair=True)
    assert code == EXIT_DEVICE and "error 5" in lines[-1] and len(lines) == 3


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_new_ports_take_the_known_ports(monkeypatch, capsys):
    # Windows makes its event once per port: turning the task on binds the keyboard that is connected and
    # makes new ports again of the others that lack WinUSB; the ports with WinUSB are left alone
    from mekatronik.cli.main import driver_forget_ports, driver_known_ports
    from mekatronik.transport import windriver
    fake = FakeDriver(("HidUsb", True), ("HidUsb", False), ("HidUsb", True), ("WINUSB", True), ("WINUSB", False))
    lines = driver_known_ports(fake)
    assert fake.done == [("bind", fake.list[0].instance), ("forget", fake.list[1].instance), "rescan"]
    assert "installed" in lines[0] and "error 5" in lines[1]     # told, and left for driver --repair
    assert "Port_#0002 (not connected): forgotten" in lines[2] and len(lines) == 3
    fake.done.clear()
    fake.vendor = True                                           # the maker's driver: no WinUSB under it
    lines = driver_known_ports(fake)
    assert fake.done == [("forget", fake.list[1].instance), "rescan"] and "maker's software" in lines[0]
    fake = FakeDriver(("WINUSB", True), ("HidUsb", True))
    assert driver_forget_ports(fake) == [] and not fake.done     # nothing forgotten: Windows is not asked to look
    with pytest.raises(ValueError):
        windriver.forget("USB\\VID_046D&PID_C31C\\1")             # only the keyboard's interface 1
    # the commands, as administrator: after the task when turning it on; with --repair while it is on
    monkeypatch.setattr(windriver, "is_admin", lambda: True)
    monkeypatch.setattr(windriver, "record_error", lambda text: None)
    monkeypatch.setattr(windriver, "bind_new_ports", lambda on: "task " + ("on" if on else "off"))
    fake = FakeDriver(("HidUsb", False))
    for name in ("nodes", "forget", "rescan", "bind", "vendor_driver"):
        monkeypatch.setattr(windriver, name, getattr(fake, name))
    assert main(["driver", "--new-ports", "off"]) == 0 and not fake.done
    assert main(["driver", "--new-ports", "on"]) == 0 and fake.done == [("forget", fake.list[0].instance), "rescan"]
    assert capsys.readouterr().out.splitlines()[-2:] == ["task on", "Port_#0001 (not connected): forgotten, "
                                                         "a new USB port again"]
    fake.done.clear()
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: False)
    assert main(["driver", "--repair"]) == 3 and not fake.done   # the task is off: the ports are left as they are
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: True)
    capsys.readouterr()
    assert main(["driver", "--repair"]) == 3 and fake.done == [("forget", fake.list[0].instance), "rescan"]
    assert capsys.readouterr().out.splitlines() == ["no MEKA G-Unit connected"]      # an installer shows this
    assert main(["driver", "--repair", "-v"]) == 3 and "forgotten" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_driver_new_ports(monkeypatch, capsys):
    from xml.dom import minidom
    from mekatronik.transport import windriver
    exe = r"C:\Program Files\Mekatronik & more\mekatronik.exe"
    task = minidom.parseString(windriver._task_xml(exe).encode("utf-16"))
    text = lambda tag: task.getElementsByTagName(tag)[0].firstChild.data
    assert text("Command") == exe and text("Arguments") == "driver --repair" and text("UserId") == "S-1-5-18"
    assert "EventID=410" in text("Subscription") and "'HidUsb'" in text("Subscription")
    calls = []
    monkeypatch.setattr(windriver, "run_elevated", lambda *args: calls.append(args) or 0)
    monkeypatch.setattr(windriver, "is_admin", lambda: True)
    assert main(["driver", "--new-ports", "on"]) == 3            # a SYSTEM task never runs a development tree
    assert "only the installed Mekatronik" in capsys.readouterr().err
    monkeypatch.setattr(windriver, "is_admin", lambda: False)
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: False)
    assert main(["driver", "--new-ports", "off"]) == 0 and not calls     # no UAC prompt for nothing
    assert "nothing to do" in capsys.readouterr().out
    assert main(["driver", "--new-ports", "on"]) == 0 and calls == [("driver", "--new-ports", "on")]


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_driver_refusals(monkeypatch, capsys):
    from mekatronik.transport import pipeclient, windriver
    assert not windriver.vendor_driver()             # the test machines have no maker's software
    recorded = []                                    # as administrator the reason is kept for who asked
    monkeypatch.setattr(windriver, "record_error", recorded.append)
    monkeypatch.setattr(windriver, "is_admin", lambda: True)
    monkeypatch.setattr(pipeclient, "running", lambda: True)
    assert main(["driver", "--restore"]) == 3        # the agent holds interface 1: Windows could not give it back
    assert "quit it first" in capsys.readouterr().err and "quit it first" in recorded.pop()
    monkeypatch.setattr(windriver, "is_admin", lambda: False)
    monkeypatch.setattr(pipeclient, "running", lambda: False)
    monkeypatch.setattr(windriver, "vendor_driver", lambda: True)
    assert main(["driver", "--repair"]) == 3
    assert "maker's software is installed" in capsys.readouterr().err
    from mekatronik.transport import DeviceError, direct
    with pytest.raises(DeviceError, match="maker's software is installed"):
        direct.find()
    assert recorded == []                            # not an administrator: nothing kept
    import winreg

    def no_key(*args):
        raise OSError
    monkeypatch.setattr(winreg, "OpenKey", no_key)
    assert windriver.failure(3) == "mekatronik driver ended with code 3"     # no reason kept: the code


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_vendor_driver_package(tmp_path, monkeypatch):
    # the maker's driver package in the driver store counts; its service left behind after uninstalling does not
    from mekatronik.transport import windriver
    (tmp_path / "INF").mkdir()
    (tmp_path / "INF" / "oem3.inf").write_text("[Version]\nClass=Net\n", encoding="utf-16")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert windriver._vendor_infs() == []
    (tmp_path / "INF" / "oem10.inf").write_text('HKR,,"LowerFilters",0x00010000,"MK1FLTR"\n', encoding="utf-16")
    assert windriver._vendor_infs() == ["oem10.inf"] and windriver.vendor_driver()


def test_no_command_shows_the_help(capsys):
    assert main([]) == 0                             # nothing asked is no mistake: what can be asked
    out = capsys.readouterr().out
    assert out.startswith("usage: mekatronik") and "driver" in out
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0 and capsys.readouterr().out.startswith("mekatronik ")


@pytest.mark.skipif(sys.platform != "win32", reason="windriver: Windows only")
def test_new_ports_failure_is_kept(monkeypatch, capsys):
    from mekatronik.transport import DeviceError, windriver
    recorded = []
    monkeypatch.setattr(windriver, "record_error", recorded.append)
    monkeypatch.setattr(windriver, "is_admin", lambda: True)

    def refuse(on):
        raise DeviceError("only the installed Mekatronik can set up new USB ports by itself")
    monkeypatch.setattr(windriver, "bind_new_ports", refuse)
    assert main(["driver", "--new-ports", "on"]) == 3
    assert recorded == ["only the installed Mekatronik can set up new USB ports by itself"]
    monkeypatch.setattr(windriver, "bind_new_ports", lambda on: "new USB ports: not set up by Mekatronik itself")
    assert main(["driver", "--new-ports", "off"]) == 0 and recorded[-1] == ""     # the old reason is forgotten
    # who is not an administrator is told the reason the elevated run kept
    monkeypatch.setattr(windriver, "is_admin", lambda: False)
    monkeypatch.setattr(windriver, "binds_new_ports", lambda: False)
    monkeypatch.setattr(windriver, "run_elevated", lambda *args: 3)
    monkeypatch.setattr(windriver, "failure", lambda code: "the task was not created")
    capsys.readouterr()
    assert main(["driver", "--new-ports", "on"]) == 3
    assert "the task was not created" in capsys.readouterr().err
