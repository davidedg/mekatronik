"""The agent's named pipe on Windows: how the CLI and the GUI reach the keyboards the agent holds (on
Linux the service mekatronikd does this over D-Bus).

Who may connect: the pipe is the user's alone. Its name carries the user's SID (one agent per user
answers it, whatever the session: also a CLI started over ssh), its DACL grants only that SID,
remote clients are refused (PIPE_REJECT_REMOTE_CLIENTS), and the agent creates it with
FILE_FLAG_FIRST_PIPE_INSTANCE. The name can be known to anybody, so another user could create it
first (squatting): the client checks that the process serving the pipe runs as the same user
(GetNamedPipeServerProcessId and its token) before it sends anything, and connects with
SECURITY_IDENTIFICATION (the server cannot act as the client). As the D-Bus client checks the owner of
the service's name (CVE-2024-34397).

Messages: JSON, one per line, UTF-8; bytes as {"hex": "..."}.
  call:     {"id": n, "method": "ReadSlot", "port": "2-6" | null, "args": [...]}
  reply:    {"id": n, "result": [...]}  or  {"id": n, "error": kind, "message": "..."}  (wire.error_kind)
  progress: {"id": n, "retry": "line"}  (before the reply of SetLights and WriteSlot)
  signal:   {"signal": "Profile", "port": "2-6", "args": [...]}  (after Subscribe; KeyboardAdded/Removed too)
The method names are those of the D-Bus interface (dbusapi.py), the values those of wire.py.

I/O is overlapped, so every wait can be ended by close() from another thread.
"""
import ctypes
import json
import threading
import time
from ctypes import wintypes

PREFIX = r"\\.\pipe\io.github.davidedg.Mekatronik1."
BUFFER = 65536
MAX_LINE = 1 << 20

PIPE_ACCESS_DUPLEX = 0x3
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_TYPE_BYTE, PIPE_READMODE_BYTE, PIPE_WAIT, PIPE_REJECT_REMOTE_CLIENTS = 0, 0, 0, 0x8
PIPE_UNLIMITED_INSTANCES = 255
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
SECURITY_SQOS_PRESENT, SECURITY_IDENTIFICATION = 0x00100000, 0x00010000
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_BROKEN_PIPE = 2, 5, 109
ERROR_PIPE_BUSY, ERROR_PIPE_CONNECTED, ERROR_IO_PENDING, ERROR_OPERATION_ABORTED = 231, 535, 997, 995
ERROR_MORE_DATA, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED = 234, 232, 233
WAIT_OBJECT_0, INFINITE = 0, 0xFFFFFFFF
TOKEN_QUERY, TOKEN_USER_CLASS = 0x8, 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INVALID_HANDLE = ctypes.c_void_p(-1).value


class PipeError(OSError):
    """The pipe failed or was closed (winerror set when Windows said why)."""


class Refused(PipeError):
    """The process serving the pipe is not this user's."""


# --- messages (no Windows needed) --------------------------------------------------------------------
def _default(value):
    if isinstance(value, (bytes, bytearray)):
        return {"hex": bytes(value).hex()}
    if isinstance(value, tuple):
        return list(value)
    raise TypeError(f"not sent: {type(value).__name__}")


def _hook(obj):
    if obj.keys() == {"hex"}:
        return bytes.fromhex(obj["hex"])
    return obj


def encode(message):
    return (json.dumps(message, default=_default, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line):
    """One line -> a message (dict); ValueError for anything else."""
    message = json.loads(line.decode("utf-8"), object_hook=_hook)
    if not isinstance(message, dict):
        raise ValueError("not a message")
    return message


# --- Windows -------------------------------------------------------------------------------------------
class _Overlapped(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wintypes.BOOL)]


_api = None


