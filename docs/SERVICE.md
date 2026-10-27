# Service and Mekatronik Agent

## Service

Interface 0 of the keyboard carries every key typed in Normal mode, and the USB device gives the
macros stored in it. So only a system service opens them: `mekatronikd`, running as the user
`mekatronik`, started when a keyboard is plugged in (and by the first call), ended a minute after
the last keyboard is unplugged. It answers on the D-Bus system bus (`io.github.davidedg.Mekatronik1`)
only to a user of the active session on the keyboard's seat (no ssh, no other user's session), then
asks polkit:

| Action (`io.github.davidedg.mekatronik.`) | What | Default |
|---|---|---|
| `status` | firmware, active slot, lights, which slots are written | yes |
| `read` | the profiles stored in the keyboard (macros included) | yes |
| `write` | write a profile, init a slot | the user's own password, kept five minutes (see below) |
| `control` | active profile, mode, lights | yes |
| `monitor` | profile, mode, backlight and launch key events | yes |

`linux/polkit-1/rules.d/` has two examples to copy to `/etc/polkit-1/rules.d/`: everything without
a password, or everything with it. In a terminal without a desktop agent, the CLI asks for the
password itself (`pkttyagent`). polkit keeps the password five minutes for the same process, and, as
sudo does, for the other programs started by the same shell in the same terminal: the next `apply`
from that terminal does not ask again.

A program of the user that runs outside any login session (Plasma starts the desktop's programs so)
counts as being in the user's display session, as polkit itself does. Anybody at the keyboard can
read and change the profiles stored in it, macros included: keep no secrets in macros.

The service passes on the keyboard's events (never the keys typed) to the programs that subscribe,
and only while their session is the active one: not the Instant Shift presses (they tell when the
left Shift or Ctrl is pressed).

## Mekatronik Agent

Mekatronik Agent (`mekatronik-agent`, started with the desktop) shows the profile, mode and
backlight changes, runs the program of a launch key (the command written with the profile, without a
shell), and sends the lights again when the keyboard has forgotten them (plugged in again) or
another user may have changed them (back to this session: then as kept, even if the backlight key
was used meanwhile). Its tray menu (either mouse button) starts the configuration program
(Configure: the package `mekatronik-gui`) and switches the profile and the mode, with a check mark
on the active ones (the mode is known once the mode key or the menu has set it). One runs in each
session: started again (from the menu), it says so and leaves. It starts with the desktop through
`/etc/xdg/autostart/Mekatronik.Agent.desktop`; to turn that off, untick "Start it when I log in" in
the configuration program's Settings, which writes `~/.config/autostart/Mekatronik.Agent.desktop`
with `Hidden=true` (Plasma's Autostart page lists only the entries of that folder). Without it the
keyboard works all the same: only launch keys, notifications and lights sent again are missing. The
icon needs a desktop with a StatusNotifierItem tray (Plasma, Xfce, LXQt, Cinnamon, GNOME with the
AppIndicator extension, waybar); without one, the notifications and the launch keys work all the
same. It does not run the launch keys while the screen is locked (anybody at the keyboard could),
unless `~/.config/mekatronik/settings.toml` says so (for a computer only one person uses):

```toml
[agent]
launch_when_locked = true
```

The tray icon is a keycap with a circuit M. `icons` in the same `[agent]` table chooses it; the
agent follows a change of the file at once:

| `icons` | |
|---|---|
| `"default"` (or nothing) | the line drawing in the colour of the panel's text on Plasma; elsewhere light lines |
| `"darktheme"` | light lines, for a dark theme |
| `"brighttheme"` | dark lines, for a bright theme |
| `"electronic1"` | a black keycap with blue and red traces |
