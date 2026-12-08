# Command line

```
mekatronik new NAME [--from-slot N]        create a commented profile, or one read from slot N
mekatronik check PROFILE|SET [--slot N] [--bytes]   validate; show the tables as they would be written
mekatronik keys [--layout L]               key names
mekatronik list                            connected keyboards: USB port, firmware, active slot
mekatronik status                          active slot, lights, and which of your profiles each slot holds
mekatronik read --slot N [-o FILE]         a slot as a profile file
mekatronik monitor                         profile, mode, backlight and launch keys as they are pressed
mekatronik apply PROFILE --slot N [--activate]   write a profile to a slot, then read it back
mekatronik apply-set SET                   write the three slots of a set
mekatronik init [--slot N]...              the empty profile on the slots that were never written
mekatronik select N                        make slot N active
mekatronik mode normal|game                the work mode (the keyboard does not show it)
mekatronik light [ZONE=VALUE]... [--default|--restore]   show or set the lights
mekatronik import-windows DIR [--layout it]   profiles and a set from the Windows software's files
mekatronik driver [--repair|--restore|--new-ports on|off]   Windows only: the keyboard's driver
```

Without a command it shows this list; `--version` the version. Each command has `--help`.
Profiles and sets: [PROFILES.md](PROFILES.md). `driver`: [WINDOWS.md](WINDOWS.md#the-driver).

## Using the keyboard

The commands that use the keyboard take `--keyboard PORT` when more than one is connected, and `-v`
to show the requests and the replies (through the service: the calls). They go through the service
`mekatronikd` ([SERVICE.md](SERVICE.md)) when it is installed; `--direct` talks to the keyboard without it (development
with the uaccess udev rule, or root), and is refused while the service runs. The keyboard keeps
typing while it is read; a write takes about half a second for a small slot, 3 s for a long one
(after each table it waits until the keyboard has stored it), and releases all keys, so do not type
meanwhile. A write the keyboard refuses because it is still busy is done again (at most twice), and
says so. Before writing, the warnings of `check` are asked for (`-y` accepts them); after writing,
the slot is read back (`--no-verify` skips it). What was written, with the launch commands, is kept
in `~/.config/mekatronik/state.toml`. What cannot be read back: the Instant Shift keys, the launch
commands (they are on the computer), the repeat modes of slots 2 and 3, and the macros of a slot
holding more than 4096 bytes of macro data.

Keyboards have no serial number: `state.toml` tells them apart by USB port. While only one keyboard
is connected, it takes the newest lights and slot entries kept under any port, so moving it to
another port keeps them.

## Lights

The lights are global, not part of a profile. Zones: `wasd` (W, A, S, D, left Shift, left Ctrl,
Space), `arrows`, `keypad` (8, 4, 2, 6), each `off`, a level `0`-`3` (0 is dark, but follows the
backlight key) or `pulse`; `logo`, `pulse` or `off`; `keys=` sets the three key zones. Zones not
given stay as they are, `--default` starts from the power-on lights (keys 3, logo pulse):

```
mekatronik light keys=2 logo=off
mekatronik light --default arrows=pulse
```

The lights set are kept in `state.toml` (`light` and `status` notice what the backlight key changed
since). The keyboard forgets them when it loses power: `mekatronik light --restore` sends them
again. A set may hold them too, in a `[lights]` table with the same names (`apply-set` sends them
before the slots).
