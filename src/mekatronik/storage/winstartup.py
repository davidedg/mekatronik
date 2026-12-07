"""Windows: the agent starts at sign-in, per user, as Windows programs do: a value under
HKCU\\...\\CurrentVersion\\Run, which the user sees and turns off in Settings > Apps > Startup or in
Task Manager (Windows then keeps its own "disabled" mark under StartupApproved, and the value stays).
The agent writes it once, at its first start as an installed program; a user who turned it off never
gets it back from the agent. The configuration program's switch uses enabled() and enable()."""
import subprocess
import sys
import winreg
from pathlib import Path

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
OWN = r"Software\Mekatronik"
NAME = "Mekatronik Agent"
OFFERED = "AutostartWritten"


def command():
    """The agent's command line (from the agent or the configuration program): the installed exe next to
    this one, else pythonw -m mekatronik.agent (development)."""
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([str(Path(sys.executable).with_name("mekatronik-agent.exe"))])
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return subprocess.list2cmdline([str(pythonw if pythonw.exists() else sys.executable), "-m", "mekatronik.agent"])


def _get(path, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def enabled():
    """Does the agent start at sign-in? (the value there, and not turned off in Settings)"""
    if _get(RUN, NAME) is None:
        return False
    approved = _get(APPROVED, NAME)
    return not (isinstance(approved, bytes) and approved[:1] and approved[0] & 1)   # 03...: turned off


def enable(on):
    """Turn it on or off (the GUI's switch): also clears a "disabled" mark Windows keeps."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, NAME)
    except OSError:
        pass
    _mark()


def _mark():
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, OWN) as key:
        winreg.SetValueEx(key, OFFERED, 0, winreg.REG_DWORD, 1)


def first_start():
    """At each start of the installed agent: the first time, start at sign-in on."""
    if getattr(sys, "frozen", False) and _get(OWN, OFFERED) is None:
        enable(True)
