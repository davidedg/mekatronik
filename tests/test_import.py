"""Import of the Windows vendor files, on vendor files written here by hand in their format.

FEATURES and SINGLE_KEY are the profiles of two Windows writes in tests/fixtures (the expected
profiles of tests/golden written as the vendor software stores them): imported, they give the bytes
the Windows software sent. The real backups of the capture sessions are checked outside this repo.
"""
import pytest

from mekatronik.cli import main
from mekatronik.importers import windows
from mekatronik.model import codec
from mekatronik.model.keys import parse_key, parse_target
from mekatronik.model.profile import Delay, Launch, MacroRef, Press, Release
from mekatronik.model.validate import check_profile
from mekatronik.storage.profiles import dump_profile, load_profile, loads_profile
from test_golden import HERE, captured_image, compare, load_fixture

U = parse_target

FEATURES = """\
[ALTERNATE_PROFILE]
PREKEY=0
NEXTKEY=1
[BUTTONCONFIG0]
FunID=32
Mappinkey=255
[BUTTONCONFIG1]
FunID=32
Mappinkey=255
[BUTTONCONFIG2]
FunID=17
Mappinkey=255
APP Path=C:\\Windows\\notepad.exe
[BUTTONCONFIG3]
FunID=32
Mappinkey=255
[BUTTONCONFIG4]
FunID=32
Mappinkey=255
[BUTTONCONFIG5]
FunID=0
Mappinkey=255
[BUTTONCONFIG6]
FunID=32
Mappinkey=255
[BUTTONCONFIG12]
FunID=32
Mappinkey=12
[MAXTRIXSWAPKEY0]
ISCHANGED=0
CURKEY=0
ASSKEY=0
[MAXTRIXSWAPKEY14]
ISCHANGED=1
CURKEY=121
ASSKEY=136
[MACROG0]
RepeatOption=1
RepeatTimes=11052996
MacroName=ab
Macro=1401FF031400FF262F01FF012F002201FF012200000000
MacroLength=7
[MACROG1]
RepeatOption=4
RepeatTimes=3
MacroName=m12
Macro=1101FF011100FF141901FF011900FF0000000000
MacroLength=8
[MACROG3]
RepeatOption=2
MacroName=m12
Macro=1101FF011100FF141901FF011900FF00
MacroLength=8
[MACROG4]
RepeatOption=3
MacroName=m12
Macro=1101FF011100FF141901FF011900FF00
MacroLength=8
[MACROG5]
RepeatOption=4
RepeatTimes=3
MacroName=left over
Macro=1401FF031400
MacroLength=3
[MACROG6]
RepeatOption=1
MacroName=mix
Macro=1101FF092101FF022100FF021100FF008801FF012601FF012600FF018800FF006801FF016800FF00
MacroLength=20
[MACROG12]
RepeatOption=1
RepeatTimes=0
MacroName=ab
Macro=1401FF031400FF262F01FF012F00
MacroLength=7
"""
SINGLE_KEY = """\
[ALTERNATE_PROFILE]
PREKEY=255
NEXTKEY=255
[BUTTONCONFIG7]
FunID=16
Mappinkey=255
SingleKey=30
CurKey=0
AssKey=30
[BUTTONCONFIG12]
FunID=17
Mappinkey=11
APP Path=C:\\Windows\\notepad.exe
[BUTTONCONFIG13]
FunID=16
Mappinkey=255
SingleKey=0
CurKey=0
AssKey=0
"""
# slot 2: Alt for slot 1, Shift for slot 3; T1: the punctuation keys \ ' ì è + ò à ù < , . - pressed on an
# Italian layout (codes of formats/vendor-files.md); T7: AltGr + E, then right Ctrl + right Alt + E
KEYS = "54 4b 3b 4c 38 10 4d 4f 00 3e 46 48".split()
PUNCTUATION = "".join(f"{c}01FF01{c}00FF01" for c in KEYS)
ALTGR = "8801FF007F01FF042201FF012200FF028800FF007F00FF208E01FF027F01FF022201FF012200FF018800FF007F00FF008E00"
SLOT_2 = f"""\
[ALTERNATE_PROFILE]
PREKEY=2
NEXTKEY=0
[BUTTONCONFIG0]
FunID=32
Mappinkey=255
[BUTTONCONFIG6]
FunID=32
Mappinkey=255
[MACROG0]
RepeatOption=1
MacroName=punctuation
Macro={PUNCTUATION}
MacroLength={len(PUNCTUATION) // 4}
[MACROG6]
RepeatOption=1
MacroName=euro
Macro={ALTGR}
MacroLength={len(ALTGR) // 4}
"""
CONFIG = """\
[CONFIG]
CURRENTPROFILE=2
DEVICEPSTATS=1
Mode=1
[LIGHTOPTION]
LIGHTSTYLE=0
WASDLIGHT=1
DIRECTLIGHT=0
NUMBERLIGHT=0
Tt=0
"""


