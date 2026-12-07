# Configuration program

`mekatronik-gui` (PySide6) does with the mouse what the commands do, on the same files; it keeps the
comments of the files it changes. One window per session (started again, it raises the window).

Writes to the keyboard ask first (the button works after two seconds) and show the warnings of
`check`; meanwhile the window says not to type.

## Keyboard

The mode; the three slots (which profile each holds; when the slot or the file changed since it was
written, the name written last in red), with Activate, Apply (a profile), Edit, Reset; Apply set.
Two views of the keys: **Bindings**, what the keys of the active slot do as read from the keyboard
(a tooltip on each), and **Lights**, changed on the keys (click or wheel) and sent with Apply lights
(or at once, Settings).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/keyboard-bindings-dark.png">
  <img alt="The Keyboard tab, Bindings" src="screenshots/keyboard-bindings-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/keyboard-lights-dark.png">
  <img alt="The Keyboard tab, Lights" src="screenshots/keyboard-lights-light.png">
</picture>

## Profiles

The files (New, Duplicate, Rename, Delete; Import from a slot or from the Windows files) and the
editor: Binding (the drawn keyboard: click a key, give it a macro, another key, a program or
nothing), Macros (key events, typed with a picker, a text, or recorded while the window has the
focus; or a text with a layout), Instant Shift, Check (the findings of `check`, the size). Changes
are written by Save; nothing in this tab writes to the keyboard.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/profile-binding-dark.png">
  <img alt="The profile editor, Binding" src="screenshots/profile-binding-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/profile-macros-dark.png">
  <img alt="The profile editor, Macros" src="screenshots/profile-macros-light.png">
</picture>

## Sets

The profile and the Instant Shift of each slot, and the set's lights on the drawn keyboard (hatched:
left as it is); every change is saved at once.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/sets-dark.png">
  <img alt="The Sets tab" src="screenshots/sets-light.png">
</picture>

## Settings

Keyboard layout of the legends and texts, shared macros, read back after writing, slot active
afterwards, lights, the slot in launch keys ([PROFILES.md](PROFILES.md#launch-keys-and-windows)); Mekatronik Agent (quit, start, start at login), launch keys when locked, tray
icon.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="screenshots/settings-dark.png">
  <img alt="The Settings tab" src="screenshots/settings-light.png">
</picture>
