"""The tray icon on the taskbar at the first start, not hidden.

Windows 11 hides the icon of a program it has not seen before: it goes to the hidden icon menu (^),
which may be turned off too (then the icon cannot be found at all). Explorer keeps one entry per
program under HKCU\\Control Panel\\NotifyIconSettings, made when the program's icon first appears;
its IsPromoted value is what Settings › Personalization › Taskbar › Other system tray icons switches.
At the first start of each executable the agent sets it once (the value not there yet: the user has never chosen), then
leaves it to the user. Not a documented interface: when the entry is not found nothing is done.
"""
import ctypes
import logging
import re
import sys
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger("mekatronik-agent")
SETTINGS = r"Control Panel\NotifyIconSettings"
MARKER_KEY, MARKER = r"Software\Mekatronik", "TrayIconShown"
TRIES, EVERY_MS = 30, 1000      # Explorer writes the entry soon after the icon appears


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


def known_folder(guid):
    """The path of a known folder ({GUID} as Explorer writes it), or None."""
    try:
        shell32, ole32 = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
        shell32.SHGetKnownFolderPath.argtypes = (ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p))
        ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
        folder = _GUID((ctypes.c_ubyte * 16)(*uuid.UUID(guid).bytes_le))
        path = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(path)):
            return None
        try:
            return path.value
        finally:
            ole32.CoTaskMemFree(path)
    except (OSError, ValueError):
        return None


def expand(path, folders=known_folder):
    """An ExecutablePath of NotifyIconSettings as a plain path ({GUID}\\rest -> the folder\\rest)."""
    found = re.match(r"(\{[0-9A-Fa-f-]{36}\})\\(.*)", path)
    if not found:
        return path
    folder = folders(found[1])
    return str(Path(folder) / found[2]) if folder else path


def entries():
    """(key name, executable path, IsPromoted or None) of every icon Explorer has seen."""
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETTINGS) as settings:
            for i in range(winreg.QueryInfoKey(settings)[0]):
                name = winreg.EnumKey(settings, i)
                with winreg.OpenKey(settings, name) as key:
                    try:
                        exe = winreg.QueryValueEx(key, "ExecutablePath")[0]
                    except FileNotFoundError:
                        continue
                    try:
                        promoted = winreg.QueryValueEx(key, "IsPromoted")[0]
                    except FileNotFoundError:
                        promoted = None
                found.append((name, exe, promoted))
    except FileNotFoundError:
        pass
    return found


def promote(executable=None):
    """True when the entry of executable (this process) was found: IsPromoted set if not there yet."""
    target = str(Path(executable or sys.executable)).casefold()
    for name, exe, promoted in entries():
        if expand(exe).casefold() != target:
            continue
        if promoted is None:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{SETTINGS}\{name}", 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "IsPromoted", 0, winreg.REG_DWORD, 1)
            log.info("tray icon put on the taskbar (%s)", exe)
        return True
    return False


def _done():
    """The executables whose entry the agent has set already (REG_MULTI_SZ, case-folded paths)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MARKER_KEY) as key:
            value, kind = winreg.QueryValueEx(key, MARKER)
            return set(value) if kind == winreg.REG_MULTI_SZ else set()
    except FileNotFoundError:
        return set()


def _mark(executable):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, MARKER_KEY) as key:
        winreg.SetValueEx(key, MARKER, 0, winreg.REG_MULTI_SZ, sorted(_done() | {executable}))


def show_at_first_start(later, tries=TRIES):
    """Once per user and executable: look for the entry every EVERY_MS (later(ms, fn) of the agent) until
    it is there."""
    executable = str(Path(sys.executable)).casefold()
    if executable in _done():
        return

    def attempt(left):
        try:
            if promote():
                _mark(executable)
                return
        except OSError as e:
            log.warning("tray icon: %s", e)
            return
        if left > 1:
            later(EVERY_MS, lambda: attempt(left - 1))
        else:
            log.info("tray icon: no entry of %s in %s", sys.executable, SETTINGS)
    later(EVERY_MS, lambda: attempt(tries))
