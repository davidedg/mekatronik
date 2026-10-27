"""The event string of a macro: `a` tap, `+a` press, `-a` release, `50ms` / `1.5s` delay.

Tokens are separated by spaces. `a 50ms b` = a down, a up, 50 ms, b down, b up.
"""
import re

from mekatronik.model.keys import KeyNameError, parse_target, usage_name
from mekatronik.model.profile import Delay, Press, Release

_DELAY_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|s)")


class EventSyntaxError(ValueError):
    pass


def parse_events(text):
    events = []
    for token in text.split():
        m = _DELAY_RE.fullmatch(token.lower())
        if m:
            value, unit = m.groups()
            ms = float(value) * (1000 if unit == "s" else 1)
            if ms != int(ms):
                raise EventSyntaxError(f"{token!r}: a delay is a whole number of milliseconds")
            events.append(Delay(int(ms)))
            continue
        sign, name = (token[0], token[1:]) if token[0] in "+-" and len(token) > 1 else ("", token)
        try:
            usage = parse_target(name)
        except KeyNameError as e:
            raise EventSyntaxError(str(e)) from None
        if sign != "-":
            events.append(Press(usage))
        if sign != "+":
            events.append(Release(usage))
    return events


def format_events(events):
    out, i = [], 0
    while i < len(events):
        ev = events[i]
        if isinstance(ev, Delay):
            out.append(f"{ev.ms}ms")
        elif isinstance(ev, Press) and i + 1 < len(events) and events[i + 1] == Release(ev.usage):
            out.append(usage_name(ev.usage))
            i += 1
        else:
            out.append(("+" if isinstance(ev, Press) else "-") + usage_name(ev.usage))
        i += 1
    return " ".join(out)
