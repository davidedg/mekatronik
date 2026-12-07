"""This user's Windows session, seen from a hidden window of the agent: the lock state (launch keys are
not run on a locked screen), a switch to another user and back (the keyboard is given up meanwhile:
WinUSB lets one process have it, and the other user's agent may take it), suspend and resume, the
typing's interface (the mode, an option), and a second start of the agent (one per session)."""
import ctypes
import logging
from ctypes import wintypes

from PySide6.QtWidgets import QWidget

log = logging.getLogger("mekatronik-agent")
WINDOW_TITLE = "Mekatronik Agent"
MUTEX = "Local\\io.github.davidedg.Mekatronik.Agent"
ERROR_ALREADY_EXISTS = 183
WM_APP = 0x8000
WM_ACTIVATE_AGENT = WM_APP + 1
WM_INPUT, WM_POWERBROADCAST, WM_WTSSESSION_CHANGE = 0x00FF, 0x0218, 0x02B1
PBT_APMSUSPEND, PBT_APMRESUMEAUTOMATIC = 0x4, 0x12
WTS_CONSOLE_CONNECT, WTS_CONSOLE_DISCONNECT, WTS_SESSION_LOCK, WTS_SESSION_UNLOCK = 1, 2, 7, 8
RIDEV_REMOVE, RIDEV_INPUTSINK = 0x1, 0x100
RID_HEADER, RIDI_DEVICENAME = 0x10000005, 0x20000007
KEYBOARD_INTERFACES = {"MI_00": "normal", "MI_02": "game"}   # the interface that types in each mode (tested)
KEYBOARD_ID = "VID_060B&PID_5253"


def mode_of_device(name):
    """The mode a typing device of the keyboard means (Raw Input device name), else None."""
    name = name.upper()
    if KEYBOARD_ID not in name:
        return None
    return next((mode for interface, mode in KEYBOARD_INTERFACES.items() if f"&{interface}" in name), None)


class _WTSINFOEX_LEVEL1(ctypes.Structure):     # WTSINFOEX_LEVEL1_W up to SessionFlags, then a LARGE_INTEGER
    _fields_ = [("SessionId", wintypes.ULONG), ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG),
                ("WinStationName", wintypes.WCHAR * 33), ("UserName", wintypes.WCHAR * 21),
                ("DomainName", wintypes.WCHAR * 18), ("LogonTime", ctypes.c_longlong)]


class _WTSINFOEX(ctypes.Structure):     # WTSINFOEXW: the union holds 64-bit members, so it starts at offset 8
    _fields_ = [("Level", wintypes.DWORD), ("Data", _WTSINFOEX_LEVEL1)]


def locked():
    """Is this session's screen locked? None: cannot tell."""
    try:
        wts = ctypes.WinDLL("wtsapi32")
        wts.WTSQuerySessionInformationW.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD))
        wts.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
        buffer, size = ctypes.c_void_p(), wintypes.DWORD()
        if not wts.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(buffer), ctypes.byref(size)):
            return None      # 25: WTSSessionInfoEx; 0xFFFFFFFF: this session
        try:
            info = _WTSINFOEX.from_address(buffer.value)
            return {0: True, 1: False}.get(info.Data.SessionFlags) if info.Level == 1 else None
        finally:
            wts.WTSFreeMemory(buffer)
    except OSError:
        return None


_mutex = None


def first_instance():
    """Is this the session's only agent? (kept until the process ends)"""
    global _mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _mutex = kernel32.CreateMutexW(None, False, MUTEX)
    return not (_mutex and ctypes.get_last_error() == ERROR_ALREADY_EXISTS)


def activate_first():
    """Tell the agent already running that it was started again (it says where it is)."""
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    user32.FindWindowW.restype = wintypes.HWND
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    hwnd = user32.FindWindowW(None, WINDOW_TITLE)
    return bool(hwnd and user32.PostMessageW(hwnd, WM_ACTIVATE_AGENT, 0, 0))


