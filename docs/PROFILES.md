# Profiles and sets

A profile is a TOML file, by default in `~/.config/mekatronik/profiles/`:

```toml
schema = 1
name = "Gaming"

[keys]
T1 = { macro = "hello" }                 # T1-T12: the macro keys on the left
T2 = { macro = "hello", repeat = 3 }     # repeat: N times, "hold" or "toggle"
T8 = { key = "x" }                       # type another key (T keys only: else [remap])
f11 = { launch = "konsole" }             # any other key too (Game mode only, at most 8)

[remap]                                  # Game mode only
scrolllock = "leftctrl"
insert = "none"                          # types nothing

[iss]                                    # Instant Shift: hold a left modifier for another slot
leftshift = "next"

[macros.hello]
events = "+leftshift h -leftshift e l l o 50ms enter"   # or: text = "Hello" + layout = "us"
```

Key names are the Linux ones (`mekatronik keys` lists them, `--layout it` with the legends of a
layout), plus `T1`-`T12` and raw HID usages (`0x64`).

## Sets

A set (`~/.config/mekatronik/sets/`) gives the three slots their profiles in one go
(`apply-set`); a slot it does not name gets the empty profile:

```toml
schema = 1
name = "home"

[slots]
1 = "work"                               # a profile by name, or a file next to the set
2 = "gaming.toml"

[iss]                                    # Instant Shift of a slot, over its profile's
2 = { leftshift = 1, leftctrl = "none" } # a modifier given replaces the profile's; "none" turns it off

[lights]                                 # zones not given stay as they are
keys = 2
logo = "off"
```

Light zones and values: [CLI.md](CLI.md#lights).

## Size of the macros

A profile holds at most 16326 bytes of macro data: the largest size tried on the keyboard, which
the three slots held at once. Keys with the same macro share one copy of its data when the profile
would otherwise hold more than 4096 bytes of macro data, so that it can still be read back (`check`
shows both sizes).
`check`, `apply` and `apply-set` take `--disable-shared-macros` (a copy for each key, as the
vendor software) or `--force-shared-macros` (shared even when the profile is small).

## Launch keys and Windows

A launch key's data holds its key number, which the keyboard sends when the key is pressed; the
agent then runs the command of the slot. On Linux the agent knows the slot from the keyboard's own
notifications, also during an Instant Shift. Windows does not pass those on, so there a launch key
pressed while shifting would run the command of the active slot. With `--launch-slot-in-key` (or
the setting `launch_slot_in_key` in the `[keyboard]` table of `settings.toml`, Settings in the
configuration program) the slot is written in the key's data too, and the keyboard sends it back.

- **Linux: not needed** (off by default). Turn it on only for a keyboard also used on Windows (dual
  boot), so the slots written here behave right there.
- Windows: on by default.
- The agent understands both forms on either system; reading a slot (`read`, which profile a slot
  holds) accepts both, so changing the setting does not make written slots look different.
- The vendor software writes the key number alone. The keyboard does not store the command: the
  vendor software runs the programs of its own profile files, never the commands written by this
  tool. Launch keys written with the slot have not been tried with it.
- Only launch keys change: macros, single keys and lights are played by the keyboard itself, in the
  right slot.

## Profiles from Windows

`import-windows` reads a copy of `%APPDATA%\Thermaltake\MEKA` from Windows (`Profile0.prof` to
`Profile2.prof`) and writes the profiles `windows-1` to `windows-3` and the set `windows` (`--name`,
`-o DIR`; existing files are never overwritten). It prints what it translated or left out, and puts
the same notes at the top of each profile. The Windows software stores the keys of a macro as the
keys of a US keyboard: give `--layout it` for macros recorded on an Italian Windows layout (the only
other layout known), so that they press the keys that were pressed. Windows records AltGr as left
Ctrl + right Alt; the left Ctrl is dropped. Launch keys keep the Windows path of the program: change
it to a Linux command. The lights go into the set (`[lights]`). Not imported: the editor's macro
library, the mode.
