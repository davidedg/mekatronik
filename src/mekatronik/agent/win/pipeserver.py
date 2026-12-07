"""The agent's pipe (transport/winpipe.py): the CLI and the GUI reach the keyboards through it while the
agent holds them, as they reach the service mekatronikd over D-Bus on Linux (service/server.py): the
same methods and values (wire.py), checked again here, and the signals to the subscribers.

Each client has a thread of its own; a call runs there, through the keyboard's lock (poller.Watched,
which also reads `04` again after a write, so the program's own writes are no key presses). What a
call changes (the active slot, the mode) goes to the tracker in the main thread
(WinDirectSource.call), and from there to the tray and the subscribers as a key would.
"""
import logging
import threading

from mekatronik.transport import DeviceError, wire, winpipe

log = logging.getLogger("mekatronik-agent")
SIGNALS = {"profile": "Profile", "mode": "Mode", "backlight": "Backlight", "launch": "Launch"}


class PipeService:
    def __init__(self, source, quit=lambda: None, server=winpipe.Server):
        """quit(): end the agent (the configuration program's "Quit it"; Linux: SIGTERM)."""
        self.source, self.quit = source, quit
        self.subscribers = set()
        self.lock = threading.Lock()
        self.server = server(self._serve)

    def start(self):
        self.server.start()

    def close(self):
        self.server.close()

    # --- signals (main thread) ---------------------------------------------------------------------
    def added(self, port):
        self._broadcast("KeyboardAdded", port, [port, port])

    def removed(self, port):
        self._broadcast("KeyboardRemoved", port, [port, port])

    def event(self, port, kind, value, slot=None):
        self._broadcast(SIGNALS[kind], port, [slot or 0, value] if kind == "launch" else [value])

    def _broadcast(self, name, port, args):
        with self.lock:
            channels = list(self.subscribers)
        for channel in channels:
            try:
                channel.send({"signal": name, "port": port, "args": args})
            except OSError:
                with self.lock:
                    self.subscribers.discard(channel)

    # --- calls (a thread per client) ---------------------------------------------------------------
    def _serve(self, channel):
        try:
            while True:
                try:
                    message = channel.read()
                except ValueError as e:
                    channel.send({"id": None, "error": "Invalid", "message": f"not a message: {e}"})
                    continue
                self._answer(channel, message)
        except OSError:
            pass
        finally:
            with self.lock:
                self.subscribers.discard(channel)

    def _answer(self, channel, message):
        number = message.get("id")
        try:
            result = self.serve(message.get("method"), message.get("port"), message.get("args") or [],
                                lambda line: channel.send({"id": number, "retry": line}), channel)
        except (DeviceError, ValueError, TypeError) as e:
            kind = "Invalid" if isinstance(e, TypeError) else wire.error_kind(e)
            channel.send({"id": number, "error": kind, "message": str(e)})
            return
        channel.send({"id": number, "result": list(result)})

    def serve(self, method, port, args, progress, channel=None):
        """One call -> its reply values; DeviceError, ValueError (the values: Invalid)."""
        source = self.source
        if method == "ListKeyboards":
            return [sorted(source.keyboards)]
        if method == "Subscribe":
            with self.lock:
                self.subscribers.add(channel)
            return []
        if method == "Quit":
            source.post(self.quit)
            return []
        if method == "Unsubscribe":
            with self.lock:
                self.subscribers.discard(channel)
            return []
        entry = source.keyboards.get(port)
        if entry is None:
            raise DeviceError("the keyboard was unplugged")
        call = lambda job, signals=None: source.call(port, entry, job, signals)   # noqa: E731
        if method == "Info":
            return [port, entry.keyboard.firmware or "", ""]
        if method == "Mode":
            return [entry.tracker.mode]
        if method == "Answers":
            return [call(lambda k: k.answers())]
        if method == "ActiveSlot":
            return [call(lambda k: k.active_profile())]
        if method == "Status":
            return wire.status_out(call(lambda k: k.status()))
        if method == "ReadIndex":
            slot = wire.slot_in(*args)
            return [call(lambda k: k.read_index(slot))]
        if method == "ReadSlot":
            slot = wire.slot_in(*args)
            return wire.read_out(call(lambda k: k.read_slot(slot)))
        if method == "WriteSlot":
            slot, matrix, index, data, keymap, iss, after = args
            slot, after = wire.slot_in(slot), wire.slot_in(after)
            image = wire.image_in(matrix, index, data, keymap, iss)
            call(lambda k: k.write_slot(slot, image, after, on_retry=progress), lambda e: e.tracker.selected(after))
            return []
        if method == "Select":
            slot = wire.slot_in(*args)
            call(lambda k: k.select(slot), lambda e: e.tracker.selected(slot))
            return []
        if method == "SetMode":
            mode = args[0]
            value = wire.mode_in(mode)
            call(lambda k: k.set_mode(value), lambda e: e.tracker.mode_set(mode))
            return []
        if method == "SetLights":
            zones = wire.zones_in(*args)
            call(lambda k: k.set_lights(zones, on_retry=progress))
            return []
        raise ValueError(f"unknown method {method!r}")
