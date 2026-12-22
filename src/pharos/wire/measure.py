"""Measurement reports of the modules (data opcode 0x14).

A module measures every two seconds and reports about every four seconds.  A report repeats the last
six measurements, so a lost frame costs nothing; the receiver has to drop the repeats.

Report body: ``form(1)`` followed by

* form 5, the usual one::

      flags(1) extra(2) link(1) 6 x entry(10) [powerline(1)]

      entry: second(1) status(2) duty(1) state(1) then 40 bits: vin(12) minute(4) vout(12) iin(12)

  ``second`` is the second of the minute, 0xFF marks an unused entry.  The lower 12 bits of ``extra``
  are the temperature when status bit 5 is set.  Unless the flags say that ``minute`` is complete,
  only its lower two bits count and the receiver completes it from its own clock.

* form 1, a single record of 15 bytes::

      vin(12) vout(12) duty(8) iin(12) extra(12) state(1) status(2) when(2) link(1) minute high(1) powerline(1)
"""
from dataclasses import dataclass
from typing import Optional

from .packets import MINUTES_PER_CYCLE, SLOTS_PER_MINUTE

FORM_RECORD, FORM_SERIES = 1, 5
SLOTS_PER_SECOND = 200
STATUS_HAS_TEMPERATURE = 0x20

VOLT_IN, VOLT_OUT, DEGREE = 0.05, 0.1, 0.1
AMP_FINE, AMP_COARSE = 0.0025, 0.005


@dataclass
class Sample:
    """One measurement as sent, not yet in physical units."""
    when: int                          # slot of the cycle at which the module measured
    vin: int
    vout: int
    iin: int
    duty: int
    state: int
    status: int
    extra: int
    link: Optional[int] = None         # link quality seen by the module, None if not given
    powerline: int = 0

    def reading(self, generation=None):
        """Physical values.  ``generation`` is the number in brackets of the module's version text."""
        step, gain = current_step(generation)
        vin, iin = self.vin * VOLT_IN, (self.iin * gain & 0xFFFF) * step
        temperature = None
        if self.status & STATUS_HAS_TEMPERATURE:
            temperature = (self.extra - 0x1000 if self.extra & 0x800 else self.extra) * DEGREE
        return {"vin": vin, "vout": self.vout * VOLT_OUT, "iin": iin, "pin": vin * iin, "duty": self.duty,
                "temperature": temperature, "status": self.status, "state": self.state, "link": self.link,
                "powerline": self.powerline}


def current_step(generation):
    """Ampere per count and a multiplier, both depending on the module generation."""
    if generation is None or generation <= 0:
        return AMP_COARSE, 1
    return (AMP_FINE if generation < 0x24 else AMP_COARSE), (5 if generation > 0x5F else 1)


def generation_of(version_text):
    """``"... 1.0 (41)"`` -> 0x41: the hex number in brackets; None when the text carries none."""
    start, end = version_text.find("("), version_text.find(")")
    try:
        value = int(version_text[start + 1:end].strip(), 16) if 0 <= start < end else 0
    except ValueError:
        return None
    return value if value > 0 else None


def complete_minute(low_bits, now_minute):
    """Latest minute not after ``now_minute`` whose two lower bits are ``low_bits``."""
    return (now_minute - (now_minute - low_bits) % 4) % MINUTES_PER_CYCLE


def decode(body, now_slot):
    """All measurements of a report body; ``now_slot`` is the receiver's position in the cycle."""
    body = bytes(body)
    if not body:
        return []
    if body[0] == FORM_SERIES:
        return _series(body[1:], now_slot // SLOTS_PER_MINUTE)
    if body[0] == FORM_RECORD:
        record = _record(body[1:])
        return [record] if record else []
    return []


def _series(data, now_minute):
    size = len(data)
    data += bytes(max(0, 65 - size))
    regular = data[0] & 7 == 1 and size in (64, 65)
    whole_minute = regular and bool(data[0] & 8)
    extra = int.from_bytes(data[1:3], "big") & 0xFFF
    link = data[3] or None
    powerline = data[64] if regular and size == 65 else 0
    out = []
    for at in range(4, 64, 10):
        second = data[at]
        if second * SLOTS_PER_SECOND >= SLOTS_PER_MINUTE:
            continue
        bits = int.from_bytes(data[at + 5:at + 10], "big")
        minute = bits >> 24 & 15
        if not whole_minute:
            minute = complete_minute(minute & 3, now_minute)
        out.append(Sample(when=minute * SLOTS_PER_MINUTE + second * SLOTS_PER_SECOND, vin=bits >> 28,
                          vout=bits >> 12 & 0xFFF, iin=bits & 0xFFF, duty=data[at + 3], state=data[at + 4],
                          status=int.from_bytes(data[at + 1:at + 3], "big"), extra=extra, link=link,
                          powerline=powerline))
    return out


def _record(data):
    if len(data) < 12:
        return None
    bits = int.from_bytes(data[:7], "big")
    when = int.from_bytes(data[10:12], "big")
    minute, link, powerline = when >> 14, None, 0
    if len(data) > 12:
        link = data[12] or None
    if len(data) > 13:
        minute |= (data[13] & 3) << 2
    if len(data) > 14:
        powerline = data[14]
    return Sample(when=minute * SLOTS_PER_MINUTE + (when & 0x3FFF), vin=bits >> 44, vout=bits >> 32 & 0xFFF,
                  iin=bits >> 12 & 0xFFF, duty=bits >> 24 & 0xFF, state=data[7],
                  status=int.from_bytes(data[8:10], "big"), extra=bits & 0xFFF, link=link, powerline=powerline)
