"""A radio stick that exists only in memory: speaks the stick protocol and counts slots."""
import struct

from pharos.air import link
from pharos.wire import mac


class Bench:
    def __init__(self, slot=1000):
        self.slot = slot
        self.time = 0.0
        self.allowed = False
        self.channel = None
        self.queue = {}                # tag -> (slot, listen_first, frame)
        self.sent = []                 # (slot, frame)
        self.host = None
        self._pending = bytearray()
        self._records = []

    def now(self):
        return self.time

    # host -> stick
    def write(self, data):
        buf = self._pending
        buf += data
        while buf:
            if buf[0] == link.MARK:
                if len(buf) < 3 or len(buf) < 3 + buf[2]:
                    return
                self._command(buf[1], bytes(buf[3:3 + buf[2]]))
                del buf[:3 + buf[2]]
            else:
                end = buf.find(b"\n")
                if end < 0:
                    return
                line = bytes(buf[:end]).decode().strip()
                del buf[:end + 1]
                if line.startswith("C") and line[1:].isdigit():
                    self.channel = int(line[1:])
                elif line == "V":
                    self._records.append((link.TEXT, b"pharos-radio test"))

    def _command(self, kind, payload):
        if kind == 0x60:
            self.allowed = bool(payload[4])
            if not self.allowed:
                self._drop()
        elif kind == 0x61:
            slot, tag, flags = struct.unpack_from("<IBB", payload)
            if not self.allowed:
                self._outcome(tag, link.FORBIDDEN, slot)
            elif slot <= self.slot:
                self._outcome(tag, link.LATE, slot)
            else:
                self.queue[tag] = (slot, flags, payload[6:])
        elif kind == 0x64:
            self._drop()

    def _drop(self):
        for tag, (slot, _flags, _frame) in list(self.queue.items()):
            self._outcome(tag, link.DROPPED, slot)
        self.queue.clear()

    def _outcome(self, tag, result, slot):
        self._records.append((link.OUTCOME, struct.pack("<BBI", tag, result, slot)))

    # air -> stick
    def hear(self, frame, rssi=-60):
        """A frame arrives now (given without its check)."""
        self._records.append((link.HEARD, struct.pack("<IHbBB", self.slot, link.SEND_OFFSET_US + 2, rssi, 1,
                                                      self.channel or 0) + mac.with_check(frame)))
        self._deliver()

    def _deliver(self):
        records, self._records = self._records, []
        for kind, payload in records:
            self.host.feed(kind, payload)

    def run(self, slots):
        for _ in range(slots):
            for tag, (slot, _flags, frame) in list(self.queue.items()):
                if slot == self.slot:
                    del self.queue[tag]
                    self.sent.append((slot, bytes(frame)))
                    self._outcome(tag, link.SENT, slot)
            if self.slot % 200 == 0:
                self._records.append((link.STATUS, struct.pack("<5IBBBbH", self.slot * 5000, self.slot, 0, 0, 0,
                                                               self.channel or 0, self.allowed, len(self.queue), 0,
                                                               link.SEND_OFFSET_US)))
            self._deliver()
            if self.slot % 10 == 0:
                self.host.tick()
            self.slot += 1
            self.time += link.SLOT_SECONDS

    def replug(self):
        """The stick starts anew: it counts from the beginning and has forgotten what it was told."""
        self.slot, self.allowed, self.channel = 100, False, None
        self.queue.clear()
        self._pending.clear()
        self._records.clear()

    def seconds(self, amount):
        self.run(int(round(amount / link.SLOT_SECONDS)))
