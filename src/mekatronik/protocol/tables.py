"""The tables of a profile as bytes (protocol docs: formats/).

A profile is four tables (key matrix, macro index, macro data, macro-key map) plus the Instant
Shift value. Multi-byte integers inside the tables are big-endian.
"""
import struct
from dataclasses import dataclass

MATRIX_SIZE = 160
INDEX_SIZE = 105
KEYMAP_SIZE = 63
KEYMAP_READ_SIZE = 40   # `17` returns the 20 pairs without the leading count
ENTRIES = 20            # macro keys: T1-T12, then T13-T20
T_KEYS = 12             # T1-T12, the dedicated keys
SLOT_KEYS = 8           # T13-T20, standard keys turned into macro keys
DATA_MAX = 0xFFFF       # offsets and lengths in the index are 16-bit
DATA_LIMIT = 16326      # the most macro data written to a profile: the largest tried, which the three
                        # slots held at once (device test 2026-10-24)
DATA_BLOCK = 4096       # largest block of one `12` write and of one `13` read

# Key codes of the firmware in the matrix besides HID usages.
T_CODE = 0xCC           # T1-T12: cc to d7
SLOT_CODE = 0xD8        # T13-T20: d8 to df
PROFILE_KEY_CODES = (0xF1, 0xF2, 0xF3)

# The default matrix: what every key types, as the keyboard holds it before any change.
DEFAULT_MATRIX = bytes.fromhex(
    "1d 1e cc b0 e6 b3 cd ed 06 20 ce b4 b5 cf e4 d0"  # 00
    "09 3a 3e d1 e2 d2 d3 d4 28 3b 3f d5 d6 e1 d7 00"  # 10
    "29 0e 13 f1 f2 f3 e0 b7 2c 21 87 e3 b4 8b 8a 88"  # 20
    "04 3d 12 c6 c9 91 90 e7 2b 35 40 1c 4d 24 33 53"  # 30
    "16 2d 41 18 2f 25 49 11 07 2e 42 0c 30 26 34 64"  # 40
    "1a 2a 44 46 4a 4c 0b 37 08 0f 45 47 48 4b 32 38"  # 50
    "14 0d 43 89 31 27 4e 36 65 0a 52 05 5f 5c 59 39"  # 60
    "19 22 54 50 60 5d 5a 62 15 23 55 61 51 5e 5b 63"  # 70
    "17 3c 56 57 85 4f 58 10 1b 1f ec b1 eb e5 b6 b2"  # 80
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00"  # 90: not used
)
# Codes of the dedicated keys that are not HID usages (media, volume, backlight, mode keys).
VENDOR_CODES = frozenset({0xB0, 0xB1, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xB7, 0xC6, 0xC9, 0xEB, 0xEC, 0xED})

# Functions of a macro index entry.
FUNC_NONE = 0x00
FUNC_SINGLE_KEY = 0x10
FUNC_LAUNCH = 0x11
FUNC_MACRO = 0x20

# Repeat byte of the macro-key map.
REPEAT_UNSET = 0x00
REPEAT_ONCE = 0x01      # once, or the count of the end event
REPEAT_HOLD = 0x02      # while the key is held
REPEAT_TOGGLE = 0x03    # until the key is pressed again

# Macro events, 3 bytes each.
EV_KEY = 0x84           # 84 usage 01/00: press/release
EV_END = 0x86           # 86 00 count
EV_DELAY = 0x87         # 87 hh ll: delay in units of 50 ms
DELAY_UNIT_MS = 50
LAUNCH_MARK = 0xFD      # launch data: number byte (key number from 1, and the slot), fd
LAUNCH_SLOT_SHIFT, LAUNCH_KEY_MASK = 5, 0x1F


def is_dedicated_code(code):
    """A code of the default matrix that is not a standard key: T keys, profile keys, other firmware codes."""
    return T_CODE <= code < T_CODE + T_KEYS or code in PROFILE_KEY_CODES or code in VENDOR_CODES


@dataclass(frozen=True)
class IndexEntry:
    function: int
    offset: int
    length: int


def encode_index(entries, share=False):
    """20 (function, data) pairs -> (index table, macro data), the data packed in entry order.
    share: a macro with the same bytes as an earlier one points at its data instead of a copy
    (two entries with the same offset and length share their data)."""
    if len(entries) != ENTRIES:
        raise ValueError(f"{len(entries)} index entries, need {ENTRIES}")
    table, data, placed = bytearray(), bytearray(), {}
    for function, chunk in entries:
        if function == FUNC_NONE and chunk:
            raise ValueError("data for an entry without function")
        offset = placed.get(chunk) if share and function == FUNC_MACRO else None
        if offset is None:
            offset = len(data) if chunk else 0
            data += chunk
            if function == FUNC_MACRO:
                placed[chunk] = offset
        table += struct.pack(">BHH", function, offset, len(chunk))
    if len(data) > DATA_MAX:
        raise ValueError(f"{len(data)} bytes of macro data, at most {DATA_MAX}")
    return struct.pack(">BHH", ENTRIES, INDEX_SIZE, len(data)) + table, bytes(data)


def is_erased(index):
    """A profile that was never written: its index is all ff (dangerous to read or use)."""
    return bytes(index) == b"\xff" * INDEX_SIZE


