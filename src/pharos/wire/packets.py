"""Packets carried in the body of a radio frame.  Values are big-endian.

The first two bytes of every body name the kind of packet.
"""
from dataclasses import dataclass, field

from .crc import packet_check

JOIN_REQUEST, JOIN_REPLY, BEACON, LEAVE, SHORT, DATA = 1, 2, 3, 5, 6, 7

# opcodes of data packets
OP_TEXT = 0x06                 # text command to a module
OP_TEXT_REPLY = 0x07
OP_SEARCH_REQUEST = 0x0F       # module asks for a network during a search
OP_SEARCH_GRANT = 0x10         # coordinator hands out short id, network id, channel and key
OP_REPORT = 0x14               # measurements
OP_SEARCH_CONFIRM = 0x15

SLOTS_PER_MINUTE = 12000       # one slot is 5 ms
SLOTS_PER_BLOCK = 800
MINUTES_PER_CYCLE = 16
SLOTS_PER_CYCLE = SLOTS_PER_MINUTE * MINUTES_PER_CYCLE

BEACON_GROUP = 0xFFF1          # destination of beacons
JOIN_REPLY_GROUP = 0xFFFE      # destination of join replies


class BadPacket(ValueError):
    pass


def kind_of(body):
    return int.from_bytes(body[:2], "big") if len(body) >= 2 else None


def is_beacon(body):
    """A beacon of the usual kind or of an older gateway; the size tells the latter from a join reply."""
    return len(body) == BEACON_SIZE and kind_of(body) in (BEACON, OLD_BEACON)


def _serial(text):
    raw = bytes.fromhex(text)
    if len(raw) != 8:
        raise ValueError("serial number must be 8 bytes")
    return raw


# ------------------------------------------------------------------------------------------- beacon
BEACON_SIZE = 68
OLD_BEACON = 2                 # kind in the beacons of older gateways, otherwise the same; shared with JOIN_REPLY
_BEACON_BASE = bytes([0, 3, 0x5D]) + bytes(BEACON_SIZE - 3)

MODE_MARK = 0x80               # always set by a coordinator
MODE_SEARCH = 0x40             # network is open for new modules, frames are sent unprotected
MODE_POWER = 0x10              # modules may produce power; cleared = switch off at once
MODE_LISTED = 0x08             # children must find themselves in the child tags
SERVICE_REPORTS = 0x20         # modules may send reports
SERVICE_DEDUPE = 0x10

_WORD_MINUTE, _WORD_STAR, _WORD_RATE, _WORD_THRESHOLD = 27, 18, 14, 6
_WORD_FIELDS = 3 << _WORD_MINUTE | 15 << _WORD_STAR | 15 << _WORD_RATE | 255 << _WORD_THRESHOLD


