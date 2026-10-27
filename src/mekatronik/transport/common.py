"""What the direct transport and the client of the service share: the result of a slot read and the
comparisons that verify a write."""
from dataclasses import dataclass

from mekatronik.protocol import requests as rq
from mekatronik.protocol import tables as tb


@dataclass(frozen=True)
class SlotRead:
    """What was read from a slot. image is None when the index is erased (never written) or not a
    valid index: then nothing else was read."""
    slot: int
    index: bytes
    image: tb.DeviceImage | None

    @property
    def erased(self):
        return tb.is_erased(self.index)


def compare_slot(read, image):
    """A slot read back after writing image -> the tables that differ ([] when all match). What cannot
    be read back (Instant Shift, data above 4096 bytes, key map of profiles 2-3) is not compared."""
    if read.image is None:
        return ["index"]
    want = image.as_read(read.slot)
    return [t for t in ("index", "matrix", "keymap", "data") if getattr(read.image, t) != getattr(want, t)]


def differing_lights(status, zones):
    """`04` read after sending the lights -> the names of zones 0-2 whose level differs ([] when all
    match). The logo, and off from level 0, cannot be read back."""
    return [rq.LIGHT_ZONES[z] for z, level in enumerate(rq.status_levels(zones)) if status.zones[z] != level]
