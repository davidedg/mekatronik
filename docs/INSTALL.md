# Installation

Windows: [WINDOWS.md](WINDOWS.md). The rest of this page is about Linux.

Fedora 44 and later, from [Copr](https://copr.fedorainfracloud.org/coprs/davidedg/mekatronik/):

```
sudo dnf copr enable davidedg/mekatronik
sudo dnf install mekatronik
```

On Fedora Atomic (Silverblue, Kinoite, Bazzite...) add the repository file and install with
`rpm-ostree`, then reboot (or bake the packages into the image; `bootc usr-overlay` works too, until
the next boot):

```
sudo curl -o /etc/yum.repos.d/davidedg-mekatronik.repo \
  https://copr.fedorainfracloud.org/coprs/davidedg/mekatronik/repo/fedora-$(rpm -E %fedora)/davidedg-mekatronik-fedora-$(rpm -E %fedora).repo
rpm-ostree install mekatronik
```

Arch Linux, Debian 13, Ubuntu 26.04 and later: build the packages with the scripts of `packaging/`
(a container with podman, the tests included), then install them: see [PACKAGING.md](PACKAGING.md).

The package `mekatronik` installs everything; `mekatronik-hwdb` alone only keeps the keyboard's
notification codes from acting as keys (see [Without packages](#without-packages)).

Once installed, nothing else is needed: the user `mekatronik` exists, a keyboard already plugged in
gets the new rules at once and starts the service, and the menu has **Mekatronik** (the
configuration program) and **Mekatronik Agent** (it starts by itself at the next login). The first
write to the keyboard asks for your password. An upgrade restarts the service after the write
running, if any.

To remove it, remove the packages (`mekatronik-*`). The user `mekatronik` stays, as with every
`sysusers.d` user; your profiles, sets and settings stay in `~/.config/mekatronik/`.

## Without packages

`linux/` holds the files a package installs (a manual install uses `/etc` instead of `/usr/lib`, and
`/usr/local/share` instead of `/usr/share`, except for the polkit actions):

| File | Install to | Purpose |
|---|---|---|
| `udev/70-mekatronik.hwdb` | `/usr/lib/udev/hwdb.d/` | maps the keyboard's notification codes to `reserved`, so the desktop does not take the Normal/Game key for Sleep or Screen Lock, the profile keys for Back/Forward/Stop, and so on; useful even without the tool |
| `udev/70-mekatronik-service.rules` | `/usr/lib/udev/rules.d/` | the USB device and the hidraw nodes of interfaces 0 and 1 to the user `mekatronik` only, interface 2 (keys typed in Game mode) to root only, whatever later rules say; starts the service |
| `sysusers.d/mekatronik.conf` | `/usr/lib/sysusers.d/` | the user `mekatronik` |
| `systemd/mekatronikd.service` | `/usr/lib/systemd/system/` | the service (hardened) |
| `dbus-1/system.d/io.github.davidedg.Mekatronik1.conf` | `/usr/share/dbus-1/system.d/` | who may own the name and call it |
| `dbus-1/system-services/io.github.davidedg.Mekatronik1.service` | `/usr/share/dbus-1/system-services/` | starts the service on the first call |
| `polkit-1/actions/io.github.davidedg.mekatronik.policy` | `/usr/share/polkit-1/actions/` | the actions and their defaults |
| `polkit-1/rules.d/*.rules` | (examples) `/etc/polkit-1/rules.d/` | other defaults |
| `applications/Mekatronik.desktop` | `/usr/share/applications/` | the configuration program in the desktop's menu |
| `applications/Mekatronik.Agent.desktop` | `/usr/share/applications/` | the agent in the desktop's menu (to start it again after Quit) |
| `metainfo/io.github.davidedg.Mekatronik.metainfo.xml` | `/usr/share/metainfo/` | the configuration program in the software centres, offered when the keyboard is plugged in (AppStream) |
| `autostart/Mekatronik.Agent.desktop` | `/etc/xdg/autostart/` | starts the agent with the desktop |
| `icons/hicolor/` | `/usr/share/icons/hicolor/` | the application icon and the tray icons (run from the source tree, the agent takes them from here) |
| `udev/70-mekatronik.rules` | development only, never with the service rule | direct access for the logged-in user (`uaccess`): gives interface 0 to every program of the session |

After installing: `systemd-sysusers`, `systemd-hwdb update` (`--usr` when the hwdb lives in
`/usr/lib`), `udevadm control --reload`, `systemctl daemon-reload`, then reconnect the keyboard or
run `udevadm trigger`.
