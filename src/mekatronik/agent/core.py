"""What the agent does with the keyboard's events, without the desktop (tray and notifications: main.py).

- A keyboard appears (also at start, and when the service starts again): when it is the only one, it
  takes the newest lights and slots kept under any port (it may have been moved: state.follow). Then,
  as when this session becomes the active one again (another user may have changed the lights
  meanwhile), the kept lights are sent again (`mekatronik light --restore`); the keyboard forgets them
  when it loses power.
- The backlight key: its new levels are kept (source "backlight key"), once the key rests.
- A launch key: the command kept in the state file for that slot and key runs, without a shell; not
  while the screen is locked (anybody at the keyboard could run them), unless the user's settings say
  `launch_when_locked = true` (a computer only one person uses).
- Profile, mode and backlight changes: a desktop notification; the active slot and the mode are kept
  for the menu (the mode is unknown until the mode key or the menu sets it).
"""
import logging
import shlex
import subprocess

from mekatronik.control import lights as control_lights
from mekatronik.model import lights
from mekatronik.storage import settings, state
from mekatronik.storage.profiles import FileError
from mekatronik.transport import Gone

log = logging.getLogger("mekatronik-agent")
BACKLIGHT_REST_MS = 300   # a sweep of the backlight key gives a notification per level within a second
LEVELS = {0: "off", 1: "1", 2: "2", 3: "3", 4: "pulse"}


def command_argv(command):
    """A launch command as kept in the state file -> the argv to run (split as a POSIX shell would,
    run without one). Windows passes the command line on as it is (agent/win/launch.py)."""
    argv = shlex.split(command)
    if not argv:
        raise ValueError("empty command")
    return argv


def run_detached(argv):
    """Start a program on its own (new session, no terminal), not waited for."""
    subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)


class Agent:
    def __init__(self, notify, background, later, locked, run=run_detached, changed=lambda port: None,
                 parse=command_argv):
        """notify(title, text, kind=None): a desktop notification (one of a kind replaces the last);
        background(fn, done): fn() in a worker thread, then done(result, error) back in the main loop;
        later(ms, fn) -> a cancel function; locked() -> is the screen locked (None: cannot tell);
        run(parse(command)) starts a launch command (parse raises ValueError for a bad one);
        changed(port): the active slot or the mode of a keyboard changed (the menu)."""
        self.notify, self.background, self.later, self.locked, self.run = notify, background, later, locked, run
        self.changed, self.parse = changed, parse
        self.keyboards = {}       # port -> keyboard (transport interface)
        self.pending = {}         # port -> cancel the waiting backlight adoption
        self.active = {}          # port -> active slot, when known
        self.modes = {}           # port -> "normal" or "game", when known

    def added(self, keyboard, key=True):
        """key false: given back after another user's session (Windows), whose backlight key was not ours."""
        self.keyboards[keyboard.port] = keyboard
        self.restore(keyboard, follow=len(self.keyboards) == 1, key=key)

        def read():
            mode = keyboard.mode() if hasattr(keyboard, "mode") else None
            return keyboard.active_profile(), mode

        def done(result, error):
            if error or self.keyboards.get(keyboard.port) is not keyboard:
                return
            self.active[keyboard.port] = result[0]
            if result[1] in ("normal", "game"):
                self.modes[keyboard.port] = result[1]
            self.changed(keyboard.port)
        self.background(read, done)

    def removed(self, port):
        self.keyboards.pop(port, None)
        self.active.pop(port, None)
        self.modes.pop(port, None)
        cancel = self.pending.pop(port, None)
        if cancel:
            cancel()

    def session_active(self):
        """Back from another user's session: the lights as kept, the backlight key meanwhile was not ours."""
        for keyboard in list(self.keyboards.values()):
            self.restore(keyboard, key=False)

    def restore(self, keyboard, follow=False, key=True):
        def send():
            if follow:
                taken = state.follow(keyboard.port)
                if taken:
                    log.info("keyboard on port %s: taken from other ports: %s", keyboard.port, ", ".join(taken))
            return control_lights.restore(keyboard, key=key)

        def done(zones, error):
            if isinstance(error, Gone):     # unplugged meanwhile: its removal follows, nothing to tell
                log.info("lights of the keyboard on port %s not sent: %s", keyboard.port, error)
            elif error:
                log.warning("lights of the keyboard on port %s: %s", keyboard.port, error)
                self.notify("MEKA G-Unit", f"Lights not sent: {error}")
            elif zones:
                log.info("lights of the keyboard on port %s sent again: %s", keyboard.port, lights.describe(zones))
        self.background(send, done)

    def event(self, port, kind, value, slot=None):
        """A notification of the keyboard on port: kind profile/mode/backlight/launch."""
        keyboard = self.keyboards.get(port)
        if kind == "profile":
            self.notify("MEKA G-Unit", f"Profile {value}", "profile")
            self.active[port] = value
            self.changed(port)
        elif kind == "mode":
            self.notify("MEKA G-Unit", f"{str(value).capitalize()} mode", "mode")
            self.modes[port] = value
            self.changed(port)
        elif kind == "backlight":
            self.notify("MEKA G-Unit", f"Backlight {LEVELS.get(value, value)}", "backlight")
            if keyboard is not None:
                self._adopt_later(keyboard)
        elif kind == "launch":
            self.launch(port, slot, value)

    def mode_known(self, port, mode):
        """The mode found out, not changed (Windows: the first typing seen): for the menu, no notification."""
        if port in self.keyboards:
            self.modes[port] = mode
            self.changed(port)

    def _adopt_later(self, keyboard):
        cancel = self.pending.pop(keyboard.port, None)
        if cancel:
            cancel()

        def adopt():
            self.pending.pop(keyboard.port, None)
            self.background(lambda: control_lights.adopt_backlight(keyboard),
                            lambda zones, error: error and log.warning("backlight key: %s", error))
        self.pending[keyboard.port] = self.later(BACKLIGHT_REST_MS, adopt)

    def _may_launch(self, key):
        try:
            if settings.get("agent", "launch_when_locked"):
                return True
        except FileError as e:
            log.warning("%s", e)
            self.notify("MEKA G-Unit", f"Launch key {key} not run: {e}")
            return False
        locked = self.locked()
        if locked is None:
            self.notify("MEKA G-Unit", f"Launch key {key} not run: cannot tell whether the screen is locked "
                                       "(launch_when_locked in settings.toml runs it anyway)")
        elif locked:
            log.info("launch key %s not run: the screen is locked", key)
        return locked is False

    def launch(self, port, slot, key):
        if not self._may_launch(key):
            return
        try:
            entry = state.slot(port, slot) if slot else None
        except FileError as e:
            entry, problem = None, str(e)
        else:
            problem = None
        command = (entry or {}).get("launch", {}).get(str(key))
        if not command:
            problem = problem or (f"no command kept for launch key {key} of slot {slot} (write the profile "
                                  "with mekatronik apply)")
            log.warning("%s", problem)
            self.notify("MEKA G-Unit", problem)
            return
        try:
            self.run(self.parse(command))
            log.info("launch key %s of slot %s: %s", key, slot, command)
        except (OSError, ValueError) as e:
            message = f"Launch key {key}: cannot run {command!r}: {getattr(e, 'strerror', None) or e}"
            log.warning("%s", message)
            self.notify("MEKA G-Unit", message)
