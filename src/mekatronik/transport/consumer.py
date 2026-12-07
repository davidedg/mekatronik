"""The reports of interface 1 (consumer keys: media keys and the launch keys' `fd nn`), read with
libusb where no HID driver has the interface (Windows: WinUSB on interface 1, `mekatronik driver`).

One interrupt read of 4 bytes (the endpoint's size: a larger buffer never completes) is always
pending, with no timeout: a read cancelled while the keyboard sends loses that report (seen with a 1 s
timeout, 2026-12-06). So the read is libusb's asynchronous kind, sent again from its own completion,
with a thread handling libusb's events; stop() cancels it. On Windows the cancel completes about 2 s
later (WinUSB; measured: 2.0 s every time, also with the interface released at once), so stop()
returns at once and the thread releases the interface when the cancel has completed.

The read goes through the pyusb device of the direct.Keyboard (the same libusb handle: WinUSB lets one
handle open the interface), outside its lock: the control requests go on meanwhile.
"""
import ctypes
import logging
import sys
import threading

import usb.core
import usb.util

log = logging.getLogger("mekatronik")
INTERFACE = 1
ENDPOINT = 0x82
SIZE = 4
SET_IDLE = (0x21, 0x0A)          # HID class request to the interface: report only on change
INTERRUPT = 3                    # LIBUSB_TRANSFER_TYPE_INTERRUPT
COMPLETED, ERROR, TIMED_OUT, CANCELLED, STALL, NO_DEVICE, OVERFLOW = range(7)
STATUS = {ERROR: "transfer error", TIMED_OUT: "timed out", CANCELLED: "cancelled", STALL: "stall",
          NO_DEVICE: "the keyboard was unplugged", OVERFLOW: "overflow"}
EVENTS_EVERY_US = 200000


class _Transfer(ctypes.Structure):
    pass


_FUNCTYPE = ctypes.WINFUNCTYPE if sys.platform == "win32" else ctypes.CFUNCTYPE   # LIBUSB_CALL
_CALLBACK = _FUNCTYPE(None, ctypes.POINTER(_Transfer))
_Transfer._fields_ = [("dev_handle", ctypes.c_void_p), ("flags", ctypes.c_uint8), ("endpoint", ctypes.c_ubyte),
                      ("type", ctypes.c_ubyte), ("timeout", ctypes.c_uint), ("status", ctypes.c_int),
                      ("length", ctypes.c_int), ("actual_length", ctypes.c_int), ("callback", _CALLBACK),
                      ("user_data", ctypes.c_void_p), ("buffer", ctypes.c_void_p),
                      ("num_iso_packets", ctypes.c_int)]


class _Timeval(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long)]


def _prototypes(lib):
    if getattr(lib, "_mekatronik_async", False):
        return
    lib.libusb_alloc_transfer.argtypes = (ctypes.c_int,)
    lib.libusb_alloc_transfer.restype = ctypes.POINTER(_Transfer)
    lib.libusb_submit_transfer.argtypes = (ctypes.POINTER(_Transfer),)
    lib.libusb_submit_transfer.restype = ctypes.c_int
    lib.libusb_cancel_transfer.argtypes = (ctypes.POINTER(_Transfer),)
    lib.libusb_cancel_transfer.restype = ctypes.c_int
    lib.libusb_free_transfer.argtypes = (ctypes.POINTER(_Transfer),)
    lib.libusb_free_transfer.restype = None
    lib.libusb_handle_events_timeout_completed.argtypes = (ctypes.c_void_p, ctypes.POINTER(_Timeval),
                                                           ctypes.POINTER(ctypes.c_int))
    lib.libusb_handle_events_timeout_completed.restype = ctypes.c_int
    lib._mekatronik_async = True


class Reader:
    def __init__(self, dev, port, on_report, on_end):
        """dev: the pyusb device of the keyboard; on_report(bytes) and on_end(why or None after stop())
        are called in the reader's thread."""
        self.dev, self.port = dev, port
        self.on_report, self.on_end = on_report, on_end
        self.stopping = False
        self.done = threading.Event()
        self._lock = threading.Lock()   # the transfer is freed only after done: stop() never cancels a freed one
        self._why = None
        self._thread = None

    def start(self):
        """Claim interface 1 and start reading; DeviceError-free: usb.core.USBError when the interface
        cannot be claimed (errno EACCES: another program has it)."""
        backend = self.dev._ctx.backend
        self.lib, self.ctx = backend.lib, backend.ctx
        _prototypes(self.lib)
        usb.util.claim_interface(self.dev, INTERFACE)
        try:
            try:   # as the HID driver does: a report only when the keys change
                self.dev.ctrl_transfer(*SET_IDLE, 0, INTERFACE, None, 1000)
            except usb.core.USBError as e:
                log.info("keyboard on port %s: SET_IDLE: %s", self.port, e)
            self._buffer = ctypes.create_string_buffer(SIZE)
            self._callback = _CALLBACK(self._completed)    # kept: libusb calls it
            self._transfer = self.lib.libusb_alloc_transfer(0)
            if not self._transfer:
                raise usb.core.USBError("no memory for a transfer")
            t = self._transfer.contents
            t.dev_handle, t.endpoint, t.type, t.timeout = self.dev._ctx.handle.handle, ENDPOINT, INTERRUPT, 0
            t.length, t.buffer, t.callback = SIZE, ctypes.cast(self._buffer, ctypes.c_void_p), self._callback
            rc = self.lib.libusb_submit_transfer(self._transfer)
            if rc:
                self.lib.libusb_free_transfer(self._transfer)
                raise usb.core.USBError(f"interrupt read not started (libusb error {rc})")
        except BaseException:
            usb.util.release_interface(self.dev, INTERFACE)
            raise
        self._thread = threading.Thread(target=self._events, name=f"consumer {self.port}", daemon=True)
        self._thread.start()

    def _completed(self, transfer):
        t = transfer.contents
        if t.status == COMPLETED and not self.stopping:
            try:
                self.on_report(ctypes.string_at(t.buffer, t.actual_length))
            except Exception:
                log.exception("consumer report on port %s", self.port)
        with self._lock:
            if t.status == COMPLETED and not self.stopping:
                rc = self.lib.libusb_submit_transfer(transfer)
                if rc == 0:
                    return
                self._why = f"interrupt read not sent again (libusb error {rc})"
            elif not self.stopping:
                self._why = STATUS.get(t.status, f"status {t.status}")
            self.done.set()

    def _events(self):
        tv, completed = _Timeval(0, EVENTS_EVERY_US), ctypes.c_int(0)
        while not self.done.is_set():
            self.lib.libusb_handle_events_timeout_completed(self.ctx, ctypes.byref(tv), ctypes.byref(completed))
        self.lib.libusb_free_transfer(self._transfer)
        try:
            usb.util.release_interface(self.dev, INTERFACE)
        except usb.core.USBError:
            pass   # unplugged
        try:
            self.on_end(None if self.stopping else self._why)
        except Exception:
            log.exception("end of the consumer reader on port %s", self.port)

    def stop(self):
        """Cancel the read; returns at once (the end comes through on_end(None))."""
        with self._lock:
            if self.stopping or self._thread is None:
                return
            self.stopping = True
            if not self.done.is_set():
                self.lib.libusb_cancel_transfer(self._transfer)

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
