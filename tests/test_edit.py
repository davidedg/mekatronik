"""Changing the user's files in place (the GUI): settings, profiles, sets; comments and spelling stay."""
import pytest

from mekatronik.model.keys import parse_key, parse_target
from mekatronik.model.profile import Launch, MacroRef, Press, Release, SingleKey
from mekatronik.storage import edit, settings, state
from mekatronik.storage.profiles import FileError, load_profile, load_set

SHIFT, CTRL, ALT = (parse_target(n) for n in ("leftshift", "leftctrl", "leftalt"))
PROFILE = '''\
# my gaming profile
schema = 1
name = "gaming"

[keys]
T1 = { macro = "hello" }   # greets
F12 = { macro = "hello", repeat = 3 }

[remap]
scrolllock = "leftctrl"  # Ctrl where nobody looks

[macros.hello]
# typed with care
events = "h i"

[macros.bye]
events = "b y e"
'''


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    root = tmp_path / "mekatronik"
    (root / "profiles").mkdir(parents=True)
    (root / "sets").mkdir()
    return root


def profile_file(config, name="gaming", text=PROFILE):
    path = config / "profiles" / f"{name}.toml"
    path.write_text(text)
    return path


def test_unique():
    assert edit.unique("a", set()) == "a"
    assert edit.unique("a", {"a"}) == "a-2"
    assert edit.unique("a-2", {"a", "a-2"}) == "a-3"
    assert edit.unique("photo-2023", {"photo-2023"}) == "photo-2023-2"


def test_settings_set_keeps_the_file(config):
    path = config / "settings.toml"
    path.write_text('# mine\n[agent]\nicons = "darktheme"  # dark panel\n')
    settings.set("keyboard", "lights_at_once", True)
    settings.set("keyboard", "lights_delay_ms", 800)
    settings.set("agent", "icons", "electronic1")
    text = path.read_text()
    assert "# mine" in text and "# dark panel" in text
    assert settings.get("agent", "icons") == "electronic1"
    assert settings.get("keyboard", "lights_at_once") is True
    assert settings.get("keyboard", "lights_delay_ms") == 800
    assert settings.get("keyboard", "share") == "auto"         # untouched: the default
    with pytest.raises(TypeError):
        settings.set("keyboard", "verify", "yes")


def test_key_functions_and_remaps(config):
    doc = edit.ProfileDocument(profile_file(config))
    doc.set_function(parse_key("T2"), SingleKey(parse_target("f13")))
    doc.set_function(parse_key("f12"), Launch("konsole"))          # the file spells it F12: kept
    doc.set_function(parse_key("scrolllock"), MacroRef("bye", "hold"))   # the remap goes
    doc.set_remap(parse_key("capslock"), parse_target("leftctrl"))
    doc.set_remap(parse_key("insert"), 0)
    doc.set_iss(SHIFT, "next")
    report = doc.save()
    assert not report.errors
    text = doc.path.read_text()
    assert "# my gaming profile" in text and "# greets" in text and "# typed with care" in text
    assert 'F12 = { launch = "konsole" }' in text                     # the file's spelling of the key
    profile, _ = load_profile(doc.path)
    assert profile.keys[parse_key("T2")] == SingleKey(parse_target("f13"))
    assert profile.keys[parse_key("scrolllock")] == MacroRef("bye", "hold")
    assert parse_key("scrolllock") not in profile.remaps
    assert profile.remaps == {parse_key("capslock"): parse_target("leftctrl"), parse_key("insert"): 0}
    assert profile.iss == {SHIFT: "next"}
    doc.set_remap(parse_key("capslock"), None)
    doc.set_remap(parse_key("insert"), None)
    doc.set_function(parse_key("T2"), None)
    doc.set_function(parse_key("scrolllock"), None)
    doc.set_iss(SHIFT, None)
    doc.save()
    profile, _ = load_profile(doc.path)
    assert not profile.remaps and not profile.iss and set(profile.keys) == {parse_key("T1"), parse_key("f12")}
    assert "remap" not in doc.doc and "iss" not in doc.doc