def decode_index(index):
    """Index table -> (total data length, 20 IndexEntry). ValueError if it is not a valid index."""
    if len(index) != INDEX_SIZE:
        raise ValueError(f"index of {len(index)} bytes, need {INDEX_SIZE}")
    count, size, total = struct.unpack_from(">BHH", index)
    if (count, size) != (ENTRIES, INDEX_SIZE):
        raise ValueError(f"not a macro index: starts {bytes(index[:3]).hex(' ')}")
    return total, [IndexEntry(*struct.unpack_from(">BHH", index, 5 + 5 * i)) for i in range(ENTRIES)]


def readable_length(index):
    """How many bytes of macro data `13` may ask for: the total, when it is at most 4096. 0 when
    there is nothing to read, when the index is erased or not valid, and when the data is longer:
    `13` answers only its first 4096 bytes, and after that the next `13` hangs the firmware."""
    if is_erased(index):
        return 0
    try:
        total, _ = decode_index(index)
    except ValueError:
        return 0
    return total if total <= DATA_BLOCK else 0


def encode_keymap(pairs):
    """20 (id, repeat) pairs -> the 63-byte macro-key map."""
    if len(pairs) != ENTRIES:
        raise ValueError(f"{len(pairs)} key map pairs, need {ENTRIES}")
    body = bytes(b for pair in pairs for b in pair)
    return bytes([ENTRIES]) + body + bytes(KEYMAP_SIZE - 1 - len(body))


def decode_keymap(table):
    """The 63 bytes written with `16`, or the 40 read with `17` -> 20 (id, repeat) pairs."""
    if len(table) == KEYMAP_SIZE:
        if table[0] != ENTRIES:
            raise ValueError(f"not a macro-key map: starts {table[0]:02x}")
        table = table[1:1 + 2 * ENTRIES]
    elif len(table) != KEYMAP_READ_SIZE:
        raise ValueError(f"key map of {len(table)} bytes")
    return [(table[2 * i], table[2 * i + 1]) for i in range(ENTRIES)]


def encode_iss(to_next, to_after_next):
    """wValue of `1a`: the modifier (HID usage, 0 = none) reaching profile p+1, and p+2."""
    return to_after_next << 8 | to_next


def decode_iss(value):
    return value & 0xFF, value >> 8


def key_event(usage, down):
    return bytes([EV_KEY, usage, 1 if down else 0])


def delay_event(units):
    if not 0 <= units <= 0xFFFF:
        raise ValueError(f"delay of {units} units")
    return bytes([EV_DELAY]) + units.to_bytes(2, "big")


def end_event(count):
    if not 1 <= count <= 0xFF:
        raise ValueError(f"repeat count {count}")
    return bytes([EV_END, 0, count])


def iter_events(data):
    """The 3-byte events of a macro's data, as (code, byte 1, byte 2); a short tail is ignored."""
    for i in range(0, len(data) - len(data) % 3, 3):
        yield data[i], data[i + 1], data[i + 2]


def single_key_data(usage):
    """Data of a single key: the usage, then two bytes (Windows writes leftovers there, we write 00)."""
    return bytes([usage, 0, 0])


def launch_data(entry, slot=None):
    """Data of a launch key: its number byte, then fd. The keyboard sends the number byte back as it is
    (report `fd nn`; any byte, tried 2026-12-06), so the tool puts the slot in it too: slot << 5 | key
    number (from 1), and the report tells the slot of a key pressed during an Instant Shift. Without a
    slot: the key number alone (as the vendor software writes it)."""
    return bytes([(slot << LAUNCH_SLOT_SHIFT if slot else 0) | (entry + 1), LAUNCH_MARK])


def launch_number(byte):
    """(key number, slot or None) of the number byte of a launch report."""
    return byte & LAUNCH_KEY_MASK, (byte >> LAUNCH_SLOT_SHIFT) or None


def data_blocks(data):
    """The `12` writes for the macro data: (offset = wValue, block of at most 4096 bytes)."""
    return [(off, data[off:off + DATA_BLOCK]) for off in range(0, len(data), DATA_BLOCK)]


@dataclass(frozen=True)
class DeviceImage:
    """What one profile slot holds. Written: every field. Read back: keymap only for profile 1,
    data only when it is at most 4096 bytes, iss never (None)."""
    matrix: bytes
    index: bytes
    data: bytes = b""
    keymap: bytes | None = None
    iss: int | None = None

    def __post_init__(self):
        if len(self.matrix) != MATRIX_SIZE:
            raise ValueError(f"matrix of {len(self.matrix)} bytes, need {MATRIX_SIZE}")
        if len(self.index) != INDEX_SIZE:
            raise ValueError(f"index of {len(self.index)} bytes, need {INDEX_SIZE}")
        if self.keymap is not None and len(self.keymap) not in (KEYMAP_SIZE, KEYMAP_READ_SIZE):
            raise ValueError(f"key map of {len(self.keymap)} bytes")

    def as_read(self, profile):
        """What reading this image back from a profile gives: the data only when it is at most 4096
        bytes, the key map only for profile 1 (40 bytes), no Instant Shift."""
        keymap = self.keymap if profile == 1 else None
        if keymap is not None and len(keymap) == KEYMAP_SIZE:
            keymap = keymap[1:1 + KEYMAP_READ_SIZE]
        return DeviceImage(self.matrix, self.index, self.data[:readable_length(self.index)], keymap)
