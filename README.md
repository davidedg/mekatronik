# Mekatronik

Program the on-board macros, key remaps, profiles and lights of the **Thermaltake Tt eSPORTS MEKA
G-Unit** keyboard (`060b:5253`) on Linux and Windows.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/keyboard-bindings-dark.png">
  <img alt="The Keyboard tab: what each key of the active slot does" src="docs/screenshots/keyboard-bindings-light.png">
</picture>

## Features

- **Macros** on the twelve T keys, and on up to eight other keys in Game mode: typed with a key
  picker, recorded, or written as text in your keyboard layout; played once, N times, while held
  or toggled.
- **Remaps** and keys turned off (Game mode), T keys that type another key, keys that start a
  program.
- **Three profiles** in the keyboard, switched with its keys, with Instant Shift (hold a left
  modifier for another profile) or from the tray.
- **Sets**: the three profiles and the lights written in one go.
- **Lights**: the WASD, arrow and keypad zones and the logo.
- **Import** of the profiles of the Windows vendor software.
- A configuration program, a command line, and **Mekatronik Agent** in the tray: profile, mode and
  backlight changes, launch keys, lights sent again after a replug.
- On Linux only a system service opens the keyboard (it carries every key typed), and writing to
  it asks for your password. On Windows no driver is installed: Mekatronik uses one that comes with
  Windows.

## Install

Fedora 44 and later, from [Copr](https://copr.fedorainfracloud.org/coprs/davidedg/mekatronik/):

```
sudo dnf copr enable davidedg/mekatronik
sudo dnf install mekatronik
```

Fedora Atomic (Silverblue, Kinoite, Bazzite...), Arch Linux, Debian, Ubuntu, and installing without
packages: [docs/INSTALL.md](docs/INSTALL.md).

Windows 10 and 11: the installer `mekatronik-<version>-setup.exe` from the
[releases](https://github.com/davidedg/mekatronik/releases); see [docs/WINDOWS.md](docs/WINDOWS.md).

Then start **Mekatronik** from the menu. Mekatronik Agent starts by itself at the next login.

## Use

The configuration program shows what each key of the active profile does, edits profiles and sets,
and writes them to the keyboard.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/profile-binding-dark.png">
  <img alt="The profile editor: a macro on T3, played while held" src="docs/screenshots/profile-binding-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/keyboard-lights-dark.png">
  <img alt="The lights, changed on the keys" src="docs/screenshots/keyboard-lights-light.png">
</picture>

Profiles are TOML files in `~/.config/mekatronik/profiles/` (`%APPDATA%\Mekatronik\profiles` on
Windows), shared with the command line:

```toml
schema = 1
name = "Gaming"

[keys]
T1 = { macro = "hello" }
T8 = { key = "x" }
f11 = { launch = "konsole" }

[remap]
scrolllock = "leftctrl"

[macros.hello]
events = "+leftshift h -leftshift e l l o 50ms enter"
```

```
mekatronik status                    which profile each slot holds, the lights
mekatronik apply gaming --slot 2     write a profile to a slot, then read it back
mekatronik apply-set home            write the three slots at once
mekatronik light keys=2 logo=off     set the lights
mekatronik import-windows DIR        profiles from the Windows software's files
```

## Documentation

| Page | |
|---|---|
| [INSTALL.md](docs/INSTALL.md) | packages, Fedora Atomic, other distributions, without packages, removal |
| [WINDOWS.md](docs/WINDOWS.md) | Windows: the installer, what differs, the driver, removal |
| [GUI.md](docs/GUI.md) | the configuration program |
| [PROFILES.md](docs/PROFILES.md) | profile and set files, key names, macros, import from Windows |
| [CLI.md](docs/CLI.md) | the commands, writing and reading the keyboard, lights |
| [SERVICE.md](docs/SERVICE.md) | the service and its permissions, Mekatronik Agent, settings |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | running from the source tree, tests, code layout |
| [PACKAGING.md](docs/PACKAGING.md) | building the packages, releases |

Tried on a keyboard with firmware 1.35. The USB protocol, as observed, is documented in
[mekatronik-protocol](https://github.com/davidedg/mekatronik-protocol).

## License

GPL-2.0-only (see [LICENSE](LICENSE)). The Windows package also holds other software, under its own
licences: [docs/WINDOWS.md](docs/WINDOWS.md#third-party-software).

Not affiliated with Thermaltake. This software was written with AI assistance.
