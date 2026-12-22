"""Radio frames: IEEE 802.15.4 data frames as the module network uses them.

Layout on the air (multi-byte header values little-endian)::

    control(2) seq(1) [dst PAN(2) dst(2|8)] [src PAN(2)] [src(2|8)] [counter(4) key index(1)] body [tag(4)] check(2)

A long destination is not a hardware address here: it carries four 16 bit routing values, see
:class:`Route`.  Protected frames are sealed with CCM; the bytes up to and including the key index are
authenticated, the body is encrypted.  The nonce is the source address, the counter and the key index.
"""
from dataclasses import dataclass
from typing import NamedTuple, Optional

from . import ccm
from .crc import frame_check

TAG_SIZE = 4
SEARCH_PAN = 0x4321            # network id used by modules that do not belong to a network yet

_TYPE_DATA = 1
_BIT_PROTECTED = 0x0008
_BIT_SAME_PAN = 0x0040
_SIZES = {0: 0, 2: 2, 3: 8}


class Malformed(ValueError):
    """The bytes are not a frame this network can have sent."""


class Route(NamedTuple):
    """The four routing values packed into a long destination address."""
    dest: int                  # tree address of the final receiver (or a group address)
    origin: int                # tree address of the sender
    relay: int                 # tree address of the next node on the way, 0 if none
    short_id: int              # permanent short id of the sender

    def pack(self):
        return (self.dest & 0xFFFF) << 48 | (self.origin & 0xFFFF) << 32 | (self.relay & 0xFFFF) << 16 | \
            (self.short_id & 0xFFFF)

    @classmethod
    def unpack(cls, value):
        return cls(value >> 48 & 0xFFFF, value >> 32 & 0xFFFF, value >> 16 & 0xFFFF, value & 0xFFFF)


@dataclass
class Frame:
    control: int
    seq: int
    dst_pan: Optional[int] = None
    dst: Optional[int] = None
    dst_size: int = 0
    src_pan: Optional[int] = None
    src: Optional[int] = None
    src_size: int = 0
    counter: Optional[int] = None
    key_index: int = 0
    body: Optional[bytes] = None      # plain body; None while a protected frame is still sealed
    authentic: Optional[bool] = None  # None: not protected or no key given
    check_ok: Optional[bool] = None

    @property
    def is_data(self):
        return self.control & 7 == _TYPE_DATA

    @property
    def protected(self):
        return bool(self.control & _BIT_PROTECTED)

    @property
    def route(self):
        return Route.unpack(self.dst) if self.dst_size == 8 else None


def _nonce(src, counter, key_index):
    return (src or 0).to_bytes(8, "big") + counter.to_bytes(4, "big") + bytes([key_index])


def parse(raw, key=None, *, with_check=True):
    """Take a received frame apart and, given the key, open it."""
    raw = bytes(raw)
    frame_bytes = raw
    check_ok = None
    if with_check:
        if len(raw) < 5:
            raise Malformed("too short")
        frame_bytes = raw[:-2]
        check_ok = frame_check(frame_bytes) == int.from_bytes(raw[-2:], "little")
    if len(frame_bytes) < 3:
        raise Malformed("too short")
    control = int.from_bytes(frame_bytes[:2], "little")
    dst_mode, src_mode = control >> 10 & 3, control >> 14 & 3
    if dst_mode == 1 or src_mode == 1:
        raise Malformed("reserved address mode")
    frame = Frame(control, frame_bytes[2], check_ok=check_ok, dst_size=_SIZES[dst_mode], src_size=_SIZES[src_mode])
    pos = 3

    def take(size):
        nonlocal pos
        if pos + size > len(frame_bytes):
            raise Malformed("header cut off")
        value = int.from_bytes(frame_bytes[pos:pos + size], "little")
        pos += size
        return value

    if frame.dst_size:
        frame.dst_pan = take(2)
        frame.dst = take(frame.dst_size)
    if frame.src_size:
        frame.src_pan = frame.dst_pan if control & _BIT_SAME_PAN and frame.dst_size else take(2)
        frame.src = take(frame.src_size)
    if not frame.protected:
        frame.body = frame_bytes[pos:]
        return frame
    frame.counter = take(4)
    frame.key_index = take(1)
    if len(frame_bytes) - pos < TAG_SIZE or frame.src is None:
        raise Malformed("protected frame without tag or source")
    if key is not None:
        frame.body = ccm.unseal(key, _nonce(frame.src, frame.counter, frame.key_index), frame_bytes[:pos],
                                frame_bytes[pos:], TAG_SIZE)
        frame.authentic = frame.body is not None
    return frame


def build(body, *, seq, dst_pan, dst, src_pan=None, src=0, dst_size=8, src_size=8, key=None, counter=0):
    """Assemble a data frame without the trailing check (the radio stick appends it).

    ``dst`` may be a :class:`Route`.  Leaving ``src_pan`` out sends one network id for both ends.
    """
    if isinstance(dst, Route):
        dst = dst.pack()
    shared = src_pan is None or src_pan == dst_pan
    modes = {v: k for k, v in _SIZES.items()}
    control = _TYPE_DATA | modes[dst_size] << 10 | modes[src_size] << 14 | (_BIT_SAME_PAN if shared else 0) | \
        (_BIT_PROTECTED if key is not None else 0)
    head = control.to_bytes(2, "little") + bytes([seq & 0xFF])
    if dst_size:
        head += (dst_pan & 0xFFFF).to_bytes(2, "little") + dst.to_bytes(dst_size, "little")
    if src_size:
        if not shared:
            head += (src_pan & 0xFFFF).to_bytes(2, "little")
        head += src.to_bytes(src_size, "little")
    if key is None:
        return head + bytes(body)
    head += (counter & 0xFFFFFFFF).to_bytes(4, "little") + b"\x00"
    return head + ccm.seal(key, _nonce(src, counter & 0xFFFFFFFF, 0), head, body, TAG_SIZE)


def with_check(frame_bytes):
    """Append the frame check (only needed off the stick, e.g. in simulations)."""
    return bytes(frame_bytes) + frame_check(frame_bytes).to_bytes(2, "little")