def test_macros(config):
    doc = edit.ProfileDocument(profile_file(config))
    assert doc.duplicate_macro("hello") == "hello-2"
    assert doc.duplicate_macro("hello") == "hello-3"
    assert doc.add_macro("bye") == "bye-2"
    assert doc.rename_macro("hello", "greet") == "greet"
    assert doc.rename_macro("bye", "greet") == "greet-2"             # taken: made unique
    doc.set_text("greet-2", "Ciao €", "it")
    doc.set_events("hello-2", [Press(parse_target("a")), Release(parse_target("a"))])
    assert doc.delete_macro("hello-3") == []
    doc.save()
    profile, report = load_profile(doc.path)
    assert not report.errors
    assert profile.keys[parse_key("T1")] == MacroRef("greet")       # the keys follow the rename
    assert profile.keys[parse_key("f12")] == MacroRef("greet", 3)
    assert list(profile.macros) == ["greet", "greet-2", "hello-2", "bye-2"]
    assert profile.macros["greet-2"].text == "Ciao €"
    assert "# typed with care" in doc.path.read_text()
    assert set(doc.delete_macro("greet")) == {"T1", "F12"}          # its keys do their own function
    other = edit.ProfileDocument(profile_file(config, "other", PROFILE.replace('name = "gaming"', 'name = "other"')))
    assert doc.copy_macros(other) == {"hello": "hello", "bye": "bye"}
    assert doc.copy_macros(other) == {"hello": "hello-3", "bye": "bye-3"}
    doc.save()
    profile, report = load_profile(doc.path)
    assert not report.errors and not profile.keys


SET = '''\
schema = 1
name = "home"   # the usual one
[slots]
1 = "gaming"
2 = "gaming.toml"
3 = "office"
[lights]
keys = 2        # dim
logo = "off"
'''


def test_set_document(config):
    path = config / "sets" / "home.toml"
    path.write_text(SET)
    doc = edit.SetDocument(path)
    doc.set_slot(3, "gaming")
    doc.set_light("wasd", 3)                 # `keys` spelled out first
    doc.set_light("logo", None)
    doc.set_iss(2, SHIFT, 1)
    doc.set_iss(2, ALT, 3)
    doc.set_iss(2, SHIFT, None)
    doc.save()
    pset, report = load_set(path)
    assert not report.errors, report.errors
    assert pset.slots[3] == "gaming"
    assert pset.lights == {0: 3, 1: 2, 2: 2}
    assert {slot: t for slot, t in pset.iss.items() if t} == {2: {ALT: 3}}   # the others: as in the profiles
    assert "# the usual one" in path.read_text()
    with pytest.raises(ValueError):
        doc.set_light("logo", 2)
    doc.set_iss(2, ALT, None)
    for zone in ("wasd", "arrows", "keypad"):
        doc.set_light(zone, None)
    doc.save()
    pset, _ = load_set(path)
    assert pset.iss is None and pset.lights is None


def test_files(config):
    first = edit.new_profile("photo")
    second = edit.new_profile("photo")
    assert (first.name, second.name) == ("photo.toml", "photo-2.toml")
    assert load_profile(second)[0].name == "photo-2"
    copy = edit.duplicate(profile_file(config))
    assert copy.name == "gaming-2.toml" and load_profile(copy)[0].name == "gaming-2"
    path = edit.write_profile_text("slot 1", "schema = 1\nname = \"x\"\n[keys]\n")
    assert path.name == "slot 1.toml" and load_profile(path)[0].name == "slot 1"
    edit.delete(path)
    assert not path.exists()
    with pytest.raises(FileError):
        edit.rename(first, "../x")


def test_rename_follows_sets_and_state(config):
    gaming = profile_file(config)
    (config / "sets" / "home.toml").write_text(SET)
    state.record("2-2", 1, "ok", profile="gaming", file=gaming.resolve())
    state.record("2-2", 2, "ok", profile="office", file=(config / "profiles" / "office.toml").resolve())
    edit.new_profile("play")
    new = edit.rename(gaming, "play")                        # taken: play-2
    assert new.name == "play-2.toml" and not gaming.exists()
    assert load_profile(new)[0].name == "play-2"
    pset, _ = load_set(config / "sets" / "home.toml")
    assert pset.slots == {1: "play-2", 2: "play-2.toml", 3: "office"}
    assert "# dim" in (config / "sets" / "home.toml").read_text()
    assert state.slot("2-2", 1)["file"] == str(new.resolve()) and state.slot("2-2", 1)["profile"] == "play-2"
    assert state.slot("2-2", 2)["profile"] == "office"


def test_tables_with_comments_stay(config):
    """A table emptied by the GUI stays while it holds comments (the template's explanations)."""
    path = edit.new_profile("fresh")
    doc = edit.ProfileDocument(path)
    capslock = parse_key("capslock")
    doc.set_remap(capslock, parse_target("leftctrl"))
    doc.set_remap(capslock, None)
    doc.set_iss(parse_target("leftshift"), 2)
    doc.set_iss(parse_target("leftshift"), None)
    text = doc.text()
    assert "# Game mode only: the key types another one" in text and "[remap]" in text and "[iss]" in text
    assert not doc.check()[1].errors
