"""Who may call the service: a user of the active session on the keyboard's seat, then polkit.

The caller's session: logind's session of its process; a process outside any session (Plasma starts
the apps and autostart programs in user@UID.service) belongs to its user's display session. A process
inside a session without a seat (ssh) gets nothing. Root passes (the same as direct access).
The process is named by the pidfd the bus gives (ProcessFD), so a pid reused meanwhile cannot pass for
the caller; the pid alone when the bus gives no pidfd.

The checks block (a polkit password prompt waits for the user), so each runs in a thread of its own and
its answer is posted to the service's main context.
"""
import logging
import os
import select
import threading
from dataclasses import dataclass

from gi.repository import Gio, GLib

log = logging.getLogger("mekatronikd")

DBUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")
LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
POLKIT = ("org.freedesktop.PolicyKit1", "/org/freedesktop/PolicyKit1/Authority", "org.freedesktop.PolicyKit1.Authority")
PROPERTIES = "org.freedesktop.DBus.Properties"
MAX_CHECKS = 16
ALLOW_INTERACTION = 1


@dataclass(frozen=True)
class Caller:
    uid: int
    session: str | None    # logind session object path; None for root


class Refused(Exception):
    def __init__(self, name, message):
        super().__init__(message)
        self.name = name     # NotAuthorized or AuthorizationFailed


def pid_of_pidfd(fd):
    with open(f"/proc/self/fdinfo/{fd}") as f:
        for line in f:
            if line.startswith("Pid:"):
                return int(line.split()[1])
    raise ValueError("no Pid in fdinfo")


def exited(pidfd):
    """A pidfd is readable once its process has exited."""
    poller = select.poll()
    poller.register(pidfd, select.POLLIN)
    return bool(poller.poll(0))


class Authoriser:
    def __init__(self, bus, system):
        """bus: where the callers are; system: logind and polkit (the same bus in production). The
        service sets post(fn, *args), which runs fn in its main context."""
        self.bus, self.system, self.post = bus, system, None
        self.lock = threading.Lock()
        self.running = {}     # cancellation id -> sender
        self.count = 0

    def _call(self, connection, target, method, signature, args, reply, timeout=-1, fds=False):
        name, path, interface = target
        parameters = GLib.Variant(f"({signature})", args) if signature else None
        if fds:
            result, fd_list = connection.call_with_unix_fd_list_sync(
                name, path, interface, method, parameters, GLib.VariantType(reply), Gio.DBusCallFlags.NONE, timeout,
                None, None)
            return result.unpack(), (fd_list.steal_fds() if fd_list else [])
        return connection.call_sync(name, path, interface, method, parameters, GLib.VariantType(reply),
                                    Gio.DBusCallFlags.NONE, timeout, None).unpack()

    def _properties(self, path, interface):
        return self._call(self.system, (LOGIN[0], path, PROPERTIES), "GetAll", "s", (interface,), "(a{sv})")[0]

    def caller(self, sender):
        """The caller's uid and session (blocks). Refused when it has no session that can use a keyboard."""
        (credentials,), fds = self._call(self.bus, DBUS, "GetConnectionCredentials", "s", (sender,), "(a{sv})",
                                         fds=True)
        pidfd = None
        try:
            if "ProcessFD" in credentials and credentials["ProcessFD"] < len(fds):
                pidfd = fds[credentials["ProcessFD"]]
                pid = pid_of_pidfd(pidfd)
            else:
                pid = credentials["ProcessID"]
            uid = credentials["UnixUserID"]
            if uid == 0:
                return Caller(0, None)
            try:
                session = self._call(self.system, LOGIN, "GetSessionByPID", "u", (pid,), "(o)")[0]
            except GLib.Error:
                user = self._call(self.system, LOGIN, "GetUserByPID", "u", (pid,), "(o)")[0]
                session = self._properties(user, "org.freedesktop.login1.User")["Display"][1]
                if session == "/":
                    raise Refused("NotAuthorized", "no graphical or console session of this user") from None
            if pidfd is not None and exited(pidfd):
                raise Refused("NotAuthorized", "the calling process ended")
            return Caller(uid, session)
        finally:
            for fd in fds:
                os.close(fd)

    def on_seat(self, caller, seat):
        """Is the caller's session active, on this seat (any seat when None)? Blocks."""
        if caller.uid == 0:
            return True
        try:
            properties = self._properties(caller.session, "org.freedesktop.login1.Session")
        except GLib.Error:
            return False   # the session ended
        session_seat = properties["Seat"][0]
        return bool(properties["Active"]) and bool(session_seat) and (seat is None or session_seat == seat)

    def check(self, sender, action, seat, interactive, done):
        """done(Caller, None) or done(None, Refused), in the main context."""
        with self.lock:
            if self.count >= MAX_CHECKS:
                done(None, Refused("AuthorizationFailed", "too many authorizations pending"))
                return
            self.count += 1
        threading.Thread(target=self._check, args=(sender, action, seat, interactive, done), daemon=True).start()

    def _check(self, sender, action, seat, interactive, done):
        try:
            result = (self._authorise(sender, action, seat, interactive), None)
        except Refused as e:
            result = (None, e)
        except GLib.Error as e:
            log.warning("authorization of %s for %s: %s", sender, action, e.message)
            result = (None, Refused("AuthorizationFailed", f"authorization failed: {e.message}"))
        finally:
            with self.lock:
                self.count -= 1
        self.post(done, *result)

    def _authorise(self, sender, action, seat, interactive):
        caller = self.caller(sender)
        if caller.uid == 0:
            return caller
        if not self.on_seat(caller, seat):
            where = f"seat {seat}" if seat else "a seat"
            raise Refused("NotAuthorized", f"only a user of the active session on {where} may use the keyboard")
        cancellation = f"{sender}/{action}/{threading.get_ident()}"
        with self.lock:
            self.running[cancellation] = sender
        try:
            subject = ("system-bus-name", {"name": GLib.Variant("s", sender)})
            authorised, challenge, _ = self._call(
                self.system, POLKIT, "CheckAuthorization", "(sa{sv})sa{ss}us",
                (subject, action, {}, ALLOW_INTERACTION if interactive else 0, cancellation), "((bba{ss}))",
                timeout=GLib.MAXINT32)[0]
        finally:
            with self.lock:
                del self.running[cancellation]
        if not authorised:
            hint = ": authentication needed, and no polkit agent answered" if challenge else ""
            raise Refused("NotAuthorized", f"not authorized ({action}){hint}")
        return caller

    def forget(self, sender):
        """The sender went away: its pending polkit checks are cancelled."""
        with self.lock:
            cancellations = [c for c, s in self.running.items() if s == sender]
        for cancellation in cancellations:
            name, path, interface = POLKIT
            self.system.call(name, path, interface, "CancelCheckAuthorization", GLib.Variant("(s)", (cancellation,)),
                             None, Gio.DBusCallFlags.NONE, -1, None, None)


class AllowAll:
    """Every caller passes (the service on a session bus, for development and tests)."""
    def caller(self, sender):
        return Caller(os.getuid(), None)

    def on_seat(self, caller, seat):
        return True

    def check(self, sender, action, seat, interactive, done):
        done(Caller(os.getuid(), None), None)

    def forget(self, sender):
        pass
