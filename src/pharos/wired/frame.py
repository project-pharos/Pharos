"""Framing of the serial line.

A message is ``address(2) opcode(2) data check(2)``, address and opcode big-endian, the check
little-endian.  On the line it is wrapped in ``7E 07 ... 7E 08``; seven byte values that must not
appear inside are written as ``7E`` plus an index.  A gateway answers with bit 15 set in the address.
"""
from ..wire.crc import packet_check

FLAG, BEGIN, END = 0x7E, 0x07, 0x08
_STAND_INS = (0x7E, 0x24, 0x23, 0x25, 0xA4, 0xA3, 0xA5)
_INDEX = {value: index for index, value in enumerate(_STAND_INS)}
LEAD_IN = b"\x00\xff\xff"      # sent before every message
REPLY_BIT = 0x8000


def encode(address, opcode, data=b""):
    message = address.to_bytes(2, "big") + opcode.to_bytes(2, "big") + bytes(data)
    message += packet_check(message).to_bytes(2, "little")
    out = bytearray(LEAD_IN + bytes([FLAG, BEGIN]))
    for byte in message:
        if byte in _INDEX:
            out += bytes([FLAG, _INDEX[byte]])
        else:
            out.append(byte)
    return bytes(out + bytes([FLAG, END]))


class Reader:
    """Collects bytes from the line and yields complete, checked messages."""

    def __init__(self):
        self._message = None           # None while between messages
        self._flagged = False

    def feed(self, data):
        """Returns a list of ``(address, opcode, data)``; damaged messages are dropped."""
        found = []
        for byte in data:
            if self._flagged:
                self._flagged = False
                if byte == BEGIN:
                    self._message = bytearray()
                elif byte == END:
                    if self._message is not None:
                        decoded = _checked(bytes(self._message))
                        if decoded:
                            found.append(decoded)
                    self._message = None
                elif byte < len(_STAND_INS) and self._message is not None:
                    self._message.append(_STAND_INS[byte])
                else:
                    self._message = None
            elif byte == FLAG:
                self._flagged = True
            elif self._message is not None:
                self._message.append(byte)
        return found


def _checked(message):
    if len(message) < 6 or packet_check(message[:-2]) != int.from_bytes(message[-2:], "little"):
        return None
    return int.from_bytes(message[:2], "big"), int.from_bytes(message[2:4], "big"), message[4:-2]
