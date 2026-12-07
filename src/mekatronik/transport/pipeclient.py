"""The keyboards through the Mekatronik agent on Windows (its pipe: winpipe.py), with the methods of
direct.Keyboard, as transport/dbus.py does through the service on Linux: the same module interface
(running, available, find, Keyboard, notifications), so the CLI and the GUI use either alike.
"""
import itertools
import queue
import threading

from mekatronik.protocol.notifications import Notification
from mekatronik.transport import DeviceError, wire, winpipe
from mekatronik.transport.common import compare_slot, differing_lights

OWNER = "the Mekatronik agent"
STOP_HINT = "quit it first (its tray menu: Quit)"
KINDS = {"Profile": "profile", "Mode": "mode", "Backlight": "backlight", "Launch": "launch"}
MODE_NAMES = {value: name for name, value in wire.MODES.items()}
POLL_S = 0.2           # a wait for a notification wakes this often (Ctrl+C in a console)


NAME = None           # the pipe (None: this user's agent; tests use another)


def _connect():
    try:
        return winpipe.connect(NAME)
    except winpipe.Refused as e:
        raise DeviceError(str(e)) from None
    except OSError as e:
        if getattr(e, "winerror", None) == winpipe.ERROR_FILE_NOT_FOUND:
            raise DeviceError(f"{OWNER} is not running") from None
        raise DeviceError(f"{OWNER}: {e}") from None


def running():
    """Does an agent of this user serve the pipe now?"""
    try:
        _connect().close()
    except DeviceError:
        return False
    return True


available = running          # nothing starts the agent on demand


class Connection:
    """One channel, one call at a time."""

    def __init__(self, channel=None):
        self.channel = channel or _connect()
        self.lock = threading.Lock()
        self.ids = itertools.count(1)

    def call(self, method, port=None, args=(), on_retry=None, log=None):
        if log:
            log(f"agent {method}{tuple(args)}")
        with self.lock:
            number = next(self.ids)
            try:
                self.channel.send({"id": number, "method": method, "port": port, "args": list(args)})
                while True:
                    reply = self.channel.read()
                    if reply.get("id") != number:
                        continue
                    if "retry" in reply:
                        if on_retry:
                            on_retry(reply["retry"])
                        continue
                    break
            except (OSError, ValueError) as e:
                raise DeviceError(f"{OWNER}: {e}") from None
        if "error" in reply:
            raise wire.exception_for(reply["error"], reply.get("message", ""))
        return reply.get("result", [])

    def close(self):
        self.channel.close()


def find(connection=None):
    """The keyboards the agent holds, not opened."""
    connection = connection or Connection()
    return [Keyboard(connection, port) for port in connection.call("ListKeyboards")[0]]


class Keyboard:
    """A keyboard the agent holds: the methods of direct.Keyboard."""
    via = "service"

    def __init__(self, connection, port):
        self.connection, self.port = connection, port
        self.firmware = None
        self.seat = None
        self.log = None

    def _call(self, method, *args, on_retry=None):
        return self.connection.call(method, self.port, args, on_retry, self.log)

    def open(self):
        _, self.firmware, self.seat = self._call("Info")
        return self.firmware

    def active_profile(self):
        return self._call("ActiveSlot")[0]

    def mode(self):
        """The mode the agent knows ("normal", "game"), or "unknown"."""
        return self._call("Mode")[0]

    def answers(self):
        return self._call("Answers")[0]

    def status(self):
        return wire.status_in(*self._call("Status"))

    def read_index(self, slot):
        return bytes(self._call("ReadIndex", slot)[0])

    def read_slot(self, slot):
        return wire.read_in(slot, *self._call("ReadSlot", slot))

    def select(self, slot):
        self._call("Select", slot)

    def set_mode(self, mode):
        self._call("SetMode", MODE_NAMES[mode])

    def set_lights(self, zones, gap=None, on_retry=None):
        self._call("SetLights", wire.zones_out(zones), on_retry=on_retry)

    def verify_lights(self, zones):
        return differing_lights(self.status(), zones)

    def write_slot(self, slot, image, active_after, on_retry=None):
        self._call("WriteSlot", slot, *wire.image_out(image), active_after, on_retry=on_retry)

    def verify_slot(self, slot, image):
        return compare_slot(self.read_slot(slot), image)


