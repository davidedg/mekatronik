"""Media keys given back to Windows. With WinUSB on interface 1 no HID driver reads the consumer reports,
so the agent re-sends them as the virtual keys Windows' own consumer handling makes (SendInput,
extended keys, down then up as the report says). The keyboard sends one report while a key is held;
Windows' own handling repeats volume up and down, so the agent does too, with the keyboard delay and
speed of the user's settings.

A report is 4 bytes: two 16-bit little-endian consumer usages, the keys held now (report descriptor:
Consumer Control, 2 x 16 bit). The launch keys' `fd nn` never reaches here (winsources).
"""
import ctypes
import logging
import threading
from ctypes import wintypes

log = logging.getLogger("mekatronik-agent")

# consumer usage -> virtual key
VK = {0xE9: 0xAF, 0xEA: 0xAE, 0xE2: 0xAD,                  # volume up, down, mute
      0xCD: 0xB3, 0xB5: 0xB0, 0xB6: 0xB1, 0xB7: 0xB2,      # play/pause, next, previous, stop
      0x18A: 0xB4, 0x183: 0xB5, 0x194: 0xB6, 0x192: 0xB7,  # mail, media select, app 1, app 2
      0x221: 0xAA, 0x223: 0xAC, 0x224: 0xA6, 0x225: 0xA7,  # browser search, home, back, forward
      0x226: 0xA9, 0x227: 0xA8, 0x22A: 0xAB}               # browser stop, refresh, favorites
REPEATED = {0xAF, 0xAE}                                    # volume up, down


def usages(report):
    """The usages a report holds (0 = none)."""
    return {u for u in (report[i] | report[i + 1] << 8 for i in range(0, len(report) - 1, 2)) if u}


def changes(held, report):
    """(the usages held after the report, [(virtual key, up)] to send)."""
    now = usages(report)
    keys = [(VK[u], False) for u in sorted(now - held) if u in VK]
    keys += [(VK[u], True) for u in sorted(held - now) if u in VK]
    return now, keys


ULONG_PTR = ctypes.c_size_t
INPUT_KEYBOARD, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 1, 0x1, 0x2


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):     # the largest member: sizes the union as Windows expects
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


class MediaKeys:
    """feed(report) from the reader's thread (one keyboard each)."""

    def __init__(self, send=None, timing=None):
        """timing() -> (delay, period) in seconds of the repeat (default: the user's keyboard settings)."""
        self.held = set()
        self.send = send or _send_input
        self.timing = timing or keyboard_timing
        self._repeat = None      # (virtual key, Event to stop it)

    def feed(self, report):
        self.held, keys = changes(self.held, report)
        for vk, up in keys:
            if self._repeat and (up or vk in REPEATED):
                self._repeat[1].set()
                self._repeat = None
            self.send(vk, up)
            if not up and vk in REPEATED:
                self._start_repeat(vk)
        unknown = usages(report) - set(VK)
        if unknown:
            log.info("consumer usages with no key: %s", ", ".join(f"{u:03x}" for u in sorted(unknown)))

    def _start_repeat(self, vk):
        stop = threading.Event()
        delay, period = self.timing()

        def repeat():
            wait = delay
            while not stop.wait(wait):
                self.send(vk, False)
                wait = period
        self._repeat = (vk, stop)
        threading.Thread(target=repeat, name="media key repeat", daemon=True).start()

    def close(self):
        if self._repeat:
            self._repeat[1].set()
            self._repeat = None


SPI_GETKEYBOARDSPEED, SPI_GETKEYBOARDDELAY = 0x0A, 0x16


def keyboard_timing():
    """(delay, period) of the key repeat in Control Panel's keyboard settings: delay 0-3 is 250-1000 ms,
    speed 0-31 is about 2.5-30 repeats a second."""
    user32 = ctypes.WinDLL("user32")
    delay, speed = wintypes.UINT(1), wintypes.DWORD(31)
    user32.SystemParametersInfoW(SPI_GETKEYBOARDDELAY, 0, ctypes.byref(delay), 0)
    user32.SystemParametersInfoW(SPI_GETKEYBOARDSPEED, 0, ctypes.byref(speed), 0)
    return 0.25 * (min(delay.value, 3) + 1), 1 / (2.5 + min(speed.value, 31) * 27.5 / 31)


_user32 = None


def _send_input(vk, up):
    global _user32
    if _user32 is None:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
        _user32.SendInput.restype = wintypes.UINT
    event = _INPUT(type=INPUT_KEYBOARD)
    event.u.ki = _KEYBDINPUT(wVk=vk, dwFlags=KEYEVENTF_EXTENDEDKEY | (KEYEVENTF_KEYUP if up else 0))
    if not _user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT)):
        log.warning("media key %02x not sent (error %d)", vk, ctypes.get_last_error())
