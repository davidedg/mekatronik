"""The agent never stays with administrator rights: it runs the launch keys' commands, and it is the
user's own program. An installer run from an administrator's console starts it elevated, and so does a
start from such a console: the agent then starts itself again as the user of the desktop (the token of
the shell, Explorer) and ends. Where there is no desktop (the SYSTEM account, a service, ssh: a silent
installation by a deployment tool) no agent stays: it would hold the keyboard with nobody to use it."""
import ctypes
import subprocess
import sys
from ctypes import wintypes

from mekatronik.transport import winpipe

SYSTEM_SID = "S-1-5-18"
TOKEN_QUERY, TOKEN_DUPLICATE = 0x8, 0x2
TOKEN_FOR_PROCESS = 0x18B       # query, duplicate, assign primary, adjust default, adjust session id
TOKEN_ELEVATION_TYPE, ELEVATION_FULL = 18, 2     # full: the administrator half of a UAC account's two tokens
PROCESS_QUERY_INFORMATION = 0x400
SECURITY_IMPERSONATION, TOKEN_PRIMARY = 2, 1
CREATE_UNICODE_ENVIRONMENT = 0x400
UOI_FLAGS, WSF_VISIBLE = 1, 0x1


class _STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD)]


def _windows():
    H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    u = ctypes.WinDLL("user32", use_last_error=True)
    e = ctypes.WinDLL("userenv", use_last_error=True)
    k.GetCurrentProcess.restype = H
    k.OpenProcess.argtypes, k.OpenProcess.restype = (D, B, D), H
    k.CloseHandle.argtypes = (H,)
    a.OpenProcessToken.argtypes, a.OpenProcessToken.restype = (H, D, ctypes.POINTER(H)), B
    a.GetTokenInformation.argtypes, a.GetTokenInformation.restype = (H, ctypes.c_int, P, D, ctypes.POINTER(D)), B
    a.DuplicateTokenEx.argtypes, a.DuplicateTokenEx.restype = (H, D, P, ctypes.c_int, ctypes.c_int,
                                                               ctypes.POINTER(H)), B
    a.CreateProcessWithTokenW.argtypes = (H, D, wintypes.LPCWSTR, wintypes.LPWSTR, D, P, wintypes.LPCWSTR,
                                          ctypes.POINTER(_STARTUPINFO), ctypes.POINTER(_PROCESS_INFORMATION))
    a.CreateProcessWithTokenW.restype = B
    u.GetShellWindow.restype = wintypes.HWND
    u.GetWindowThreadProcessId.argtypes, u.GetWindowThreadProcessId.restype = (wintypes.HWND, ctypes.POINTER(D)), D
    u.GetProcessWindowStation.restype = H
    u.GetUserObjectInformationW.argtypes = (H, ctypes.c_int, P, D, ctypes.POINTER(D))
    u.GetUserObjectInformationW.restype = B
    e.CreateEnvironmentBlock.argtypes, e.CreateEnvironmentBlock.restype = (ctypes.POINTER(P), H, B), B
    e.DestroyEnvironmentBlock.argtypes = (P,)
    return k, a, u, e


def _error(what):
    return ctypes.WinError(ctypes.get_last_error(), what)


def system():
    """Is this the SYSTEM account?"""
    try:
        return winpipe.user_sid() == SYSTEM_SID
    except OSError:
        return False


class _USEROBJECTFLAGS(ctypes.Structure):
    _fields_ = [("fInherit", wintypes.BOOL), ("fReserved", wintypes.BOOL), ("dwFlags", wintypes.DWORD)]


def desktop():
    """Does this process run where a user sees windows? (its window station is the interactive one;
    True when that cannot be told)"""
    _, _, u, _ = _windows()
    flags, size = _USEROBJECTFLAGS(), wintypes.DWORD()
    station = u.GetProcessWindowStation()
    if not station or not u.GetUserObjectInformationW(station, UOI_FLAGS, ctypes.byref(flags), ctypes.sizeof(flags),
                                                      ctypes.byref(size)):
        return True
    return bool(flags.dwFlags & WSF_VISIBLE)


def elevated():
    """Does this process hold the administrator token of an account that also has a plain one? (not so
    for the built-in Administrator or with UAC off: the desktop itself runs with all rights there)"""
    k, a, _, _ = _windows()
    token = wintypes.HANDLE()
    if not a.OpenProcessToken(k.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return False
    try:
        kind, size = wintypes.DWORD(), wintypes.DWORD()
        return bool(a.GetTokenInformation(token, TOKEN_ELEVATION_TYPE, ctypes.byref(kind), ctypes.sizeof(kind),
                                          ctypes.byref(size))) and kind.value == ELEVATION_FULL
    finally:
        k.CloseHandle(token)


def own_command(*args):
    """The agent with these arguments: the installed exe when frozen, else python -m mekatronik.agent."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "mekatronik.agent", *args]


def start_as_desktop_user(command):
    """Start the command (a list) with the rights, and the environment, of the desktop's user: the one
    Explorer runs as. OSError when there is no desktop here or the start fails."""
    k, a, u, e = _windows()
    shell = u.GetShellWindow()
    pid = wintypes.DWORD()
    if not shell or not u.GetWindowThreadProcessId(shell, ctypes.byref(pid)):
        raise OSError("no desktop in this session")
    process = k.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid.value)
    if not process:
        raise _error("opening the desktop's process")
    token, primary, environment = wintypes.HANDLE(), wintypes.HANDLE(), ctypes.c_void_p()
    try:
        if not a.OpenProcessToken(process, TOKEN_DUPLICATE, ctypes.byref(token)):
            raise _error("reading the desktop user's rights")
        if not a.DuplicateTokenEx(token, TOKEN_FOR_PROCESS, None, SECURITY_IMPERSONATION, TOKEN_PRIMARY,
                                  ctypes.byref(primary)):
            raise _error("copying the desktop user's rights")
        if not e.CreateEnvironmentBlock(ctypes.byref(environment), primary, False):
            raise _error("the desktop user's environment")
        startup, started = _STARTUPINFO(cb=ctypes.sizeof(_STARTUPINFO)), _PROCESS_INFORMATION()
        line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        if not a.CreateProcessWithTokenW(primary, 0, command[0], line, CREATE_UNICODE_ENVIRONMENT, environment, None,
                                         ctypes.byref(startup), ctypes.byref(started)):
            raise _error("starting as the desktop's user")
        k.CloseHandle(started.hThread)
        k.CloseHandle(started.hProcess)
        return started.dwProcessId
    finally:
        if environment:
            e.DestroyEnvironmentBlock(environment)
        for handle in (primary, token, process):
            if handle:
                k.CloseHandle(handle)
