"""Direct access to the keyboard with pyusb: vendor control requests on endpoint 0, while usbhid
keeps the three HID interfaces (no claim, no detach, no configuration change).

On Windows libusb reaches the keyboard only through an interface with the WinUSB driver: interface 1
(consumer keys) gets it (`mekatronik driver`). The libusb DLL is the one next to the programs in the
Windows package, and the libusb-package module's when run from a source tree.

Each request has its own method, and the rules that keep the firmware from hanging are kept here
(protocol docs: host-to-device/13, 17):
- nothing but `20` until the firmware is known to be supported;
- `13` only with wValue 0, on a profile whose index is valid, for exactly its total, and only when
  the total is 1-4096: after a `13` on a profile with more data (it answers the first 4096 bytes)
  the next `13` hangs the firmware, so longer data is not read at all (writing it is fine);
- `17` only for profile 1 (the others read back wrong);
- writes: only the requests of a profile write, `14`, `02` with Normal or Game, and `31` in the forms
  of the protocol module (light_request).
An instant protocol error (EIO) is noise on some hosts (Raspberry Pi 3: one `13` in two, other
requests up to one in six; once, the read sent again then got an empty reply). A read is sent again
on a protocol error or a short reply, at most EIO_RETRIES times; a write, and a `13`, only when the
error came within INSTANT_MS (before any data could pass: a `13` cut off in its data is a failed
`13`, after which nothing but `15` is sent). A write is sent again only once `15` answers: on the
Raspberry Pi a `12` sent again after an instant error never completed and the keyboard hung (the
first SETUP may have reached it); a keyboard that does not answer gets no data. A hung keyboard comes
back only when it loses power: a USB reset does not help (it refuses even the standard requests).

Pacing (device tests 2026-10-24): after a table write the keyboard stores it and refuses requests
meanwhile with a stall, for ~50 ms after `18`, `10`, `16` and 100-260 ms after a `12` block. So after
each of them: a fixed wait, then `15` until it answers (SETTLE); a refused, failed or unanswered `15`
means busy. After `14`, `1a`, `02` a short fixed pause as the Windows software (a request sent at once
after `14` or `1a` went unanswered for seconds). After each `31` LIGHT_GAP: one sent less than ~47 ms
after another either waits for the end of that time, or completes 5 s later without being applied (no
error), so a slow `31` is Busy and the lights are sent again. A write refused with a stall, or not stored within
its limit, is Busy: once `15` answers again (within RECOVER_S) the whole slot is written again, at
most SLOT_RETRIES times. A timeout or any other failure stops: nothing more is sent.
"""
import errno
import pathlib
import sys
import time

import usb.core

from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb
from mekatronik.transport import Busy, DeviceError, Gone, NotAnswering, UnsupportedFirmware
from mekatronik.transport.common import SlotRead, compare_slot, differing_lights

VENDOR_ID, PRODUCT_ID = 0x060B, 0x5253
TIMEOUT_MS = 2000
DATA_TIMEOUT_MS = 5000   # `13` takes 0.5 s for 4096 bytes
WRITE_TIMEOUT_MS = 10000  # a write ends when the keyboard has stored it: 1.5 s for 4096 bytes
EIO_RETRIES = 4
INSTANT_MS = 5

WRITES = {rq.SET_MODE, rq.WRITE_INDEX, rq.WRITE_DATA, rq.SELECT_PROFILE, rq.WRITE_KEYMAP, rq.WRITE_MATRIX,
          rq.SET_ISS, rq.SET_LIGHT}
# after a table write, in seconds: (wait before asking, interval of the `15` polls, busy after)
SETTLE = {rq.WRITE_MATRIX: (0.06, 0.025, 0.5), rq.WRITE_INDEX: (0.06, 0.025, 0.5),
          rq.WRITE_KEYMAP: (0.06, 0.025, 0.5), rq.WRITE_DATA: (0.15, 0.05, 2.5)}
PAUSE = 0.05             # after `14`, `1a`, `02`
LIGHT_GAP = 0.07         # after each `31`: the keyboard is busy ~47 ms (test 6), margin for slower hosts (user)
LIGHT_LOST_MS = 1000     # a `31` that takes longer was not applied (test 6: 4.8-5.9 s, then lost)
POLL_TIMEOUT_MS = 100
RECOVER_S = 10           # after a failure: how long to wait for `15` to answer again
RECOVER_POLL = 0.25
SLOT_RETRIES = 2