def signals(on_signal, on_end):
    """Subscribe on a channel of its own: on_signal(name, port, args) for each signal, on_end(why) once,
    both in a thread of their own. -> stop()."""
    connection = Connection()

    def run():
        why = None
        try:
            connection.channel.send({"id": 0, "method": "Subscribe", "port": None, "args": []})
            while True:
                message = connection.channel.read()
                if "signal" in message:
                    on_signal(message["signal"], message.get("port"), message.get("args", []))
                elif "error" in message:
                    why = message.get("message", "refused")
                    break
        except (OSError, ValueError) as e:
            ended = getattr(e, "winerror", None) in (winpipe.ERROR_BROKEN_PIPE, winpipe.ERROR_OPERATION_ABORTED,
                                                      winpipe.ERROR_PIPE_NOT_CONNECTED, winpipe.ERROR_NO_DATA)
            why = f"{OWNER} stopped" if ended else f"{OWNER}: {e}"
        if not stopped:
            on_end(why)

    stopped = []

    def stop():
        stopped.append(True)
        connection.close()
    threading.Thread(target=run, name="agent signals", daemon=True).start()
    return stop


def notifications(keyboard):
    """The keyboard's notifications as they come (blocks); DeviceError when it goes away or the agent
    stops."""
    events = queue.Queue()
    stop = signals(lambda name, port, args: events.put((name, port, args)),
                   lambda why: events.put(("end", None, why)))
    try:
        while True:
            try:
                name, port, args = events.get(timeout=POLL_S)
            except queue.Empty:
                continue
            if name == "end":
                raise DeviceError(args or f"{OWNER} stopped")
            if port != keyboard.port:
                continue
            if name == "KeyboardRemoved":
                raise DeviceError("the keyboard was unplugged")
            if name in KINDS:
                yield Notification(KINDS[name], args[-1])
    finally:
        stop()


def quit_agent():
    """Ask the agent to end (the configuration program's "Quit it")."""
    connection = Connection()
    try:
        connection.call("Quit")
    finally:
        connection.close()


class PipeSource:
    """The keyboards and their events through the agent, for the configuration program (as
    sources.ServiceSource on Linux): the handler's added(keyboard), removed(port), event(port, kind,
    value, slot) run through post(fn, *args) in the program's main thread. While no agent runs it looks
    again every RETRY_S; when the agent stops, its keyboards are removed."""
    RETRY_S = 2

    def __init__(self, handler, post):
        self.handler, self.post = handler, post
        self.keyboards = {}         # port -> Keyboard
        self.connection = None
        self._stop_signals = None
        self._closing = False
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="agent", daemon=True)

    def start(self):
        self._thread.start()

    def close(self):
        self._closing = True
        self._wake.set()
        if self._stop_signals:
            self._stop_signals()
        if self.connection:
            self.connection.close()

    def _run(self):
        while not self._closing:
            ended = threading.Event()
            try:
                connection = Connection()
            except DeviceError:
                self._wake.wait(self.RETRY_S)
                continue
            try:
                ports = connection.call("ListKeyboards")[0]
                self._stop_signals = signals(lambda name, port, args: self.post(self._signal, name, port, args),
                                             lambda why: ended.set())
            except DeviceError:
                connection.close()
                self._wake.wait(self.RETRY_S)
                continue
            self.post(self._connected, connection, ports)
            while not self._closing and not ended.wait(0.5):
                pass
            self.post(self._disconnected, connection)

    # main thread
    def _connected(self, connection, ports):
        self.connection = connection
        for port in ports:
            self._add(port)

    def _disconnected(self, connection):
        if self.connection is connection:
            self.connection = None
        connection.close()
        for port in list(self.keyboards):
            self._remove(port)

    def _add(self, port):
        if port in self.keyboards or self.connection is None or self._closing:
            return
        keyboard = Keyboard(self.connection, port)
        self.keyboards[port] = keyboard
        self.handler.added(keyboard)

    def _remove(self, port):
        if self.keyboards.pop(port, None) is not None and not self._closing:
            self.handler.removed(port)

    def _signal(self, name, port, args):
        if name == "KeyboardAdded":
            self._add(port)
        elif name == "KeyboardRemoved":
            self._remove(port)
        elif name in KINDS and port in self.keyboards and not self._closing:
            self.handler.event(port, KINDS[name], args[-1], args[0] if name == "Launch" else None)

    def _in_background(self, port, method, args, done):
        keyboard = self.keyboards.get(port)
        if keyboard is None:
            return

        def run():
            try:
                keyboard._call(method, *args)
            except DeviceError as e:
                self.post(done, str(e))
                return
            self.post(done, None)
        threading.Thread(target=run, name=f"agent {method}", daemon=True).start()

    def select(self, port, slot, done):
        self._in_background(port, "Select", (slot,), done)

    def set_mode(self, port, mode, done):
        """mode: "normal" or "game"; the agent sends the Mode signal."""
        self._in_background(port, "SetMode", (mode,), done)
