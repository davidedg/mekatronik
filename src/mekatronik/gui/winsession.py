"""The GUI in a Windows session (session.py on Linux, the same names): one window per user (a second start
raises the first through a local socket, QLocalServer: a named pipe of this user), the agent (running?
start, quit, start at sign-in: the HKCU Run value, storage/winstartup.py), the layout the user types with.
"""
import ctypes
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from mekatronik import layouts
from mekatronik.storage import winstartup
from mekatronik.transport import DeviceError, pipeclient, windriver

NAME = "io.github.davidedg.Mekatronik.Gui"
ASFW_ANY = 0xFFFFFFFF
AGENT_POLL_MS = 2000


def _name():
    return f"{NAME}.{os.environ.get('USERNAME', '')}"


class Instance:
    """The first GUI listens; the next ones ask it to raise its window, then leave."""

    def __init__(self, activate):
        self.activate = activate
        self.server = None

    def own(self):
        """True when this is the first GUI of the user."""
        probe = QLocalSocket()
        probe.connectToServer(_name())
        if probe.waitForConnected(500):
            probe.abort()
            return False
        QLocalServer.removeServer(_name())        # a name left by a GUI that crashed
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._connection)
        return self.server.listen(_name()) or True

    def _connection(self):
        while self.server.hasPendingConnections():
            self.server.nextPendingConnection().close()
            self.activate()

    def close(self):
        if self.server:
            self.server.close()


def activate_first():
    """Raise the window of the GUI already running (it may take the foreground: AllowSetForegroundWindow)."""
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
    except (AttributeError, OSError):
        pass
    socket = QLocalSocket()
    socket.connectToServer(_name())
    if socket.waitForConnected(1000):
        socket.waitForDisconnected(1000)


class Agent:
    """Is the agent of this user running (changed(running) when that changes); start and quit it."""

    def __init__(self, connection, changed):
        """connection: unused (Linux: the session bus)."""
        self.changed = changed
        self.running = pipeclient.running()
        self.timer = QTimer()
        self.timer.timeout.connect(self._poll)
        self.timer.start(AGENT_POLL_MS)

    def close(self):
        self.timer.stop()

    def _poll(self):
        running = pipeclient.running()
        if running != self.running:
            self.running = running
            self.changed(running)

    def start(self):
        """-> an error message, or None."""
        exe = Path(sys.executable)
        if getattr(sys, "frozen", False):
            argv = [str(exe.with_name("mekatronik-agent.exe"))]
        else:
            pythonw = exe.with_name("pythonw.exe")
            argv = [str(pythonw if pythonw.exists() else exe), "-m", "mekatronik.agent"]
        try:
            subprocess.Popen(argv, close_fds=True, creationflags=subprocess.DETACHED_PROCESS)
        except OSError as e:
            return f"cannot run Mekatronik Agent: {e.strerror or e}"
        QTimer.singleShot(1500, self._poll)
        return None

    def quit(self):
        """-> an error message, or None."""
        try:
            pipeclient.quit_agent()
        except DeviceError as e:
            return f"cannot quit Mekatronik Agent: {e}"
        QTimer.singleShot(1000, self._poll)
        return None


def starts_at_login():
    return winstartup.enabled()


def set_start_at_login(on):
    winstartup.enable(on)


def binds_new_ports():
    """Does Mekatronik set the keyboard up by itself on a new USB port? (the scheduled task is there)"""
    return windriver.binds_new_ports()


def set_bind_new_ports(on):
    """Install or remove that task: a UAC prompt, and this waits for it (not for the GUI thread) -> None, or why it was not changed."""
    try:
        code = windriver.run_elevated("driver", "--new-ports", "on" if on else "off")
    except DeviceError as e:
        return str(e)
    return None if code == 0 else windriver.failure(code)


def desktop_layout():
    """The layout the user types with (as files name it), "us" when unknown."""
    try:
        return layouts.system_layout() or "us"
    except (OSError, layouts.LayoutError):
        return "us"
