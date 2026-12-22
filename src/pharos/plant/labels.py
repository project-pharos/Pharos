"""Serial numbers of modules and the short codes printed on their stickers.

A serial number is 16 hex digits.  The first six are the same for all modules of a plant (the
"prefix").  The sticker leaves the prefix out, replaces the first run of zeros after the leading digit
by a dash and ends with a check letter::

    AABBCC4000000123  ->  4-123K

The check letter is a 4 bit CRC (x^4 + x + 1) over the eight bytes of the serial number.
"""
import re

LETTERS = "GHJKLMNPRSTVWXYZ"
_SERIAL = re.compile(r"[0-9A-F]{16}")
_CODE = re.compile(r"[0-9A-F]{1,10}(-[0-9A-F]{0,9})?[%s]" % LETTERS)


class NotAModule(ValueError):
    pass


def clean_serial(text):
    """16 hex digits from the usual spellings (colons, dashes, blanks), or None."""
    digits = re.sub(r"[\s:.-]", "", str(text or "")).upper()
    return digits if _SERIAL.fullmatch(digits) else None


def check_letter(serial):
    register = 0xF
    bits = [0] * 4 + [byte >> shift & 1 for byte in bytes.fromhex(serial) for shift in range(7, -1, -1)]
    for bit in bits:
        carry = register >> 3 ^ bit
        register = register << 1 & 0xF
        if carry:
            register ^= 0x3
    return LETTERS[register]


def code_of(serial):
    """Sticker code of a serial number."""
    tail = serial[6:]
    start = next((i for i in range(1, 8) if tail[i] == "0"), None)
    if start is None:
        return tail + check_letter(serial)
    end = start
    while end < 9 and tail[end] == "0":
        end += 1
    return tail[:start] + "-" + tail[end:] + check_letter(serial)


def serial_of(code, prefix):
    """Serial number for a sticker code; needs the prefix of the plant."""
    code = re.sub(r"\s", "", str(code or "")).upper()
    if not _CODE.fullmatch(code):
        raise NotAModule("not a sticker code")
    body, letter = code[:-1], code[-1]
    if "-" in body:
        head, rest = body.split("-")
        body = head + "0" * (10 - len(head) - len(rest)) + rest
    serial = prefix.upper() + body
    if not _SERIAL.fullmatch(serial):
        raise NotAModule("sticker code has the wrong length")
    if check_letter(serial) != letter:
        raise NotAModule("check letter does not match")
    return serial


def identify(text, prefix=None):
    """What the user typed -> ``(serial, code)``.  Accepts a serial number or a sticker code."""
    serial = clean_serial(text)
    if serial is not None:
        if prefix and not serial.startswith(prefix.upper()):
            raise NotAModule("serial number does not start with %s like the other modules" % prefix.upper())
        return serial, code_of(serial)
    if not prefix:
        raise NotAModule("enter one complete serial number first: a sticker code leaves out the first six digits")
    serial = serial_of(text, prefix)
    return serial, code_of(serial)
