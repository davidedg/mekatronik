# Windows

Windows 10 (1607 or later) and Windows 11, 64 bit. Tried on Windows 11 24H2 (English) and 26H2 (Italian).

## Install

Run `mekatronik-<version>-setup.exe` from the
[releases](https://github.com/davidedg/mekatronik/releases). It is not signed: Windows may show
"Windows protected your PC" for a downloaded file (**More info**, then **Run anyway**), and the
administrator prompt says "Unknown publisher". For the same reason an antivirus may warn about the
file, or about the programs it installs: compare the file's SHA-256 with the one in the release notes.

The installer:

- puts the programs in `C:\Program Files\Mekatronik` and **Mekatronik** (the configuration program)
  and **Mekatronik Agent** in the Start menu;
- sets the keyboard up on the USB port it is plugged into ([The driver](#the-driver));
- starts Mekatronik Agent, which from then on starts at every sign-in (turn that off in the
  configuration program, or in Settings > Apps > Startup).

Installing a newer version over an older one closes the running programs first.

A silent installation (`/VERYSILENT /SUPPRESSMSGBOXES`) does the same, and starts Mekatronik Agent
for the user at the desktop.
The agent never keeps administrator rights: started with them, it starts itself again without and
ends. Where nobody is signed in at a desktop (a deployment tool, a service), no agent is started:
it starts once the user opens **Mekatronik Agent** from the Start menu.

**The keyboard maker's software cannot stay installed.** Its driver sits under the keyboard also
while that software is closed. Mekatronik then refuses to start and says so: uninstall that
software (Settings > Apps), restart Windows, and start Mekatronik again.

## What differs from Linux

- There is no service and no password: **Mekatronik Agent** holds the keyboard for the signed-in
  user, and the configuration program and the command line go through it. While the agent is not
  running, the configuration program offers to start it, and the keyboard's media and launch keys do
  nothing.
- The tray icon opens its menu with either mouse button; profile, mode and backlight changes show
  for a moment at the bottom right of the screen.
- The keyboard does not tell Windows when its Normal/Game key is pressed. Mekatronik shows the mode
  last chosen in the tray menu or in the configuration program. With `mode_from_typing = true` under
  `[agent]` in `settings.toml`, the agent also follows the mode from the keys typed.
- Launch keys are written with their slot ([PROFILES.md](PROFILES.md#launch-keys-and-windows)).
- Profiles, sets and settings are in `%APPDATA%\Mekatronik`. The files are the same as on Linux.
- Keyboard layouts are the ones of Windows, under their Windows names.
- The command line is `"C:\Program Files\Mekatronik\mekatronik.exe"` (the folder is not added to
  `PATH`). The agent's log is `%LOCALAPPDATA%\Mekatronik\agent.log`.

## The driver

Mekatronik installs no driver of its own. It asks Windows to use **WinUSB**, a driver that comes
with Windows, for one part of the keyboard: the interface of its media keys (interface 1). Typing is
not touched. From then on the media keys are typed by Mekatronik Agent.

Windows remembers that choice **per USB port**. On a port where the keyboard was never set up, the
configuration program shows **Set up…** and the agent a notification; setting it up needs an
administrator (UAC prompt). With **Automatically set up keyboard on other USB ports** in the
Settings tab (or `driver --new-ports on`), a scheduled task of Windows does it by itself, within a
few seconds of plugging the keyboard in. The task runs the installed `mekatronik.exe driver --repair`
as SYSTEM; it is off unless you turn it on, an update leaves it as it is, and uninstalling removes
it.

The task starts when Windows sets a USB port up for the keyboard, which it does once per port.
So turning the choice on also sets up the keyboard that is connected, and makes Windows forget the
other ports where it knows the keyboard without WinUSB: they are new ports again the next time the
keyboard is plugged in. While the choice is on, `driver --repair` as administrator (an update runs
it) does that forgetting too; `-v` lists the ports.

```
mekatronik driver [-v] [--all]       the driver on each USB port, and whether new ports are set up
mekatronik driver --repair           WinUSB on the connected keyboards that lack it
mekatronik driver --new-ports on|off set new USB ports up by itself, or ask each time
mekatronik driver --restore          Windows' own driver back on every port (quit the agent first)
```

The last three ask for administrator rights.

## Third-party software

The Windows package brings along what the Linux packages take from the system: Python, Qt and Qt
for Python, libusb, PyUSB, tomlkit, PyWinRT, and PyInstaller's bootloader. The folder
`C:\Program Files\Mekatronik\licenses` holds their licences, and `THIRD-PARTY.txt` there lists them
with their versions and where their sources are; the About tab opens the folder.

## Remove

Settings > Apps > Installed apps > Mekatronik > Uninstall. It closes the programs, removes the
scheduled task, and gives the keyboard the driver of Windows back on every USB port: the media keys
work again without Mekatronik. Your profiles, sets and settings stay in `%APPDATA%\Mekatronik`.

The agent's start at sign-in is removed for the account that gave the administrator rights. Left
in another account, it does nothing: Windows skips an entry whose program is gone.