class _RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT), ("dwFlags", wintypes.DWORD),
                ("hwndTarget", wintypes.HWND)]


class _RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD), ("hDevice", wintypes.HANDLE),
                ("wParam", wintypes.WPARAM)]


class SessionWindow(QWidget):
    """Never shown. on_*: callables run in the main thread; on_mode(mode) only while typing is watched."""

    def __init__(self, on_lock=None, on_away=None, on_back=None, on_suspend=None, on_resume=None, on_activate=None,
                 on_mode=None):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.on_lock, self.on_away, self.on_back = on_lock, on_away, on_back
        self.on_suspend, self.on_resume, self.on_activate, self.on_mode = on_suspend, on_resume, on_activate, on_mode
        self.hwnd = int(self.winId())   # the native window, hidden
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.RegisterRawInputDevices.argtypes = (ctypes.POINTER(_RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT)
        self.user32.GetRawInputData.argtypes = (wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
                                                ctypes.POINTER(wintypes.UINT), wintypes.UINT)
        self.user32.GetRawInputDeviceInfoW.argtypes = (wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
                                                       ctypes.POINTER(wintypes.UINT))
        self.devices = {}       # raw input device handle -> mode or None
        self.watching = False
        wts = ctypes.WinDLL("wtsapi32")
        wts.WTSRegisterSessionNotification.argtypes = (wintypes.HWND, wintypes.DWORD)
        if not wts.WTSRegisterSessionNotification(self.hwnd, 0):    # NOTIFY_FOR_THIS_SESSION
            log.warning("session changes will not be seen (user switch, lock)")

    def watch_typing(self, on):
        """The typing's interface tells the mode (Raw Input sink: also while other windows have the focus)."""
        if on == self.watching:
            return
        device = _RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK if on else RIDEV_REMOVE, self.hwnd if on else None)
        if not self.user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(_RAWINPUTDEVICE)):
            log.warning("typing not watched (error %d)", ctypes.get_last_error())
            return
        self.watching = on

    def _mode(self, handle):
        """The mode a keyboard input of the MEKA tells (its interface), else None."""
        header, size = _RAWINPUTHEADER(), wintypes.UINT(ctypes.sizeof(_RAWINPUTHEADER))
        if self.user32.GetRawInputData(handle, RID_HEADER, ctypes.byref(header), ctypes.byref(size),
                                       ctypes.sizeof(_RAWINPUTHEADER)) in (0, 0xFFFFFFFF):
            return None
        device = header.hDevice or 0
        if device not in self.devices:
            length = wintypes.UINT(0)
            self.user32.GetRawInputDeviceInfoW(device, RIDI_DEVICENAME, None, ctypes.byref(length))
            name = ctypes.create_unicode_buffer(length.value + 1)
            self.user32.GetRawInputDeviceInfoW(device, RIDI_DEVICENAME, name, ctypes.byref(length))
            self.devices[device] = mode_of_device(name.value)
        return self.devices[device]

    def nativeEvent(self, event_type, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
            m, w = msg.message, msg.wParam
            if m == WM_INPUT and self.watching:
                found = self._mode(msg.lParam)
                if found:
                    if self.on_mode:
                        self.on_mode(found)
            elif m == WM_WTSSESSION_CHANGE:
                if w in (WTS_SESSION_LOCK, WTS_SESSION_UNLOCK) and self.on_lock:
                    self.on_lock(w == WTS_SESSION_LOCK)
                elif w == WTS_CONSOLE_DISCONNECT and self.on_away:
                    self.on_away()
                elif w == WTS_CONSOLE_CONNECT and self.on_back:
                    self.on_back()
            elif m == WM_POWERBROADCAST:
                if w == PBT_APMSUSPEND and self.on_suspend:
                    self.on_suspend()
                elif w == PBT_APMRESUMEAUTOMATIC and self.on_resume:
                    self.on_resume()
            elif m == WM_ACTIVATE_AGENT and self.on_activate:
                self.on_activate()
        except Exception:
            log.exception("window message")
        return False, 0
