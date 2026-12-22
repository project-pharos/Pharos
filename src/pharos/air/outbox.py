"""Frames handed to the stick for a future slot, until the stick reports what became of them."""
import collections

from . import link


class Parcel:
    __slots__ = ("tag", "slot", "kind", "note")

    def __init__(self, tag, slot, kind, note):
        self.tag, self.slot, self.kind, self.note = tag, slot, kind, note


class Outbox:
    def __init__(self, write):
        self._write = write
        self._waiting = {}                     # tag -> Parcel
        self._recalled = set()                 # tags whose outcome is still due after a recall
        self._slots = collections.Counter()
        self._next = 0

    def __len__(self):
        return len(self._waiting)

    def __iter__(self):
        return iter(list(self._waiting.values()))

    def _tag(self):
        for _ in range(256):
            tag, self._next = self._next, (self._next + 1) & 0xFF
            if tag not in self._waiting and tag not in self._recalled:
                return tag
        self._recalled.clear()
        return self._tag()

    def post(self, slot, kind, frame, note, listen_first=False):
        if len(self._waiting) >= link.QUEUE_SIZE - 1:
            return False
        tag = self._tag()
        self._waiting[tag] = Parcel(tag, slot, kind, note)
        self._slots[slot] += 1
        self._write(link.send_at(slot, tag, frame, listen_first))
        return True

    def recall(self):
        """Take everything back.  Returns the parcels, latest slot first."""
        self._write(link.recall())
        parcels = sorted(self._waiting.values(), key=lambda parcel: -parcel.slot)
        self._recalled.update(self._waiting)
        self._waiting.clear()
        self._slots.clear()
        return parcels

    def forget(self):
        """The stick restarted and holds nothing any more."""
        self._waiting.clear()
        self._recalled.clear()
        self._slots.clear()

    def settle(self, tag):
        """The stick reported on ``tag``.  Returns the parcel unless it had been recalled."""
        if tag in self._recalled and tag not in self._waiting:
            self._recalled.discard(tag)
            return None
        parcel = self._waiting.pop(tag, None)
        if parcel is not None:
            self._slots[parcel.slot] -= 1
            if self._slots[parcel.slot] <= 0:
                del self._slots[parcel.slot]
        return parcel

    def taken(self, slot):
        return slot in self._slots

    def any_between(self, first, last):
        return any(first <= parcel.slot <= last for parcel in self._waiting.values())

    def count(self, kinds, first, last):
        return sum(1 for parcel in self._waiting.values() if parcel.kind in kinds and first <= parcel.slot <= last)