def _windows():
    global _api
    if _api is not None:
        return _api
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
    k.CreateNamedPipeW.argtypes = (wintypes.LPCWSTR, D, D, D, D, D, D, P)
    k.CreateNamedPipeW.restype = H
    k.ConnectNamedPipe.argtypes = (H, P)
    k.ConnectNamedPipe.restype = B
    k.DisconnectNamedPipe.argtypes = (H,)
    k.CreateFileW.argtypes = (wintypes.LPCWSTR, D, D, P, D, D, H)
    k.CreateFileW.restype = H
    k.WaitNamedPipeW.argtypes = (wintypes.LPCWSTR, D)
    k.WaitNamedPipeW.restype = B
    k.ReadFile.argtypes = (H, P, D, ctypes.POINTER(D), P)
    k.ReadFile.restype = B
    k.WriteFile.argtypes = (H, P, D, ctypes.POINTER(D), P)
    k.WriteFile.restype = B
    k.GetOverlappedResult.argtypes = (H, P, ctypes.POINTER(D), B)
    k.GetOverlappedResult.restype = B
    k.CancelIoEx.argtypes = (H, P)
    k.CancelIoEx.restype = B
    k.CreateEventW.argtypes = (P, B, B, wintypes.LPCWSTR)
    k.CreateEventW.restype = H
    k.SetEvent.argtypes = (H,)
    k.WaitForMultipleObjects.argtypes = (D, ctypes.POINTER(H), B, D)
    k.WaitForMultipleObjects.restype = D
    k.CloseHandle.argtypes = (H,)
    k.GetCurrentProcess.restype = H
    k.OpenProcess.argtypes = (D, B, D)
    k.OpenProcess.restype = H
    k.GetNamedPipeServerProcessId.argtypes = (H, ctypes.POINTER(wintypes.ULONG))
    k.GetNamedPipeServerProcessId.restype = B
    k.LocalFree.argtypes = (P,)
    a.OpenProcessToken.argtypes = (H, D, ctypes.POINTER(H))
    a.OpenProcessToken.restype = B
    a.GetTokenInformation.argtypes = (H, ctypes.c_int, P, D, ctypes.POINTER(D))
    a.GetTokenInformation.restype = B
    a.ConvertSidToStringSidW.argtypes = (P, ctypes.POINTER(wintypes.LPWSTR))
    a.ConvertSidToStringSidW.restype = B
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = (wintypes.LPCWSTR, D, ctypes.POINTER(P),
                                                                        ctypes.POINTER(D))
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = B
    _api = (k, a)
    return _api


def _error(what, code=None):
    code = ctypes.get_last_error() if code is None else code
    return PipeError(code, f"{what}: {ctypes.FormatError(code).strip()}", None, code)