def vendor_dir(path, profiles, config=CONFIG, library=("one", "two")):
    """Files as Windows writes them (ANSI, CRLF): {"Profile0.prof": text, ...}."""
    path.mkdir(exist_ok=True)
    files = dict(profiles, **({"Config.config": config} if config else {}))
    files.update({f"Macro Setting/{name}.ini": "[Setting]\nCount=0\n" for name in library})
    for name, text in files.items():
        (path / name).parent.mkdir(exist_ok=True)
        (path / name).write_bytes(text.replace("\n", "\r\n").encode(windows.ENCODING))
    return path


@pytest.fixture
def windows_dir(tmp_path):
    return vendor_dir(tmp_path / "MEKA", {"Profile0.prof": FEATURES, "Profile1.prof": SLOT_2,
                                          "Profile2.prof": SINGLE_KEY})


def functions(profile):
    """Key -> function, with each macro as its events and repeat (names differ), launch without command."""
    out = {}
    for key, f in profile.keys.items():
        if isinstance(f, MacroRef):
            out[key] = (profile.macros[f.name].events, f.repeat)
        else:
            out[key] = Launch(None) if isinstance(f, Launch) else f
    return out


@pytest.mark.parametrize("slot, fixture", [(1, "20261021-213120-gui-features2-f50080"),
                                           (3, "20261021-221116-singlekey-launch-f7940")])
def test_import_gives_the_windows_bytes(windows_dir, slot, fixture):
    fx = load_fixture(HERE / "fixtures" / f"{fixture}.toml")
    imported = windows.import_dir(windows_dir).profiles[slot - 1]
    image, _ = codec.build_image(imported.profile, slot, share=codec.SHARE_NEVER)
    captured = codec.decode_image(captured_image(fx), "x", slot=slot)
    assert functions(imported.profile) == functions(captured)
    assert imported.profile.remaps == captured.remaps and imported.profile.iss == captured.iss
    compare(image, fx)


def test_iss_of_slot_2(windows_dir):
    profile = windows.import_dir(windows_dir).profiles[1].profile
    assert profile.iss == {U("leftalt"): 1, U("leftshift"): 3}
    assert codec.build_image(profile, 2)[0].iss == 0xE2E1  # as captured (iss-profile2, longmacro)


@pytest.mark.parametrize("layout", windows.LAYOUTS)
def test_imported_profiles_pass_check(windows_dir, layout):
    for imported in windows.import_dir(windows_dir, layout).profiles:
        report, _ = check_profile(imported.profile, slot=imported.slot)
        assert not report.errors, [e.message for e in report.errors]
        again, load_report = loads_profile(dump_profile(imported.profile, imported.notes))
        assert not load_report.errors and again.keys == imported.profile.keys
        assert again.macros.keys() == imported.profile.macros.keys()
        assert all(again.macros[n].events == m.events for n, m in imported.profile.macros.items())


def macro(directory, name, layout="us"):
    imported = windows.import_dir(directory, layout).profiles[1]
    return imported.profile.macros[name].events, imported.notes


def presses(events):
    return [ev.usage for ev in events if isinstance(ev, Press)]


def test_layout_it_gives_the_keys_pressed(windows_dir):
    events, notes = macro(windows_dir, "punctuation", "it")
    assert presses(events) == [0x35, 0x2d, 0x2e, 0x2f, 0x30, 0x33, 0x34, 0x32, 0x36, 0x37, 0x38]
    assert any("events of a key Windows did not name dropped: 2" in n for n in notes)
    assert not any("--layout" in n for n in notes)


def test_layout_us_keeps_the_us_keys(windows_dir):
    events, notes = macro(windows_dir, "punctuation")
    # as Windows wrote them, but the comma is the comma (not 85) and the unnamed key (66, Power) is dropped
    assert presses(events) == [0x31, 0x2f, 0x30, 0x33, 0x2e, 0x35, 0x34, 0x38, 0x36, 0x37, 0x2d]
    assert U("power") not in presses(events)
    assert any("import again with --layout" in n for n in notes)
    assert all(not isinstance(a, Delay) or not isinstance(b, Delay) for a, b in zip(events, events[1:]))
    written, _ = windows.macro_events(windows.read_ini(windows_dir / "Profile1.prof")["MACROG0"], windows.WRITTEN)
    assert presses(written) == [0x31, 0x2f, 0x30, 0x33, 0x2e, 0x35, 0x34, 0x38, 0x66, 0x85, 0x37, 0x2d]