WINDOWS = sys.platform == "win32"


def owner():
    """The client module of the program that owns the keyboards when it runs: the service mekatronikd
    (transport/dbus.py) on Linux, the agent (transport/pipeclient.py) on Windows; None without one
    (Linux without PyGObject or with MEKATRONIK_BUS=none)."""
    if WINDOWS:
        from mekatronik.transport import pipeclient
        return pipeclient
    try:
        from mekatronik.transport import dbus
    except ImportError:
        return None
    return dbus if dbus.bus_type() is not None else None


def service_running():
    """Does the service mekatronikd (Linux) or the agent (Windows) own the keyboards now?"""
    client = owner()
    return client is not None and client.running()


def find(check_owner=True):
    """The connected keyboards, not opened (nothing is sent to them). Refused while the service (Linux)
    or the agent (Windows) runs: two programs sending requests at once could lose or stall them (also the
    scripts of the project). check_owner False: the owner itself looking."""
    if check_owner and service_running():
        client = owner()
        raise DeviceError(f"{client.OWNER} is running: {client.STOP_HINT}, or go through it")
    if WINDOWS:
        from mekatronik.transport import windriver
        windriver.check_vendor_driver()
    try:
        return [Keyboard(dev) for dev in usb.core.find(find_all=True, idVendor=VENDOR_ID, idProduct=PRODUCT_ID,
                                                       backend=_backend())]
    except usb.core.NoBackendError:
        if WINDOWS:
            raise DeviceError("libusb 1.0 not found: install the Python module libusb-package") from None
        raise DeviceError("libusb 1.0 is not installed (pyusb needs it)") from None


def _backend():
    """The libusb to use: the DLL of the Windows package (it holds the DLL alone, not the module that
    brings it); else the libusb-package module's when it is installed (Windows, from a source tree);
    else pyusb's own search (Linux: the system's libusb)."""
    packaged = bundled_libusb()
    if packaged:
        import usb.backend.libusb1
        return usb.backend.libusb1.get_backend(find_library=lambda name: str(packaged))
    try:
        import libusb_package
    except ImportError:
        return None
    return libusb_package.get_libusb1_backend()


def bundled_libusb():
    """The libusb DLL of the Windows package (PyInstaller: next to Python's own files), or None."""
    folder = getattr(sys, "_MEIPASS", None)
    dll = pathlib.Path(folder) / "libusb-1.0.dll" if WINDOWS and folder else None
    return dll if dll and dll.is_file() else None


def port_of(dev):
    """The USB port path as in /sys/bus/usb/devices (1-1.3): the keyboard has no serial number."""
    ports = getattr(dev, "port_numbers", None)
    return f"{dev.bus}-{'.'.join(map(str, ports))}" if ports else f"{dev.bus}-?{dev.address}"


def _short(data, limit=24):
    return data[:limit].hex(" ") + (f" ... ({len(data)} bytes)" if len(data) > limit else "")


