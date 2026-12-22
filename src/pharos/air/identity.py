"""What makes a network: channel, network id, key and the shape of its routing tree."""
import secrets
from dataclasses import dataclass, replace
from typing import Optional

from ..wire.mac import SEARCH_PAN

DEFAULT_FANOUT = (12, 2, 2, 1, 0, 0, 0, 0)
_RESERVED_PANS = (0x0000, 0xFFFF, SEARCH_PAN)


@dataclass(frozen=True)
class Identity:
    channel: int                               # 11..26
    pan: int
    key: Optional[bytes] = None                # None: only channel and network id are known
    fanout: tuple = DEFAULT_FANOUT
    contention_slots: int = 28                 # slots at the end of a block in which modules may ask to join
    star_blocks: int = 1                       # see docs/PROTOCOL.md, "Search"; announced only while a search runs

    def __post_init__(self):
        if not 11 <= self.channel <= 26:
            raise ValueError("channel must be 11..26")
        if not 0 <= self.pan <= 0xFFFF or len(self.fanout) != 8:
            raise ValueError("network id or tree shape invalid")
        if self.key is not None and (len(self.key) != 16 or not any(self.key)):
            raise ValueError("key must be 16 bytes and not all zero")

    @property
    def complete(self):
        return self.key is not None and self.pan not in _RESERVED_PANS

    def with_key(self, key):
        return replace(self, key=bytes(key))

    def to_dict(self):
        return {"channel": self.channel, "pan": "%04X" % self.pan, "key": self.key.hex().upper() if self.key else None,
                "fanout": list(self.fanout), "contention_slots": self.contention_slots,
                "star_blocks": self.star_blocks}

    @classmethod
    def from_dict(cls, data):
        key = data.get("key")
        return cls(channel=int(data["channel"]), pan=int(str(data["pan"]), 16), key=bytes.fromhex(key) if key else None,
                   fanout=tuple(data.get("fanout") or DEFAULT_FANOUT),
                   contention_slots=int(data.get("contention_slots", 28)),
                   star_blocks=int(data.get("star_blocks", data.get("contention_groups", 1))))

    @classmethod
    def fresh(cls, channel):
        """A new network with a random id and key."""
        while True:
            pan = secrets.randbelow(0xFFFE - 0x0100) + 0x0100
            if pan not in _RESERVED_PANS:
                return cls(channel=channel, pan=pan, key=secrets.token_bytes(16))
