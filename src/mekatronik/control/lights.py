"""The current lights of a keyboard: kept in the state file, sent to the keyboard, and adopted when the
backlight key changed them (the keyboard forgets them when it loses power)."""
from mekatronik.model import lights
from mekatronik.storage import state
from mekatronik.transport import DeviceError, NotAnswering

RESTORE_TRIES = 3   # the kept lights changed by another program while they were being sent: send theirs


def current_lights(keyboard):
    """(lights kept in the state file or None, lights.Current, the `04` status) of a keyboard."""
    kept = state.lights(keyboard.port)
    status = keyboard.status()
    return kept, lights.current(kept["lights"] if kept else lights.DEFAULT, status), status


def send_lights(keyboard, zones, source, verify=True, on_retry=None, only_if=state.ANY):
    """The four `31`, read back with `04` (zones 0-2), then kept in the state file (with only_if: only
    when the kept lights are still those, see state.record_lights) -> whether they were kept."""
    try:
        keyboard.set_lights(zones, on_retry=on_retry)
        differs = keyboard.verify_lights(zones) if verify else []
    except NotAnswering as e:
        raise DeviceError(f"lights: {e}: unplug the keyboard and plug it back") from None
    except DeviceError as e:
        raise DeviceError(f"lights: {e}") from None
    if differs:
        raise DeviceError(f"lights: read back, the keyboard reports another level for {', '.join(differs)}: "
                          "send them again")
    return state.record_lights(keyboard.port, zones, source, only_if)


def restore(keyboard, verify=True, on_retry=None, key=True):
    """Send the lights kept for a keyboard again (`light --restore`) -> the lights sent, or None when
    none are kept. Changes of the backlight key since are kept (source "backlight key"), unless key is
    false (back from another user's session: the key was not this user's). When another program kept
    other lights meanwhile (the GUI, the CLI), those are sent instead."""
    for _ in range(RESTORE_TRIES):
        kept, now, _ = current_lights(keyboard)
        if kept is None:
            return None
        if key:
            zones = now.lights
            source = "backlight key" if now.change == lights.BACKLIGHT_KEY else kept["source"]
        else:
            zones, source = kept["lights"], kept["source"]
        if send_lights(keyboard, zones, source, verify, on_retry, only_if=kept):
            break
    return zones


def adopt_backlight(keyboard):
    """After the backlight key: read `04` and, when the change is the key's, keep the new levels (source
    "backlight key") -> the lights kept now, or None (none kept, or `04` reads something else)."""
    kept, now, _ = current_lights(keyboard)
    if kept is None or now.change != lights.BACKLIGHT_KEY:
        return None
    if not state.record_lights(keyboard.port, now.lights, "backlight key", only_if=kept):
        return None   # another program kept other lights meanwhile: theirs stay
    return now.lights