class Keyboard:
    def __init__(self, dev, log=None, sleep=time.sleep, clock=time.monotonic):
        self.dev = dev
        self.port = port_of(dev)
        self.log = log            # called with one line per request (--verbose)
        self.sleep, self.clock = sleep, clock
        self.firmware = None      # the version, once open() has checked it
        self.failed = False
        self.request = None       # the last request sent (or being sent): `15` polls aside

    def _fail(self, request, e):
        self.failed = True
        if WINDOWS and e.errno == errno.ENOENT:
            return DeviceError(f"the keyboard on port {self.port} has not got the driver this tool needs (WinUSB on "
                               "interface 1, e.g. after moving it to another USB port): run "
                               "'mekatronik driver --repair'")
        if WINDOWS and e.errno in (errno.EACCES, errno.EPERM, errno.EBUSY):
            return DeviceError(f"the keyboard on port {self.port} is in use by another program (the Mekatronik "
                               "agent or the configuration program)")
        if e.errno in (errno.EACCES, errno.EPERM):
            return DeviceError(f"no access to the keyboard on port {self.port}: install the service mekatronikd "
                               "(or, for development, the udev rule linux/udev/70-mekatronik.rules), or run as root")
        if e.errno == errno.ENODEV:
            return Gone(f"request {request:02x} failed on port {self.port}: {e}")
        return DeviceError(f"request {request:02x} failed on port {self.port}: {e}. If the keyboard does "
                           "not type any more, unplug it and plug it back")

    def _read(self, request, wvalue, windex, length, expect=None, timeout=TIMEOUT_MS):
        if self.failed:
            raise DeviceError("not sent: an earlier request failed")
        self.request = request
        setup = f"< c0 {request:02x} {wvalue:04x} {windex:04x} {length:04x}"
        expect = length if expect is None else expect
        for attempt in range(1 + EIO_RETRIES):
            start = time.monotonic()
            try:
                reply = bytes(self.dev.ctrl_transfer(rq.REQUEST_TYPE_IN, request, wvalue, windex, length, timeout))
            except usb.core.USBError as e:
                instant = request != rq.READ_DATA or (time.monotonic() - start) * 1000 < INSTANT_MS
                if e.errno == errno.EIO and instant and attempt < EIO_RETRIES:
                    if self.log:
                        self.log(f"{setup}  protocol error, sent again")
                    continue
                raise self._fail(request, e) from None
            if len(reply) == expect:
                break
            if attempt < EIO_RETRIES:
                if self.log:
                    self.log(f"{setup}  {len(reply)} bytes instead of {expect}, sent again")
                continue
            raise DeviceError(f"request {request:02x}: {len(reply)} bytes, expected {expect}")
        if self.log:
            self.log(f"{setup}  {_short(reply)}")
        return reply

    def _write(self, request, wvalue, windex, data=b"", gap=LIGHT_GAP):
        """gap: the pause after a `31`."""
        if (request not in WRITES or (request == rq.SET_MODE and wvalue not in (rq.MODE_NORMAL, rq.MODE_GAME))
                or (request == rq.SET_LIGHT and (data or not rq.is_light_request(wvalue, windex)))):
            raise ValueError(f"request {request:02x} wValue {wvalue:04x} wIndex {windex:04x} is not one this tool sends")
        if self.failed:
            raise DeviceError("not sent: an earlier request failed")
        self.request = request
        setup = f"> 40 {request:02x} {wvalue:04x} {windex:04x} {len(data):04x}"
        for attempt in range(1 + EIO_RETRIES):
            start = time.monotonic()
            try:
                sent = self.dev.ctrl_transfer(rq.REQUEST_TYPE_OUT, request, wvalue, windex, data, WRITE_TIMEOUT_MS)
                break
            except usb.core.USBError as e:
                ms = (time.monotonic() - start) * 1000
                if e.errno == errno.EIO and ms < INSTANT_MS and attempt < EIO_RETRIES:
                    self._after_instant_error(request, setup)
                    continue
                if e.errno == errno.EPIPE:
                    if self.log:
                        self.log(f"{setup}  refused (stall)")
                    raise Busy(f"request {request:02x} refused (stall)") from None
                raise self._fail(request, e) from None
        if self.log:
            self.log(f"{setup}  {_short(data)}")
        if sent != len(data):
            self.failed = True
            raise DeviceError(f"request {request:02x}: {sent} bytes written of {len(data)}")
        if request == rq.SET_LIGHT:
            ms = (time.monotonic() - start) * 1000
            if ms > LIGHT_LOST_MS:
                if self.log:
                    self.log(f"  {request:02x} took {ms:.0f} ms: not applied")
                raise Busy(f"request {request:02x} took {ms / 1000:.1f} s: not applied")
            self.sleep(gap)
        else:
            self._settle(request, len(data))

    def _poll(self):
        """One `15` with a short timeout -> (answered, what happened, for the log)."""
        start = time.monotonic()
        try:
            reply = self.dev.ctrl_transfer(rq.REQUEST_TYPE_IN, rq.READ_PROFILE, 0, 0, 1, POLL_TIMEOUT_MS)
        except usb.core.USBError as e:
            if e.errno in (errno.ENODEV, errno.EACCES, errno.EPERM):
                raise self._fail(rq.READ_PROFILE, e) from None
            return False, errno.errorcode.get(e.errno, str(e.errno))
        if len(reply) != 1:
            return False, f"{len(reply)} bytes"
        return True, f"answered in {(time.monotonic() - start) * 1000:.0f} ms"

    def _ready(self):
        """One `15` with a short timeout: did the keyboard answer (not busy)?"""
        return self._poll()[0]

    def _after_instant_error(self, request, setup):
        """Before a write that failed at once is sent again: the usual wait, then `15` until it answers
        (module docstring); NotAnswering after RECOVER_S."""
        self.sleep(LIGHT_GAP if request == rq.SET_LIGHT else SETTLE.get(request, (PAUSE,))[0])
        start, seen = self.clock(), []
        while True:
            answered, what = self._poll()
            if seen and seen[-1][0] == what:
                seen[-1][1] += 1
            else:
                seen.append([what, 1])
            polls = ", ".join(kind + (f" x{n}" if n > 1 else "") for kind, n in seen)
            if answered:
                break
            if self.clock() - start >= RECOVER_S:
                self.failed = True
                if self.log:
                    self.log(f"{setup}  protocol error at once; then 15: {polls}")
                raise NotAnswering(f"request {request:02x} failed at once on port {self.port}, then the keyboard did "
                                   f"not answer for {RECOVER_S} s: most likely hung (unplug it and plug it back)")
            self.sleep(RECOVER_POLL)
        if self.log:
            self.log(f"{setup}  protocol error at once; then 15: {polls}; sent again")

    def _settle(self, request, length):
        """After a write: wait until the keyboard has stored it (module docstring); Busy past the limit.
        length: of the data written (the Windows pacing of the debug tools uses it)."""
        if request not in SETTLE:
            self.sleep(PAUSE)
            return
        wait, interval, limit = SETTLE[request]
        start, refused = self.clock(), 0
        self.sleep(wait)
        while not self._ready():
            refused += 1
            if self.clock() - start >= limit:
                raise Busy(f"the keyboard was still busy {limit} s after request {request:02x}")
            self.sleep(interval)
        if refused and self.log:
            self.log(f"  busy after {request:02x}: {refused} polls of 15 refused, "
                     f"ready after {(self.clock() - start) * 1000:.0f} ms")

    def _wait_answer(self):
        """After a failure: until `15` answers again, at most RECOVER_S -> True, else False."""
        start = self.clock()
        while not self._ready():
            if self.clock() - start >= RECOVER_S:
                return False
            self.sleep(RECOVER_POLL)
        return True

    def open(self):
        """Read the firmware information (`20`) and refuse a firmware that was not tested."""
        reply = self._read(rq.READ_FIRMWARE, 0, 0, rq.FIRMWARE_SIZE)
        version = rq.firmware_version(reply)
        if version is None:
            self.failed = True
            raise UnsupportedFirmware(f"keyboard on port {self.port}: firmware not supported "
                                      f"({reply[:rq.FIRMWARE_ID_SIZE].hex(' ')}); tested: "
                                      + ", ".join(rq.SUPPORTED_FIRMWARE.values()))
        self.firmware = version
        return version

    def _opened(self):
        if self.firmware is None:
            raise DeviceError("firmware not checked yet (open first)")

    def active_profile(self):
        self._opened()
        return self._read(rq.READ_PROFILE, 0, 0, 1)[0]

    def answers(self):
        """After a failed request: does the keyboard answer `15` again within RECOVER_S? (False: most
        likely hung). Nothing else is sent afterwards."""
        self.failed = True
        try:
            return self._wait_answer()
        except DeviceError:
            return False

    def status(self):
        self._opened()
        return rq.parse_status(self._read(rq.READ_STATUS, 0, 0, rq.STATUS_SIZE))

    def read_index(self, slot):
        self._opened()
        return self._read(rq.READ_INDEX, 0, slot, tb.INDEX_SIZE)

    def read_slot(self, slot):
        """Index (`11`), then, when it is valid: matrix (`19`), the data (`13`) when it is at most
        4096 bytes, and for profile 1 the key map (`17`)."""
        self._opened()
        if slot not in rq.PROFILES:
            raise ValueError(f"slot {slot}")
        index = self.read_index(slot)
        try:
            tb.decode_index(index)
        except ValueError:
            return SlotRead(slot, index, None)
        matrix = self._read(rq.READ_MATRIX, 0, slot, tb.MATRIX_SIZE)
        length = tb.readable_length(index)
        data = b""
        if length:
            data = self._read(rq.READ_DATA, 0, slot, length, timeout=DATA_TIMEOUT_MS)
        keymap = None
        if slot == 1:
            keymap = self._read(rq.READ_KEYMAP, 0, slot, tb.KEYMAP_SIZE, expect=tb.KEYMAP_READ_SIZE)
        return SlotRead(slot, index, tb.DeviceImage(matrix, index, data, keymap))

    def select(self, slot):
        """Make a slot active (`14`); the keyboard releases all keys on the computer."""
        self._opened()
        if slot not in rq.PROFILES:
            raise ValueError(f"slot {slot}")
        self._write(rq.SELECT_PROFILE, slot, 0)

    def set_mode(self, mode):
        self._opened()
        self._write(rq.SET_MODE, mode, 0)

    def set_lights(self, zones, gap=LIGHT_GAP, on_retry=None):
        """The four `31` for (wasd, arrows, keypad, logo), each followed by gap seconds. When the keyboard
        refuses one (Busy), all four are sent again once it answers, at most SLOT_RETRIES times."""
        self._opened()
        requests = rq.light_requests(zones)
        for attempt in range(1 + SLOT_RETRIES):
            try:
                for wvalue, windex in requests:
                    self._write(rq.SET_LIGHT, wvalue, windex, gap=gap)
                return
            except Busy as e:
                self.sleep(LIGHT_GAP)  # nothing inside the busy time after a `31`, not even `15`
                if not self._wait_answer():
                    self.failed = True
                    raise NotAnswering(f"{e}; then no answer for {RECOVER_S} s") from None
                if attempt == SLOT_RETRIES:
                    self.failed = True
                    raise Busy(f"{e}, also after sending the lights {1 + SLOT_RETRIES} times") from None
                if on_retry:
                    on_retry(f"{e}: lights sent again ({attempt + 1} of {SLOT_RETRIES})")

    def verify_lights(self, zones):
        """Read `04` after set_lights -> the names of zones 0-2 whose level differs ([] when all match).
        The logo, and off from level 0, cannot be read back."""
        return differing_lights(self.status(), zones)

    def write_slot(self, slot, image, active_after, on_retry=None):
        """Write a whole profile to a slot in the order of the Windows software: `18`, `10`, `12` blocks
        (none when there is no data), `16`, `14` slot, `1a` (it goes to the active profile), and `14`
        active_after when that is another slot. When the keyboard is Busy, the slot is written again
        from `18` once it answers, at most SLOT_RETRIES times; on_retry gets a line for each. More
        macro data than DATA_LIMIT is never sent."""
        self._opened()
        if slot not in rq.PROFILES or active_after not in rq.PROFILES:
            raise ValueError(f"slot {slot}, then {active_after}")
        total, _ = tb.decode_index(image.index)
        if len(image.data) != total or image.keymap is None or len(image.keymap) != tb.KEYMAP_SIZE or image.iss is None:
            raise ValueError("not a whole profile image (data length, key map or Instant Shift)")
        if total > tb.DATA_LIMIT:
            raise ValueError(f"{total} bytes of macro data, at most {tb.DATA_LIMIT}")
        for attempt in range(1 + SLOT_RETRIES):
            try:
                self._write_slot(slot, image, active_after)
                return
            except Busy as e:
                if not self._wait_answer():
                    self.failed = True
                    raise NotAnswering(f"{e}; then no answer for {RECOVER_S} s") from None
                if attempt == SLOT_RETRIES:
                    self.failed = True
                    raise Busy(f"{e}, also after writing the slot {1 + SLOT_RETRIES} times") from None
                if on_retry:
                    on_retry(f"{e}: written again ({attempt + 1} of {SLOT_RETRIES})")

    def _write_slot(self, slot, image, active_after):
        self._write(rq.WRITE_MATRIX, 0, slot, image.matrix)
        self._write(rq.WRITE_INDEX, 0, slot, image.index)
        for offset, block in tb.data_blocks(image.data):
            self._write(rq.WRITE_DATA, offset, slot, block)
        self._write(rq.WRITE_KEYMAP, 0, slot, image.keymap)
        self._write(rq.SELECT_PROFILE, slot, 0)
        self._write(rq.SET_ISS, image.iss, 0)
        if active_after != slot:
            self._write(rq.SELECT_PROFILE, active_after, 0)

    def verify_slot(self, slot, image):
        """Read a written slot back -> the tables that differ from the image ([] when all match).
        What cannot be read back (Instant Shift, data above 4096 bytes, key map of profiles 2-3) is
        not compared."""
        return compare_slot(self.read_slot(slot), image)
