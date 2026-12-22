"""Messages between host and radio stick (see ``firmware/pharos-radio/PROTOCOL.md``).

Both directions use ``A5 kind length payload`` with little-endian numbers; a few settings are plain
text lines.  The stick counts slots of 5 ms and sends a frame exactly at the slot the host names.
"""
import struct
from typing import NamedTuple

MARK = 0xA5
SLOT_SECONDS = 0.005
SEND_OFFSET_US = 180           # the frame start follows the slot boundary by this much
QUEUE_SIZE = 32                # frames the stick can hold

HEARD, OUTCOME, STATUS, TEXT = 0x5D, 0x5E, 0x5F, 0x5B
SENT, LATE, BUSY, DROPPED, FULL, FORBIDDEN = range(6)
OUTCOME_NAMES = ("sent", "late", "busy", "dropped", "full", "forbidden")

HELLO = b"V\nL2\n"             # ask for the version text and the current record format


def _message(kind, payload=b""):
    if len(payload) > 250:
        raise ValueError("payload too long")
    return bytes([MARK, kind, len(payload)]) + bytes(payload)


def allow_sending(on):
    return _message(0x60, b"PHTX" + bytes([bool(on)]))


def send_at(slot, tag, frame, listen_first=False):
    return _message(0x61, struct.pack("<IBB", slot & 0xFFFFFFFF, tag & 0xFF, 1 if listen_first else 0) + frame)


def recall():
    """Drop every frame the stick still holds."""
    return _message(0x64)


def set_power(dbm):
    return _message(0x63, struct.pack("<b", max(-40, min(20, int(dbm)))))


def tune(channel):
    return b"\nC%d\n" % channel


class Heard(NamedTuple):
    slot: int
    micros: int                # offset of the frame start within the slot
    rssi: int
    intact: bool
    channel: int
    frame: bytes


class Outcome(NamedTuple):
    tag: int
    result: int
    slot: int


class Status(NamedTuple):
    slot: int
    received: int
    damaged: int
    lost: int
    channel: int
    sending_allowed: bool
    queued: int
    dbm: int


def read(kind, payload):
    """Decode one record; None for kinds and sizes this host does not use."""
    if kind == HEARD and len(payload) >= 10:
        slot, micros, rssi, intact, channel = struct.unpack_from("<IHbBB", payload)
        return Heard(slot, micros, rssi, bool(intact), channel, bytes(payload[9:]))
    if kind == OUTCOME and len(payload) >= 6:
        return Outcome(*struct.unpack_from("<BBI", payload))
    if kind == STATUS and len(payload) >= 26:
        _t, slot, ok, bad, lost, channel, allowed, queued, dbm, _offset = struct.unpack_from("<5IBBBbH", payload)
        return Status(slot, ok, bad, lost, channel, bool(allowed), queued, dbm)
    if kind == TEXT:
        return bytes(payload).decode("utf-8", "replace")
    return None


class Splitter:
    """Cut the byte stream of the stick into records."""
    KINDS = frozenset(range(0x5A, 0x60))

    def __init__(self):
        self._pending = bytearray()

    def feed(self, data):
        buf = self._pending
        buf += data
        records = []
        while len(buf) >= 3:
            if buf[0] != MARK or buf[1] not in self.KINDS:
                del buf[0]
                continue
            end = 3 + buf[2]
            if len(buf) < end:
                break
            records.append((buf[1], bytes(buf[3:end])))
            del buf[:end]
        return records
