"""A keyboard for the tests: answers the requests as the firmware does (protocol docs), and raises
Hung on the requests that hang the real one, so a test fails if the tool ever sends them:
a `13` after a `13` on a profile with more than 4096 bytes of data (seen), and, never tried on their
own, a `13` on a never-written profile, with wValue other than 0 or for more than 4096 bytes; any
request or value the tool must not send.
Seen to work: whole or partial reads of a shorter profile, one after the other, also after a write
of more than 4096 bytes.
`failures` makes the next requests fail: an errno, (errno, seconds) to fail after a while, "empty"
for a read answered with no data, or ("lost", seconds) for a write that completes after a while
without being applied (a `31` sent while the keyboard is busy, test 6). `busy` makes the keyboard refuse (stall) the requests that
follow a write while it stores it, as the real one does (2026-10-24): {bRequest: [refused requests
after its first write, after its second, ...]}.
"""
import dataclasses
import errno
import time

import usb.core

from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb

FIRMWARE_135 = bytes.fromhex("52 53 30 03 01 35 38 00 c0 00 00 64 00 a0 01 00")
STATUS = bytes.fromhex("01 03 01 03 03 03 03 01")
ERASED = tb.DeviceImage(tb.DEFAULT_MATRIX, b"\xff" * tb.INDEX_SIZE, b"", bytes(tb.KEYMAP_SIZE))


class Hung(Exception):
    """A request that hangs the firmware (the real keyboard would need a power cycle)."""


class Clock:
    """For Keyboard(sleep=clock.sleep, clock=clock): sleeping advances it; the sleeps are kept."""
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