def _process_sid(process):
    """The user SID (string) of a process handle."""
    k, a = _windows()
    token = wintypes.HANDLE()
    if not a.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
        raise _error("OpenProcessToken")
    try:
        size = wintypes.DWORD()
        a.GetTokenInformation(token, TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        if not a.GetTokenInformation(token, TOKEN_USER_CLASS, buffer, size, ctypes.byref(size)):
            raise _error("GetTokenInformation")
        sid = ctypes.c_void_p.from_buffer(buffer).value          # TOKEN_USER.User.Sid
        text = wintypes.LPWSTR()
        if not a.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise _error("ConvertSidToStringSid")
        try:
            return text.value
        finally:
            k.LocalFree(text)
    finally:
        k.CloseHandle(token)


def user_sid():
    """This process's user SID, e.g. S-1-5-21-...-1001."""
    k, _ = _windows()
    return _process_sid(k.GetCurrentProcess())


def pipe_name(sid=None):
    return PREFIX + (sid or user_sid())


class Channel:
    """One end of a pipe connection: lines in and out; close() from any thread ends the waits (the handle
    is released once no operation uses it any more)."""

    def __init__(self, handle):
        k, _ = _windows()
        self.handle = handle
        self._stop = k.CreateEventW(None, True, False, None)
        self._buffer = b""
        self._write_lock = threading.Lock()
        self._state = threading.Lock()
        self._closed = False
        self._using = 0

    def _wait(self, what, start):
        """start(overlapped) begins the operation -> bytes moved; PipeError when it fails or close() came."""
        k, _ = _windows()
        with self._state:
            if self._closed:
                raise PipeError(ERROR_OPERATION_ABORTED, f"{what}: closed", None, ERROR_OPERATION_ABORTED)
            self._using += 1
        event = k.CreateEventW(None, True, False, None)
        try:
            overlapped = _Overlapped(hEvent=event)
            done = wintypes.DWORD()
            if not start(ctypes.byref(overlapped), ctypes.byref(done)):
                code = ctypes.get_last_error()
                if code == ERROR_PIPE_CONNECTED:
                    return 0
                if code != ERROR_IO_PENDING:
                    raise _error(what, code)
                handles = (wintypes.HANDLE * 2)(event, self._stop)
                if k.WaitForMultipleObjects(2, handles, False, INFINITE) != WAIT_OBJECT_0:
                    k.CancelIoEx(self.handle, ctypes.byref(overlapped))
                    k.GetOverlappedResult(self.handle, ctypes.byref(overlapped), ctypes.byref(done), True)
                    raise PipeError(ERROR_OPERATION_ABORTED, f"{what}: closed", None, ERROR_OPERATION_ABORTED)
                if not k.GetOverlappedResult(self.handle, ctypes.byref(overlapped), ctypes.byref(done), False):
                    raise _error(what)
            return done.value
        finally:
            k.CloseHandle(event)
            with self._state:
                self._using -= 1
                last = self._closed and not self._using
            if last:
                self._release()

    def read_line(self):
        """The next line (bytes, without the newline); PipeError at the end of the connection."""
        k, _ = _windows()
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_LINE:
                raise PipeError(0, "message too long")
            chunk = ctypes.create_string_buffer(BUFFER)
            try:
                n = self._wait("read", lambda o, d: k.ReadFile(self.handle, chunk, BUFFER, d, o))
            except PipeError as e:
                if e.winerror != ERROR_MORE_DATA:
                    raise
                n = BUFFER
            if n == 0:
                raise PipeError(ERROR_BROKEN_PIPE, "the other end closed the pipe", None, ERROR_BROKEN_PIPE)
            self._buffer += chunk.raw[:n]
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line

    def read(self):
        return decode(self.read_line())

    def send(self, message):
        k, _ = _windows()
        data = encode(message)
        with self._write_lock:
            while data:
                n = self._wait("write", lambda o, d: k.WriteFile(self.handle, data, len(data), d, o))
                data = data[n:]

    def close(self):
        k, _ = _windows()
        with self._state:
            if self._closed:
                return
            self._closed = True
            idle = not self._using
            k.SetEvent(self._stop)
        if idle:
            self._release()

    def _release(self):
        k, _ = _windows()
        k.CloseHandle(self.handle)
        k.CloseHandle(self._stop)


class _ServerChannel(Channel):
    def _release(self):
        k, _ = _windows()
        k.DisconnectNamedPipe(self.handle)
        super()._release()


class Server:
    """The agent's end: serve(channel) runs in a thread of its own for each client."""

    def __init__(self, serve, name=None):
        self.serve = serve
        self.sid = user_sid()
        self.name = name or pipe_name(self.sid)
        self._first = True
        self._closing = False
        self._channels = set()
        self._lock = threading.Lock()
        self._pending = self._spare = None
        self._thread = threading.Thread(target=self._accept, name="pipe", daemon=True)
        self._security = self._descriptor()
        self._pending = self._instance()       # the first instance at once: PipeError if the name is taken
        # a second one, already connectable: while the first is handed over to its client and the next
        # is made, a client finds one (else: busy, or for a moment no pipe at all: "not running")
        self._spare = self._instance()

    def _descriptor(self):
        _, a = _windows()
        descriptor = ctypes.c_void_p()
        # protected DACL, generic all to this user only (no inheritance from the pipe file system)
        if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;;GA;;;{self.sid})", 1,
                                                                      ctypes.byref(descriptor), None):
            raise _error("security descriptor")
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        return descriptor, attributes

    def _instance(self):
        k, _ = _windows()
        flags = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | (FILE_FLAG_FIRST_PIPE_INSTANCE if self._first else 0)
        handle = k.CreateNamedPipeW(self.name, flags,
                                    PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                    PIPE_UNLIMITED_INSTANCES, BUFFER, BUFFER, 0, ctypes.byref(self._security[1]))
        if handle in (None, INVALID_HANDLE):
            code = ctypes.get_last_error()
            if self._first and code == ERROR_ACCESS_DENIED:
                raise PipeError(code, f"{self.name} is already served (another agent of this user, or "
                                      "another user took the name)", None, code)
            raise _error("CreateNamedPipe", code)
        self._first = False
        return _ServerChannel(handle)

    def start(self):
        self._thread.start()

    def _accept(self):
        k, _ = _windows()
        while not self._closing:
            channel = self._pending
            try:
                channel._wait("connect", lambda o, d: k.ConnectNamedPipe(channel.handle, o))
                failed = False
            except PipeError:
                failed = True          # closed, or the client left before (ERROR_NO_DATA)
            self._pending, self._spare = self._spare, None
            try:
                if not self._closing:
                    self._spare = self._instance()
            except PipeError:
                pass                   # tried again after the next connection
            if self._pending is None:
                self._pending, self._spare = self._spare or self._instance(), None
            if failed:
                channel.close()
                if self._closing:
                    return
                continue
            with self._lock:
                if self._closing:
                    channel.close()
                    return
                self._channels.add(channel)
            threading.Thread(target=self._client, args=(channel,), name="pipe client", daemon=True).start()

    def _client(self, channel):
        try:
            self.serve(channel)
        finally:
            with self._lock:
                self._channels.discard(channel)
            channel.close()

    def close(self):
        """No more clients; the connections are closed (their threads end)."""
        with self._lock:
            self._closing = True
            channels = list(self._channels)
        for pending in (self._pending, self._spare):
            if pending is not None:
                pending.close()
        for channel in channels:
            channel.close()
        if self._thread.is_alive():
            self._thread.join(2)
        k, _ = _windows()
        k.LocalFree(self._security[0])


