"""Time base of the network.

The stick counts slots.  The network counts the same slots within a cycle of 16 minutes.  The clock
remembers when the host last learned the stick's count and how far the cycle is shifted against it.
"""
import time

from ..wire.packets import SLOTS_PER_BLOCK, SLOTS_PER_CYCLE
from .link import SEND_OFFSET_US, SLOT_SECONDS


class SlotClock:
    def __init__(self, now=time.monotonic):
        self._now = now
        self._anchor = None            # (stick slot, host time)
        self.shift = None              # cycle slot = (stick slot + shift) % cycle

    @property
    def running(self):
        return self._anchor is not None

    def reset(self):
        self._anchor = None
        self.shift = None

    def learn(self, stick_slot, age=0.0):
        """The stick was at ``stick_slot`` ``age`` seconds ago."""
        self._anchor = (stick_slot, self._now() - age)

    def stick_slot(self):
        if self._anchor is None:
            return None
        slot, seen = self._anchor
        return int(slot + (self._now() - seen) / SLOT_SECONDS)

    def cycle_slot(self, stick_slot=None):
        if stick_slot is None:
            stick_slot = self.stick_slot()
        if stick_slot is None or self.shift is None:
            return None
        return (stick_slot + self.shift) % SLOTS_PER_CYCLE

    def start_cycle_now(self):
        """No other coordinator to follow: the cycle begins at the current slot."""
        self.shift = -self.stick_slot() % SLOTS_PER_CYCLE

    def follow(self, cycle_slot, stick_slot, micros):
        """Take the shift from a frame that was sent at ``cycle_slot`` and heard at ``stick_slot``."""
        self.shift = (cycle_slot - round(stick_slot + (micros - SEND_OFFSET_US) / 5000.0)) % SLOTS_PER_CYCLE

    def block_start(self, stick_slot):
        """First stick slot at or after ``stick_slot`` at which a block begins."""
        return stick_slot + -self.cycle_slot(stick_slot) % SLOTS_PER_BLOCK
