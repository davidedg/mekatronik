"""The service in a thread of its own, on a private bus (Gio.TestDBus), serving fake keyboards."""
import os
import socket
import threading
import time

from gi.repository import Gio, GLib

from fake_keyboard import Clock
from mekatronik.service.auth import AllowAll
from mekatronik.service.server import Service
from mekatronik.transport import dbusapi as api
from mekatronik.transport import direct, hidraw


class FakeDevices:
    """Keyboards given by the test: {port: FakeKeyboard}; reports sent through socket pairs."""
    def __init__(self, fakes, seat="seat0"):
        self.fakes, self.seat = dict(fakes), seat
        self.clock = Clock()
        self.keyboards = {}
        self.reports = {}          # port -> {interface: socket the test writes reports to}
        self.service = None

    def keyboard(self, port):
        fake = self.fakes[port]
        keyboard = direct.Keyboard(fake, sleep=self.clock.sleep, clock=self.clock)
        keyboard.port = port
        self.keyboards[port] = keyboard
        return keyboard

    def start(self, added, removed):
        self.added, self.removed = added, removed
        for port in self.fakes:
            added(port, self.keyboard(port), self.seat)

    def stop(self):
        pass

    def plug(self, port, fake):
        self.fakes[port] = fake
        self.service.post(lambda: self.added(port, self.keyboard(port), self.seat))

    def unplug(self, port):
        self.service.post(lambda: self.removed(port))

    def open_reports(self, port):
        fds, ends = {}, {}
        for interface in (0, 1):
            ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            fds[os.dup(ours.fileno())] = hidraw.PARSERS[interface]
            ours.close()
            ends[interface] = theirs
        self.reports[port] = ends
        return fds

    def send(self, port, interface, hex_report):
        self.reports[port][interface].send(bytes.fromhex(hex_report))


class ServiceThread:
    def __init__(self, address, devices, authoriser=None, idle_seconds=0, on_idle=None):
        self.address, self.devices = address, devices
        self.authoriser = authoriser or AllowAll()
        self.idle_seconds, self.on_idle = idle_seconds, on_idle
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        assert self.ready.wait(10), "service did not start"
        self.wait_opened()

    def wait_opened(self):
        """Until the service has opened its keyboards (`20`, `15`, `04`); then the fakes forget those
        requests, so that a test sees only what its client caused."""
        for _ in range(500):
            if all(k.ready for k in list(self.service.keyboards.values())):
                break
            time.sleep(0.01)
        for fake in self.devices.fakes.values():
            fake.requests.clear()
            fake.times.clear()

    def _run(self):
        self.context = GLib.MainContext.new()
        self.context.push_thread_default()
        self.loop = GLib.MainLoop.new(self.context, False)
        self.connection = Gio.DBusConnection.new_for_address_sync(
            self.address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.service = Service(self.connection, self.authoriser, self.devices, self.idle_seconds,
                               self.on_idle or self.loop.quit)
        self.devices.service = self.service
        Gio.bus_own_name_on_connection(self.connection, api.NAME, Gio.BusNameOwnerFlags.NONE,
                                       lambda *_: self.ready.set(), None)
        self.loop.run()
        self.service.close()
        self.connection.close_sync(None)
        self.context.pop_thread_default()

    def stop(self):
        self.service.post(self.loop.quit)
        self.thread.join(10)