def connect(name=None, wait_ms=2000):
    """A client channel to the agent of this user; PipeError when none serves the pipe (winerror
    ERROR_FILE_NOT_FOUND), Refused when the process serving it is another user's."""
    k, _ = _windows()
    sid = user_sid()
    name = name or pipe_name(sid)
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        handle = k.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING,
                               FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None)
        if handle not in (None, INVALID_HANDLE):
            break
        code = ctypes.get_last_error()
        if code != ERROR_PIPE_BUSY or time.monotonic() >= deadline:
            raise _error("the Mekatronik agent", code)
        if not k.WaitNamedPipeW(name, max(1, int((deadline - time.monotonic()) * 1000))):
            time.sleep(0.02)         # the instance went away meanwhile: try again
    channel = Channel(handle)
    try:
        pid = wintypes.ULONG()
        if not k.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
            raise _error("GetNamedPipeServerProcessId")
        process = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            raise Refused(ERROR_ACCESS_DENIED, f"the process serving {name} (pid {pid.value}) cannot be checked")
        try:
            owner = _process_sid(process)
        finally:
            k.CloseHandle(process)
        if owner != sid:
            raise Refused(ERROR_ACCESS_DENIED, f"the process serving {name} (pid {pid.value}) is another "
                                               f"user's ({owner}): not used")
    except BaseException:
        channel.close()
        raise
    return channel
