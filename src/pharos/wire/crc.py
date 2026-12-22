"""The 16-bit check used on the air and inside packets.

Both checks use the reflected CCITT polynomial and differ only in the start value: the radio frame
check starts at zero, the check inside beacons and join replies starts at 0x8408.
"""

_POLY = 0x8408


def _make_table():
    table = []
    for value in range(256):
        for _ in range(8):
            value = (value >> 1) ^ _POLY if value & 1 else value >> 1
        table.append(value)
    return tuple(table)


_TABLE = _make_table()


def crc16(data, start=0):
    crc = start
    for byte in bytes(data):
        crc = (crc >> 8) ^ _TABLE[(crc ^ byte) & 0xFF]
    return crc


def frame_check(data):
    """Check sequence at the end of a radio frame."""
    return crc16(data, 0)


def packet_check(data):
    """Check value carried inside beacons and join replies."""
    return crc16(data, _POLY)
