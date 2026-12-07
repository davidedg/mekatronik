"""The commented profile file written by `mekatronik new`."""
import sys

import tomlkit

TEMPLATE = '''\
# MEKA G-Unit profile. Check it with: mekatronik check @FILE@
# Key names are the Linux ones (see `mekatronik keys`), plus T1-T12 and raw HID usages (0x64).
schema = 1
name = @NAME@

[keys]
# T1-T12: the macro keys on the left. Any other key can get a function too: the tool gives it one
# of the slots T13-T20 (at most 8 keys), and it works in Game mode only.
#   T1 = { macro = "hello" }                  run a macro once
#   T2 = { macro = "hello", repeat = 3 }      repeat: 3 (times) | "hold" (while held) | "toggle"
#   T3 = { key = "f13" }                      type one other key (T keys only: else [remap])
#   T4 = { launch = "@LAUNCH@" }@PAD@run a program (needs the Mekatronik agent running)
#   f12 = { macro = "hello" }                 a standard key as macro key (Game mode only)
T1 = { macro = "hello" }

[remap]
# Game mode only: the key types another one, or nothing.
#   scrolllock = "leftctrl"
#   insert = "none"

[iss]
# Instant Shift: hold a LEFT modifier to use the T keys of another slot.
# A slot number (1-3), or "next" / "prev" counted from the slot the profile is written to.
#   leftshift = "next"
#   leftctrl = "prev"

[macros.hello]
# events: "a" tap, "+a" press, "-a" release, "50ms" / "1.5s" delay (multiples of 50 ms).
events = "+leftshift h -leftshift e l l o 50ms enter"
# Or a text, typed with a keyboard layout of the system:
#   text = "Hello!"
#   layout = "us"
'''


def render(name, file):
    launch = "notepad.exe" if sys.platform == "win32" else "konsole"
    return (TEMPLATE.replace("@NAME@", tomlkit.item(name).as_string()).replace("@FILE@", file)
            .replace("@LAUNCH@", launch).replace("@PAD@", " " * (22 - len(launch))))