class FakeKeyboard:
    def __init__(self, slots=None, active=1, firmware=FIRMWARE_135, port=(1, 3)):
        self.slots = slots or {}  # slot -> DeviceImage as written; a missing slot was never written
        self.active, self.firmware = active, firmware
        self.bus, self.port_numbers, self.address = 1, port, 5
        self.requests = []        # (bRequest, wValue, wIndex, wLength)
        self.errno = None         # set: every request fails with this error
        self.failures = []        # for the next requests, one each: None, errno or (errno, seconds)
        self.long_read = False    # a `13` was sent to a profile with more than 4096 bytes
        self.mode = None
        self.iss = {}             # slot -> wValue of `1a`
        self.data = {}            # slot -> data written so far after the last `10`
        self.busy = {}            # bRequest -> [requests refused after each of its writes]
        self.refusing = 0         # requests still to refuse (storing)
        self.status = bytearray(STATUS)  # `04`; byte 7 is the active profile
        self.logo = rq.LIGHT_PULSE        # not in `04`
        self.clock = None                 # set (a Clock): the time of each request goes into times
        self.times = []

    def ctrl_transfer(self, request_type, request, wvalue=0, windex=0, data_or_length=0, timeout=None):
        out = request_type == rq.REQUEST_TYPE_OUT
        self.requests.append((request, wvalue, windex, len(data_or_length) if out else data_or_length))
        if self.clock:
            self.times.append(self.clock())
        if self.refusing:
            self.refusing -= 1
            raise usb.core.USBError("busy", errno=errno.EPIPE)
        failure = self.failures.pop(0) if self.failures else self.errno
        if failure == "empty":
            return b""
        if isinstance(failure, tuple) and failure[0] == "lost":
            time.sleep(failure[1])
            return len(data_or_length)
        if isinstance(failure, tuple):
            time.sleep(failure[1])
            failure = failure[0]
        if failure:
            raise usb.core.USBError("fake failure", errno=failure)
        if out:
            written = self._write(request, wvalue, windex, bytes(data_or_length))
            self.refusing = self.busy[request].pop(0) if self.busy.get(request) else 0
            return written
        return self._read(request, wvalue, windex, data_or_length)

    def _read(self, request, wvalue, windex, length):
        image = self.slots.get(windex)
        if request == rq.READ_FIRMWARE:
            reply = self.firmware
        elif request == rq.READ_PROFILE:
            reply = bytes([self.active])
        elif request == rq.READ_STATUS:
            reply = bytes(self.status[:7]) + bytes([self.active])
        elif request not in (rq.READ_INDEX, rq.READ_MATRIX, rq.READ_DATA, rq.READ_KEYMAP) or windex not in rq.PROFILES:
            raise Hung(f"unknown request {request:02x} wIndex {windex}")
        elif request == rq.READ_INDEX:
            reply = image.index if image else ERASED.index
        elif request == rq.READ_MATRIX:
            reply = image.matrix if image else tb.DEFAULT_MATRIX
        elif request == rq.READ_DATA:
            if image is None or wvalue != 0 or length > tb.DATA_BLOCK or self.long_read:
                raise Hung(f"13 wValue {wvalue:04x} wLength {length} on slot {windex}"
                           + (" after a read of a profile above 4096 bytes" if self.long_read else ""))
            self.long_read = len(image.data) > tb.DATA_BLOCK
            reply = image.data
        else:  # 17: right for profile 1 only, profiles 2 and 3 read 16 and 32 bytes further on
            keymap = image.keymap if image else ERASED.keymap
            reply = (keymap[1:] + bytes(64))[16 * (windex - 1):][:tb.KEYMAP_READ_SIZE]
        return reply[:length]

    def _write(self, request, wvalue, windex, data):
        tables = {rq.WRITE_MATRIX: ("matrix", tb.MATRIX_SIZE), rq.WRITE_INDEX: ("index", tb.INDEX_SIZE),
                  rq.WRITE_KEYMAP: ("keymap", tb.KEYMAP_SIZE)}
        if request in tables:
            name, size = tables[request]
            if windex not in rq.PROFILES or wvalue != 0 or len(data) != size:
                raise Hung(f"{request:02x} wValue {wvalue:04x} wIndex {windex} with {len(data)} bytes")
            image = self.slots.get(windex) or ERASED
            if request == rq.WRITE_INDEX:
                self.data[windex] = b""
                image = dataclasses.replace(image, data=b"")
            self.slots[windex] = dataclasses.replace(image, **{name: data})
        elif request == rq.WRITE_DATA:
            image = self.slots.get(windex)
            total = tb.decode_index(image.index)[0] if image else 0
            written = self.data.get(windex)
            if (windex not in rq.PROFILES or written is None or wvalue != len(written) or wvalue % tb.DATA_BLOCK
                    or not 0 < len(data) <= tb.DATA_BLOCK or wvalue + len(data) > total):
                raise Hung(f"12 wValue {wvalue:04x} wIndex {windex} with {len(data)} bytes, index total {total}")
            self.data[windex] = written + data
            if len(self.data[windex]) == total:
                self.slots[windex] = dataclasses.replace(image, data=self.data[windex])
        elif request == rq.SELECT_PROFILE and wvalue in rq.PROFILES and windex == 0 and not data:
            self.active = wvalue
        elif request == rq.SET_ISS and windex == 0 and not data:
            self.iss[self.active] = wvalue
        elif request == rq.SET_MODE and wvalue in (rq.MODE_NORMAL, rq.MODE_GAME) and windex == 0 and not data:
            self.mode = wvalue
        elif request == rq.SET_LIGHT and rq.is_light_request(wvalue, windex) and not data:
            self._light(windex & 0x7F, None if windex & 0x80 else wvalue & 0xFF)
        else:
            raise Hung(f"write {request:02x} wValue {wvalue:04x} wIndex {windex} with {len(data)} bytes")
        return len(data)

    def _light(self, zone, level):
        """`31` as seen in test 5: `04` keeps a zone's level (0 when off) and the last level sent to a zone
        that is on; the logo is not in `04`."""
        if zone == rq.LOGO:
            self.logo = rq.LIGHT_OFF if level is None else rq.LIGHT_PULSE
            return
        self.status[4 + zone] = level or 0
        if level is not None:
            self.status[1] = level