def test_altgr_recorded_by_windows(windows_dir):
    events, notes = macro(windows_dir, "euro")
    assert U("leftctrl") not in presses(events)
    assert Release(U("leftctrl")) not in events
    assert [ev for ev in events if not isinstance(ev, Delay)] == [
        Press(U("rightalt")), Press(U("e")), Release(U("e")), Release(U("rightalt")),
        Press(U("rightctrl")), Press(U("rightalt")), Press(U("e")), Release(U("e")), Release(U("rightalt")),
        Release(U("rightctrl"))]
    assert any("leftctrl dropped (presses: 1, releases: 2)" in n for n in notes)
    assert any("keys pressed with Ctrl + Alt held: 1 (e)" in n for n in notes)


def test_altgr_fix_keeps_a_real_left_ctrl():
    ctrl, ralt, c = U("leftctrl"), U("rightalt"), U("c")
    events = [Press(ctrl), Delay(50), Press(c), Release(c), Release(ctrl), Delay(0), Release(ralt)]
    assert windows.fix_altgr(events) == (events, 0, 0)
    pair = [Press(ctrl), Delay(0), Press(ralt), Press(c), Release(c), Release(ctrl), Release(ralt)]
    assert windows.fix_altgr(pair) == ([Press(ralt), Press(c), Release(c), Release(ralt)], 1, 1)


def test_drawing():
    """The keys seen with their number: remap sections, and Mappinkey of F11 and F12."""
    seen = {14: "scrolllock", 15: "pause", 30: "insert", 37: "tab", 38: "q", 57: "kpplus", 58: "capslock",
            70: "enter", 73: "kp6", 86: "up", 90: "kpenter", 94: "space", 97: "compose", 102: "kp0",
            11: "f11", 12: "f12"}
    assert len(windows.DRAWING) == 104
    assert {n: windows.drawing_key(n) for n in seen} == {n: parse_key(name) for n, name in seen.items()}


def test_notes_of_the_directory(tmp_path, windows_dir):
    result = windows.import_dir(windows_dir)
    assert "active profile on Windows: slot 3 (mekatronik select 3)" in result.notes
    assert any(n.startswith("mode on Windows: game") for n in result.notes)
    assert "lights on Windows: pulse; in the set: wasd pulse, arrows off, keypad off, logo off" in result.notes
    assert result.lights == {0: "pulse", 1: "off", 2: "off", 3: "off"}
    assert any(n.endswith("in the profiles): one, two") for n in result.notes)
    slot_1, slot_3 = result.profiles[0], result.profiles[2]
    assert slot_1.profile.keys[parse_key("T3")] == Launch("C:\\Windows\\notepad.exe")
    assert any("T3: launches the Windows program C:\\Windows\\notepad.exe" in n for n in slot_1.notes)
    assert "left over" not in slot_1.profile.macros  # MACROG5 of a key without a macro
    assert any(n.startswith("T14: no key chosen") for n in slot_3.notes)
    only = windows.import_dir(vendor_dir(tmp_path / "one", {"profile2.PROF": SINGLE_KEY}, config=None, library=()))
    assert only.profiles[0].notes == ["Profile0.prof missing: empty"] and not only.profiles[0].profile.keys
    assert only.notes == [] and only.profiles[2].profile.keys


@pytest.mark.parametrize("option, lights, note", [
    ("LIGHTSTYLE=1\nWASDLIGHT=1\nDIRECTLIGHT=1\nNUMBERLIGHT=0\nTt=1", (0, 0, "off", "pulse"),
     "lights on Windows: level 1 (level I lights nothing); in the set: wasd 0, arrows 0, keypad off, logo pulse"),
    ("LIGHTSTYLE=4\nWASDLIGHT=1\nDIRECTLIGHT=1\nNUMBERLIGHT=1\nTt=0", (3, 3, 3, "off"),
     "lights on Windows: level 4; in the set: wasd 3, arrows 3, keypad 3, logo off"),
    ("LIGHTSTYLE=7\nWASDLIGHT=1", None, "lights on Windows: LIGHTSTYLE '7' not known, not imported"),
    ("WASDLIGHT=1", None, "lights on Windows: no LIGHTSTYLE, not imported"),
])
def test_lights(tmp_path, option, lights, note):
    result = windows.import_dir(vendor_dir(tmp_path / "d", {"Profile0.prof": SINGLE_KEY},
                                           config=f"[LIGHTOPTION]\n{option}\n", library=()))
    assert note in result.notes
    assert result.lights == (dict(enumerate(lights)) if lights else None)


