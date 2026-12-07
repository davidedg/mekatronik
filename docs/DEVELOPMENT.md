# Development

Python 3.11 or later, [tomlkit](https://pypi.org/project/tomlkit/),
[pyusb](https://pypi.org/project/pyusb/) with libusb 1.0 (only for the commands that use the
keyboard); libxkbcommon and the xkb layouts for `text` macros and `keys --layout`; PyGObject with
libgudev for the service, its clients and the agent; PySide6 (not 6.12 on Python 3.11: it aborts
while painting) for the configuration program; pytest, pytest-qt, python-dbusmock and dbus-python
for the tests. No installation is needed to try it:

```
PYTHONPATH=src python3 -m mekatronik check tests/golden/20261021-075704-apply-a2-gamemode-f14.toml --slot 1 --bytes
PYTHONPATH=src python3 -m mekatronik.gui
python3 -m pytest
```

The commands and the programs go through the service when it is installed. Without it, `--direct`
(CLI, GUI, agent) opens the keyboard itself: as root, or with the development rule
`linux/udev/70-mekatronik.rules` in `/etc/udev/rules.d/`, which gives the keyboard to every program
of the logged-in user, interface 0 (every key typed) included. Never install it next to the
packages or the service rule. The other system files: [INSTALL.md](INSTALL.md#without-packages).

| Path | What |
|---|---|
| `src/mekatronik/protocol/` | the tables and requests as bytes |
| `src/mekatronik/model/` | profile model, key names, validation, profile <-> tables |
| `src/mekatronik/layouts/` | text <-> keys: libxkbcommon on Linux, the layout DLLs on Windows; files name layouts the xkb way, `klids.py` maps the Windows ones |
| `src/mekatronik/storage/` | profile and set files (read, and changed in place keeping comments), settings, state file |
| `src/mekatronik/transport/` | the keyboard: control requests with pyusb, notifications from hidraw, udev; the client of the service (`dbus.py`, `dbusapi.py`, the values in `wire.py`); WinUSB on Windows (`windriver.py`); the keyboards and their events for the agent and the GUI (`sources.py`) |
| `src/mekatronik/control/` | operations shared by the CLI, the GUI and the agent (lights, writing slots, identifying them) |
| `src/mekatronik/service/` | `mekatronikd`: D-Bus objects, a thread per keyboard, polkit and logind checks |
| `src/mekatronik/cli/` | the `mekatronik` command |
| `src/mekatronik/gui/` | `mekatronik-gui` (PySide6): the keyboard (mode, slots, bindings, lights), profiles (edited in place, imports), sets, settings |
| `src/mekatronik/agent/` | `mekatronik-agent` (GLib: tray icon and notifications over D-Bus) |
| `tests/fixtures/` | profile writes of the Windows vendor software, from USB captures |
| `tests/golden/` | the profiles those writes stand for |
| `tests/fake_keyboard.py` | a keyboard for the tests, with the replies of the firmware; it fails a test on the requests that hang the real one |
| `tools/gen_keytable.py` | regenerates `model/keytable.py` (HID usage -> Linux key names) from the running kernel |
| `tools/gen_icons.py` | draws the icons of `linux/icons/` (with `rsvg-convert`) |

## License

GPL-2.0-only (see `LICENSE`). `src/mekatronik/layouts/xkb.py` follows the method of
`src/gui/hwtextxkb.cpp` in [ckb-next-ddg](https://github.com/davidedg/ckb-next-ddg) (GPL-2.0).