@dataclass
class Beacon:
    """Timing and state of the network as announced by every node that can have children."""
    minute: int = 0                    # minute of the cycle, 0..15
    slot: int = 0                      # slot within the minute in which this beacon is sent
    depth: int = 0
    long_cycle: bool = True
    path_quality: int = 255            # weakest link between sender and coordinator
    children: int = 0
    address: int = 1
    report_rate: int = 2               # code for the measuring interval
    threshold: int = 90                # link quality a module needs to pick this sender as parent
    floor: int = 60
    star_blocks: int = 0
    pan: int = 0
    epoch: int = 0                     # changes when the coordinator restarts
    mode: int = MODE_MARK | MODE_POWER | MODE_LISTED
    service: int = SERVICE_REPORTS | SERVICE_DEDUPE
    command: int = 0                   # maintenance commands; this software never sends one
    alert: int = 0                     # includes "reset every node"; this software never sends it
    child_tags: tuple = (0,) * 8       # last 16 bits of the serial numbers of up to 8 children
    fanout: tuple = (12, 2, 2, 1, 0, 0, 0, 0)
    contention_slots: int = 28
    base: bytes = field(default=_BEACON_BASE, repr=False, compare=False)   # bytes of unknown meaning

    @property
    def power_on(self):
        return bool(self.mode & MODE_POWER)

    @property
    def searching(self):
        return bool(self.mode & MODE_SEARCH)

    @property
    def cycle_slot(self):
        return self.minute * SLOTS_PER_MINUTE + self.slot

    def at(self, cycle_slot):
        """The same beacon for another position in the cycle."""
        cycle_slot %= SLOTS_PER_CYCLE
        return _replace(self, minute=cycle_slot // SLOTS_PER_MINUTE, slot=cycle_slot % SLOTS_PER_MINUTE)

    def pack(self):
        if not (0 <= self.minute < MINUTES_PER_CYCLE and 0 <= self.slot < SLOTS_PER_MINUTE):
            raise ValueError("position outside the cycle")
        if len(self.child_tags) != 8 or len(self.fanout) != 8 or len(self.base) != BEACON_SIZE:
            raise ValueError("child tags, fanout and base have fixed sizes")
        out = bytearray(self.base)
        out[0:2] = BEACON.to_bytes(2, "big")
        out[3] = (self.depth & 31) << 3 | (self.minute >> 2) << 1 | bool(self.long_cycle)
        out[5] = self.path_quality
        out[6:8] = self.children.to_bytes(2, "big")
        out[8:10] = self.address.to_bytes(2, "big")
        out[10:12] = self.slot.to_bytes(2, "big")
        word = int.from_bytes(self.base[12:16], "big") & ~_WORD_FIELDS
        word |= (self.minute & 3) << _WORD_MINUTE | (self.star_blocks & 15) << _WORD_STAR
        word |= (self.report_rate & 15) << _WORD_RATE | (self.threshold & 255) << _WORD_THRESHOLD
        out[12:16] = word.to_bytes(4, "big")
        out[16:18] = self.pan.to_bytes(2, "big")
        out[18], out[19], out[20], out[25] = self.epoch, self.floor, self.mode, self.service
        out[28:32] = self.command.to_bytes(4, "big")
        out[32] = self.alert
        for i, tag in enumerate(self.child_tags):
            out[36 + 2 * i:38 + 2 * i] = (tag & 0xFFFF).to_bytes(2, "big")
        out[52:60] = bytes(self.fanout)
        out[63] = self.contention_slots
        out[64:66] = packet_check(out[:64]).to_bytes(2, "big")
        return bytes(out)

    @classmethod
    def unpack(cls, body):
        body = bytes(body)
        if not is_beacon(body):
            raise BadPacket("not a beacon")
        word = int.from_bytes(body[12:16], "big")
        return cls(minute=(body[3] >> 1 & 3) << 2 | word >> _WORD_MINUTE & 3,
                   slot=int.from_bytes(body[10:12], "big"), depth=body[3] >> 3, long_cycle=bool(body[3] & 1),
                   path_quality=body[5], children=int.from_bytes(body[6:8], "big"),
                   address=int.from_bytes(body[8:10], "big"), report_rate=word >> _WORD_RATE & 15,
                   threshold=word >> _WORD_THRESHOLD & 255, floor=body[19],
                   star_blocks=word >> _WORD_STAR & 15, pan=int.from_bytes(body[16:18], "big"),
                   epoch=body[18], mode=body[20], service=body[25], command=int.from_bytes(body[28:32], "big"),
                   alert=body[32],
                   child_tags=tuple(int.from_bytes(body[36 + 2 * i:38 + 2 * i], "big") for i in range(8)),
                   fanout=tuple(body[52:60]), contention_slots=body[63], base=body)

    @staticmethod
    def check_ok(body):
        return len(body) >= 66 and packet_check(body[:64]) == int.from_bytes(body[64:66], "big")


def _replace(obj, **changes):
    from dataclasses import replace
    return replace(obj, **changes)


# --------------------------------------------------------------------------------------------- join
@dataclass
class JoinRequest:
    serial: str                        # 16 hex digits
    parent: int                        # tree address of the wanted parent
    short_id: int                      # 0 when the module has none yet
    spare: int = 0

    def pack(self):
        return JOIN_REQUEST.to_bytes(2, "big") + self.spare.to_bytes(2, "big") + _serial(self.serial) + \
            self.parent.to_bytes(2, "big") + self.short_id.to_bytes(2, "big")

    @classmethod
    def unpack(cls, body):
        body = bytes(body)
        if len(body) < 16 or kind_of(body) != JOIN_REQUEST:
            raise BadPacket("not a join request")
        return cls(body[4:12].hex().upper(), int.from_bytes(body[12:14], "big"),
                   int.from_bytes(body[14:16], "big"), int.from_bytes(body[2:4], "big"))


@dataclass
class JoinReply:
    serial: str
    parent: int
    index: int                         # position among the children of the parent
    pan: int
    key_check: int                     # packet check over the network key
    position: int = 0
    status: int = 0                    # 0 accepts; this software never sends a refusal
    unused: int = 0                    # modules do not look at this byte; other senders leave anything in it
    spare: int = 0

    def pack(self):
        if self.status:
            raise ValueError("a refusal locks the module out and is never sent")
        return JOIN_REPLY.to_bytes(2, "big") + self.spare.to_bytes(2, "big") + _serial(self.serial) + b"".join(
            v.to_bytes(2, "big") for v in (self.parent, self.index, self.position)) + \
            bytes([self.status, self.unused]) + self.pan.to_bytes(2, "big") + self.key_check.to_bytes(2, "big")

    @classmethod
    def unpack(cls, body):
        body = bytes(body)
        if len(body) < 24 or kind_of(body) != JOIN_REPLY:
            raise BadPacket("not a join reply")
        word = lambda at: int.from_bytes(body[at:at + 2], "big")
        return cls(body[4:12].hex().upper(), word(12), word(14), word(20), word(22), word(16), body[18], body[19],
                   word(2))


def key_check(key):
    return packet_check(bytes(key) if key else bytes(16))


# --------------------------------------------------------------------------------------------- data
DATA_HEADER = 12


@dataclass
class Data:
    opcode: int
    body: bytes = b""
    sender: int = 1                    # tree address of the sender
    seq: int = 0
    quality: int = 0
    spare: int = 0
    tail: int = 0

    def pack(self):
        size = DATA_HEADER + len(self.body) - 4
        if size > 255:
            raise ValueError("data too long")
        return DATA.to_bytes(2, "big") + self.spare.to_bytes(2, "big") + self.sender.to_bytes(2, "big") + \
            self.opcode.to_bytes(2, "big") + bytes([size, self.seq & 255, self.quality & 255, self.tail]) + \
            bytes(self.body)

    @classmethod
    def unpack(cls, body):
        body = bytes(body)
        if len(body) < DATA_HEADER or kind_of(body) != DATA:
            raise BadPacket("not a data packet")
        end = 4 + body[8]
        if body[8] < 8 or end > len(body):
            end = len(body)
        return cls(int.from_bytes(body[6:8], "big"), body[DATA_HEADER:end], int.from_bytes(body[4:6], "big"),
                   body[9], body[10], int.from_bytes(body[2:4], "big"), body[11])


def text_command(text, target="00"):
    """Body of a text command, e.g. ``text_command("Version")``."""
    return ("^%s%s\r" % (target, text)).encode("latin-1") + b"\x00"


@dataclass
class SearchRequest:
    serial: str
    address: int                       # tree address the module holds right now; the grant goes there
    parent: int
    short_id: int                      # stored values of the module, 0 if none
    pan: int
    quality: int = 0

    @classmethod
    def unpack(cls, data):
        data = bytes(data)
        if len(data) < 18:
            raise BadPacket("search request too short")
        word = lambda at: int.from_bytes(data[at:at + 2], "big")
        return cls(data[:8].hex().upper(), word(8), word(10), word(12), word(14), data[17])

    def pack(self):
        return _serial(self.serial) + b"".join(v.to_bytes(2, "big") for v in (
            self.address, self.parent, self.short_id, self.pan)) + bytes([0, self.quality & 255])


@dataclass
class SearchGrant:
    serial: str
    short_id: int
    pan: int
    channel: int
    key: bytes
    mode: int = 2

    def pack(self):
        if not 2 <= self.short_id <= 0x3FF:
            raise ValueError("short id out of range")
        if not 11 <= self.channel <= 26 or self.pan in (0, 0xFFFF, 0x4321) or len(self.key) != 16 or \
                self.mode not in (1, 2):
            raise ValueError("network identity not usable")
        return _serial(self.serial) + self.short_id.to_bytes(2, "big") + self.pan.to_bytes(2, "big") + \
            bytes([self.channel, self.mode]) + bytes(self.key) + b"\x00\x00"

    @classmethod
    def unpack(cls, data):
        data = bytes(data)
        if len(data) < 30:
            raise BadPacket("search grant too short")
        return cls(data[:8].hex().upper(), int.from_bytes(data[8:10], "big"), int.from_bytes(data[10:12], "big"),
                   data[12], data[14:30], data[13])