PROFILE = """\
[ALTERNATE_PROFILE]
PREKEY=1
NEXTKEY=255
[BUTTONCONFIG0]
FunID=32
Mappinkey=255
[BUTTONCONFIG1]
FunID=32
Mappinkey=255
[BUTTONCONFIG2]
FunID=16
Mappinkey=255
SingleKey=0
[BUTTONCONFIG3]
FunID=48
Mappinkey=255
[BUTTONCONFIG12]
FunID=16
Mappinkey=37
SingleKey=20
[BUTTONCONFIG13]
FunID=32
Mappinkey=94
[MACROG0]
RepeatOption=4
RepeatTimes=7
MacroName=m
Macro=1401FF011400FF00ABCD
MacroLength=4
[MACROG1]
RepeatOption=2
MacroName=m
Macro=1601FF011600
MacroLength=3
[MACROG13]
RepeatOption=3
MacroName=
Macro=FF0AEE02
MacroLength=2
[MAXTRIXSWAPKEY94]
ISCHANGED=1
CURKEY=87
ASSKEY=136
[MAXTRIXSWAPKEY95]
ISCHANGED=1
CURKEY=127
ASSKEY=62
[MAXTRIXSWAPKEY90]
ISCHANGED=1
CURKEY=116
ASSKEY=30
[MAXTRIXSWAPKEY97]
ISCHANGED=1
CURKEY=0
ASSKEY=30
"""


def test_handmade_profile(tmp_path):
    (tmp_path / "PROFILE1.PROF").write_bytes(PROFILE.replace("\n", "\r\n").encode("cp1252"))
    result = windows.import_dir(tmp_path)
    imported = result.profiles[1]
    p = imported.profile
    assert result.profiles[0].notes == ["Profile0.prof missing: empty"]
    assert p.iss == {U("leftctrl"): 1}  # PREKEY: the lower of the other slots
    assert p.keys[parse_key("T1")] == MacroRef("m", 7)
    assert p.macros["m"].events == [Press(U("a")), Delay(50), Release(U("a")), Delay(0)]  # cut at MacroLength
    assert p.keys[parse_key("T2")] == MacroRef("m-2", "hold")
    assert parse_key("T3") not in p.keys and parse_key("T4") not in p.keys
    assert parse_key("space") not in p.keys  # T14: only a delay and an action
    notes = "\n".join(imported.notes)
    assert "T3: single key with no key chosen" in notes
    assert "T4: unknown function 48, dropped" in notes
    assert "T13 (tab): single key a on a standard key, made a remap" in notes
    assert "macro 'space': predefined actions dropped: 1" in notes
    assert "T14 (space): macro 'space' has no key events left, dropped" in notes
    # remaps: the key by the number of the section (Menu has code 00, keypad Enter 74), ASSKEY a US key
    # of the drawing (62 = 3e, the comma)
    assert p.remaps == {parse_key("tab"): U("a"), parse_key("space"): U("leftctrl"), parse_key("rightalt"): U("comma"),
                        parse_key("kpenter"): U("x"), parse_key("compose"): U("x")}
    assert not check_profile(p, slot=2)[0].errors


def test_errors(tmp_path, windows_dir):
    with pytest.raises(windows.VendorFileError, match="not a directory"):
        windows.import_dir(tmp_path / "none")
    with pytest.raises(windows.VendorFileError, match="no Profile0.prof"):
        windows.import_dir(tmp_path)
    with pytest.raises(windows.VendorFileError, match="no key table"):
        windows.import_dir(windows_dir, "de")


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.chdir(tmp_path)
    return tmp_path / "cfg" / "mekatronik"


def test_cli_import_then_check(config, windows_dir, capsys):
    assert main(["import-windows", str(windows_dir), "--layout", "it"]) == 0
    out = capsys.readouterr().out
    assert "set 'windows' (mekatronik apply-set windows)" in out
    assert "macro 'euro': AltGr recorded by Windows" in out
    for slot in (1, 2, 3):
        path = config / "profiles" / f"windows-{slot}.toml"
        profile, report = load_profile(path)
        assert not report.errors and profile.name == f"windows-{slot}"
    assert (config / "profiles" / "windows-1.toml").read_text().startswith("# T3: launches the Windows program")
    assert '[lights]\nwasd = "pulse"\narrows = "off"\nkeypad = "off"\nlogo = "off"' in (
        config / "sets" / "windows.toml").read_text()
    assert main(["check", "windows"]) == 0
    assert "lights: wasd pulse, arrows off, keypad off, logo off\n" in capsys.readouterr().out
    before = (config / "sets" / "windows.toml").read_text()
    assert main(["import-windows", str(windows_dir)]) == 1
    assert "windows-1.toml exists: not overwritten" in capsys.readouterr().err
    assert (config / "sets" / "windows.toml").read_text() == before
    assert main(["import-windows", str(windows_dir), "--name", "old", "-o", "out"]) == 0
    assert main(["check", "out/old.toml"]) == 0
    assert main(["import-windows", "nowhere"]) == 2
    assert main(["import-windows", str(windows_dir), "--name", "a/b"]) == 2
