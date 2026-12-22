"""The modules that are attached directly to the coordinator.

A module that joins gets a seat; the number of the seat fixes its address in the tree.  Beacons carry
the tags of the seated modules, and a module that does not find its own tag there for about a minute
asks for a seat again.  From that follow the two rules Pharos applies:

* a module is listed while the coordinator has heard it within ``LISTED_SECONDS``.  Modules report
  every few seconds, so two minutes of silence mean that the link is gone;
* a seat whose module is no longer listed stays reserved for ``RESERVED_SECONDS``, which is longer
  than the module needs to notice.  Only then may another module get that address.

A module that is heard again while its seat is reserved is simply listed again.
"""
from dataclasses import dataclass

from ..wire import tree

LISTED_SECONDS = 120
RESERVED_SECONDS = 90
TAGS = 8                       # tag places in one beacon


@dataclass
class Seat:
    index: int
    serial: str
    short_id: int
    address: int
    heard: int                 # stick slot of the last frame
    listed: bool = True

    @property
    def tag(self):
        return int(self.serial[-4:], 16)


class Roster:
    def __init__(self, fanout, slots_per_second=200):
        self.fanout = tuple(fanout)
        self.size = self.fanout[0]
        self._listed_for = LISTED_SECONDS * slots_per_second
        self._reserved_for = RESERVED_SECONDS * slots_per_second
        self._per_second = slots_per_second
        self._seats = {}
        self._shown = -1               # seat index of the last tag in the previous beacon
        self._relisted = False         # a reserved seat was heard again since the last sweep

    def __len__(self):
        """Seats that are taken, listed or reserved."""
        return len(self._seats)

    def __iter__(self):
        return iter(sorted(self._seats.values(), key=lambda seat: seat.index))

    def address_of(self, index):
        return tree.child_address(self.fanout, tree.ROOT, 0, index)

    def seat_of_address(self, address):
        return tree.child_index(self.fanout, tree.ROOT, 0, address)

    def find(self, serial):
        serial = serial.upper()
        return next((seat for seat in self._seats.values() if seat.serial == serial), None)

    def _put(self, index, serial, short_id, now):
        seat = self._seats[index] = Seat(index, serial, short_id, self.address_of(index), now)
        return seat

    def take(self, serial, short_id, now):
        """A module asks for a seat.  It keeps the one it has; None when all seats are taken."""
        serial = serial.upper()
        seat = self.find(serial)
        if seat is None:
            free = [index for index in range(self.size) if index not in self._seats]
            if not free:
                return None
            seat = self._put(free[0], serial, short_id, now)
        seat.heard, seat.listed = now, True
        return seat

    def learn(self, index, serial, short_id, now):
        """Another coordinator has seated this module (seen while listening to its network)."""
        if not 0 <= index < self.size:
            return None
        serial = serial.upper()
        elsewhere = self.find(serial)
        if elsewhere is not None and elsewhere.index != index:
            del self._seats[elsewhere.index]
        seat = self._seats.get(index)
        if seat is None or seat.serial != serial:
            seat = self._put(index, serial, short_id, now)
        seat.short_id, seat.heard, seat.listed = short_id, now, True
        return seat

    def note(self, address, now):
        """A frame from ``address`` arrived."""
        index = self.seat_of_address(address)
        seat = self._seats.get(index) if index is not None else None
        if seat is not None:
            self._relisted = self._relisted or not seat.listed
            seat.heard, seat.listed = now, True
        return seat

    def sweep(self, now):
        """Apply the two rules.  Returns True when the next beacon has to say something else."""
        changed, self._relisted = self._relisted, False
        for seat in list(self):
            quiet = now - seat.heard
            if quiet > self._listed_for + self._reserved_for:
                del self._seats[seat.index]
                changed = True
            elif seat.listed and quiet > self._listed_for:
                seat.listed = False
                changed = True
        return changed

    def resized(self, fanout):
        """The same modules for another tree shape; seats beyond the new size are dropped."""
        fresh = Roster(fanout, self._per_second)
        for seat in self:
            if seat.index < fresh.size:
                fresh._put(seat.index, seat.serial, seat.short_id, seat.heard).listed = seat.listed
        return fresh

    def clear(self):
        self._seats.clear()
        self._shown = -1

    def tags(self, blank):
        """The tag places of the next beacon.

        With more listed modules than places, each beacon continues where the one before stopped, so
        every module finds itself in at least every second beacon.  Places that are not needed carry
        ``blank``; the coordinator passes its own tag, which no module mistakes for its own.
        """
        listed = [seat for seat in self if seat.listed]
        if len(listed) > TAGS:
            first = next((at for at, seat in enumerate(listed) if seat.index > self._shown), 0)
            listed = (listed[first:] + listed[:first])[:TAGS]
            self._shown = listed[-1].index
        else:
            self._shown = -1
        shown = [seat.tag for seat in listed]
        return tuple(shown + [blank & 0xFFFF] * (TAGS - len(shown)))
