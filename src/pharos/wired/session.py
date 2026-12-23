"""Running a plant through its gateway.

A gateway runs the radio network by itself: it sends the beacons, admits the modules it has on its
list and collects their measurements.  Over the serial line the host fetches what the gateway
collected and hands it commands:

* ``0x148`` asks for collected entries: ``remembered(2) next(2) count(1)``.  ``next`` is the number of
  the first entry wanted, which also releases everything before it.  With ``count`` 0 the gateway just
  tells which number comes next.  The answer ``0x149`` is ::

      version(1) left out(1) [count(1)] [free(1)] [special(2)] [capacity(2)] [number high(1)]
      number low(1) position(2)   then per entry   kind(1) short id(2) address(2) sequence(1) size(1) data

  A bit in ``left out`` says that a field is missing because its value did not change.  The gateway
  only does that after the host said that it remembers the last answer (``remembered`` 1).  The upper
  two bits of ``version`` extend ``position``, the place in the 16 minute cycle.
* ``0xB0F`` passes a command on to a module: ``0(2) opcode(2) sequence(1) short id(2) data``,
  confirmed by ``0xB10``.  Commands are only taken while the gateway reports free buffers.
* ``0xB00`` with one byte, 1 or 0, lets the modules produce or switches them off; ``0xB01`` repeats it.

Entries of kind ``0x31`` are measurements in the single record form of :mod:`pharos.wire.measure`,
kind ``0x07`` is the answer to a text command.
"""
import collections
import struct
import time
import types

from ..air.coordinator import Listener, Module
from ..wire import measure
from ..wire.packets import MINUTES_PER_CYCLE, OP_TEXT, OP_TEXT_REPLY, SLOTS_PER_MINUTE
from . import reader

ASK_ENTRIES, ENTRIES = 0x148, 0x149
SET_POWER, POWER = 0xB00, 0xB01
KIND_MEASUREMENT = 0x31
# Entries asked for at once.  The gateway tried gives as many as asked for, up to 64 in one answer, at about
# 6 ms per entry and 11 ms per exchange.  16 make an answer of a tenth of a second and some 150 entries a
# second; a module produces one every two seconds.
BATCH = 16
REASSERT_SECONDS = 300         # see Session.step
COMMAND_TRIES = 3

_FIELDS = ((0x01, "count", 1), (0x02, "free", 1), (0x04, "special", 2), (0x08, "capacity", 2), (0x10, "high", 1))
_NO_SIGNAL = types.SimpleNamespace(rssi=None)      # a gateway does not tell how strongly it heard a module


class Malformed(ValueError):
    pass


class Inbox:
    """The header fields of the last answer, for answers that leave unchanged fields out."""

    def __init__(self):
        self.forget()

    def forget(self):
        self.known = False
        self.values = {"count": 0, "free": 0, "special": 0, "capacity": 0, "high": 0}


class Entry(collections.namedtuple("Entry", "kind short_id address sequence data")):
    __slots__ = ()


def read_entries(body, inbox):
    """Take an answer to ``0x148`` apart.  Returns ``(position, number, free buffers, entries)``."""
    if len(body) < 2:
        raise Malformed("answer too short")
    version, left_out, at = body[0] & 0x3F, body[1], 2
    if left_out & 0x1F and not inbox.known:
        raise Malformed("fields left out although nothing is remembered")
    fresh = {}
    for bit, name, size in _FIELDS:
        if not left_out & bit:
            fresh[name] = int.from_bytes(body[at:at + size], "big")
            at += size
    if len(body) < at + 3:
        raise Malformed("answer ends in its header")
    inbox.values.update(fresh)
    inbox.known = True
    number = inbox.values["high"] << 8 | body[at]
    raw = int.from_bytes(body[at + 1:at + 3], "big") | ((body[0] >> 6) << 16 if version else 0)
    minutes = MINUTES_PER_CYCLE if version else 4          # gateways without a version count four minutes only
    position = ((raw >> 14) % minutes) * SLOTS_PER_MINUTE + (raw & 0x3FFF) % SLOTS_PER_MINUTE
    at += 3
    entries = []
    for _ in range(inbox.values["count"]):
        if len(body) < at + 7 or len(body) < at + 7 + body[at + 6]:
            raise Malformed("answer ends in an entry")
        size = body[at + 6]
        entries.append(Entry(body[at], int.from_bytes(body[at + 1:at + 3], "big"),
                             int.from_bytes(body[at + 3:at + 5], "big"), body[at + 5], bytes(body[at + 7:at + 7 + size])))
        at += 7 + size
    return position, number, inbox.values["free"], entries


def write_entries(version, number, position, entries, free=8, capacity=512):
    """The gateway's side of :func:`read_entries`, with every field present (for tests and simulation)."""
    raw = (position // SLOTS_PER_MINUTE) << 14 | position % SLOTS_PER_MINUTE
    out = bytearray([version & 0x3F | (raw >> 16 & 3) << 6, 0, len(entries), free, 0, 0])
    out += capacity.to_bytes(2, "big") + bytes([number >> 8 & 0xFF, number & 0xFF]) + (raw & 0xFFFF).to_bytes(2, "big")
    for entry in entries:
        out += bytes([entry.kind]) + entry.short_id.to_bytes(2, "big") + entry.address.to_bytes(2, "big") + \
            bytes([entry.sequence & 0xFF, len(entry.data)]) + entry.data
    return bytes(out)


class Session:
    """What :class:`pharos.air.coordinator.Coordinator` is for a stick, for a plant on its gateway.

    It offers the same seat to the service: ``modules``, ``identity``, ``set_power``, ``ask`` and
    ``info``.  What only a coordinator of our own can do (searching, a new identity) is refused.
    """

    armed = searching = False
    wanted = may_send = True
    epoch = None
    stopped_because = None

    def __init__(self, listener=None, *, modules=None, identity=None, power_on=True, now=time.monotonic,
                 wall=time.time):
        self.listener = listener or Listener()
        self.modules = dict(modules or {})         # short id -> Module
        self.identity = identity
        self.power_on = bool(power_on)
        self.power_confirmed = None                # what the gateway confirmed last: on, off or not known
        self.address, self.own_serial, self.version = None, "", ""
        self.active = False                        # the gateway answers
        self.stats = collections.Counter()
        self._now, self._wall = now, wall
        self._talk = None
        self._inbox, self._next = Inbox(), None
        self._commands = collections.deque(maxlen=64)       # [short id, opcode, data, tries]
        self._sequence = 0
        self._room = False                         # the last answer reported free buffers
        self._power_due = not self.power_on        # an "off" given earlier is told again, "on" never by itself
        self._power_told = None

    # ------------------------------------------------------------------------------- connection
    def attach(self, conversation, gateway):
        """Start working with ``gateway`` (as read by :func:`pharos.wired.reader.read_all`)."""
        known = {module.serial: module for module in self.modules.values()}
        self.modules = {}
        for short_id, serial, joined in gateway.modules:
            module = known.get(serial) or Module(serial)
            module.found = joined
            self.modules[short_id] = module
        self.address, self.own_serial, self.version = gateway.address, gateway.serial, gateway.version
        self.identity = gateway.identity
        self._talk, self._next, self._room = conversation, None, False
        self._inbox.forget()
        self._doubt()                              # a gateway we had to connect to again may have restarted
        self.active = True
        self.listener.changed()

    def detach(self):
        self._talk, self.active = None, False

    def _doubt(self):
        """The gateway may have restarted and may no longer know that the plant is switched off: say it again.

        Called for everything a restart can look like from here: a new connection, an unanswered request, a
        break in the numbering of the entries.  "On" is never repeated.
        """
        if not self.power_on:
            self.power_confirmed, self._power_due = None, True

    @property
    def channel(self):
        return self.identity.channel if self.identity else None

    @property
    def configured(self):
        return bool(self.identity and self.identity.complete)

    # ------------------------------------------------------------------------------- what the service asks for
    def set_power(self, on):
        """Let the modules produce power or switch them off.  Sent with the next exchange."""
        self.power_on, self._power_due = bool(on), True
        self.listener.changed()

    def ask(self, short_id, text):
        """Send a text command to a module.  Returns False if the module is not on the gateway's list."""
        if short_id not in self.modules or not self.active:
            self.stats["unreachable"] += 1
            return False
        self._commands.append([short_id, OP_TEXT, ("^00%s\r" % text).encode("latin-1"), 0])
        return True

    def short_id_of(self, serial):
        return next((short_id for short_id, module in self.modules.items() if module.serial == serial.upper()), None)

    def register(self, serial, short_id=None, found=True):
        """The list is the gateway's; a module that is not on it cannot be added from here."""
        return self.short_id_of(serial)

    def forget(self, serial):
        return None

    def info(self):
        return {"active": self.active, "armed": False, "stopped_because": None, "wanted": True, "may_send": True,
                "configured": self.configured, "key_set": bool(self.identity and self.identity.key),
                "channel": self.channel, "epoch": None, "power_on": self.power_on,
                "power_confirmed": self.power_confirmed, "searching": False, "queued": len(self._commands),
                "seated": [{"index": None, "address": module.address, "short_id": short_id, "serial": module.serial,
                            "listed": True} for short_id, module in sorted(self.modules.items())
                           if module.address is not None],
                "other_coordinator": False, "stats": dict(self.stats), "stick": self.version}

    # ------------------------------------------------------------------------------- one exchange
    def step(self):
        """Do one exchange with the gateway.  Returns how many entries arrived."""
        if self._talk is None:
            return 0
        # Even when nothing points to a restart (see _doubt), "off" is told again every few minutes.  That
        # bounds how long modules could produce against the wish of the user; it costs one short exchange.
        if not self.power_on and self._power_told is not None and \
                self._now() - self._power_told >= REASSERT_SECONDS:
            self._power_due = True
        if self._power_due:
            self._tell_power()
            return 0
        if self._commands and self._room:
            self._send_command()
            return 0
        return self._fetch()

    def _tell_power(self):
        value = 1 if self.power_on else 0
        answer = self._talk.ask(self.address, SET_POWER, bytes([value]), expect=POWER)
        self.stats["power_told"] += 1
        if answer[:1] == bytes([value]):
            self.power_confirmed, self._power_due, self._power_told = bool(value), False, self._now()
            self.listener.changed()

    def _send_command(self):
        command = self._commands[0]
        short_id, opcode, data, _tries = command
        self._sequence = self._sequence % 255 + 1
        self._room = False                         # the next fetch tells whether there is room again
        try:
            answer = self._talk.ask(self.address, reader.RELAY,
                                    struct.pack(">HHBH", 0, opcode, self._sequence, short_id) + data,
                                    expect=reader.RELAYED)
        except reader.NoAnswer:
            self._doubt()
            command[3] += 1
            if command[3] >= COMMAND_TRIES:
                self._commands.popleft()
                self.stats["commands_dropped"] += 1
            raise
        if len(answer) >= 5 and answer[4] == self._sequence:
            self._commands.popleft()
            self.stats["commands_sent"] += 1
        else:
            command[3] += 1
            if command[3] >= COMMAND_TRIES:
                self._commands.popleft()
                self.stats["commands_dropped"] += 1

    def _fetch(self):
        starting = self._next is None
        # The first request asks for no entries, only for where the gateway is; the number in it is ignored
        # then (tried on a gateway with several values), so it is simply 0.
        request = struct.pack(">HHB", int(self._inbox.known), 0 if starting else self._next,
                              0 if starting else BATCH)
        try:
            body = self._talk.ask(self.address, ASK_ENTRIES, request, expect=ENTRIES)
            position, number, free, entries = read_entries(body, self._inbox)
        except (reader.NoAnswer, Malformed) as reason:
            self._inbox.forget()                   # ask for a complete header next time
            self.stats["bad_answers"] += 1
            self._doubt()
            if isinstance(reason, Malformed):
                return 0
            raise
        self._room = free > 0
        if starting:
            self._next = number
            self.stats["starts"] += 1
            return 0
        if number != self._next:
            # Numbers wrap at 16 bits.  A gateway that is ahead by less than half of that range has probably
            # dropped entries nobody fetched in time; otherwise it counts anew after a restart.  The two cannot
            # be told apart for certain (a restart can land ahead as well), so the figures are estimates and
            # every break counts as a possible restart.
            ahead = (number - self._next) & 0xFFFF
            self.stats["numbering_breaks"] += 1
            if ahead < 0x8000:
                self.stats["entries_lost"] += ahead
            else:
                self.stats["gateway_restarts"] += 1
            self._doubt()
        self._next = (number + len(entries)) & 0xFFFF
        for entry in entries:
            self._deliver(entry, position)
        return len(entries)

    def _deliver(self, entry, position):
        self.stats["entries"] += 1
        module = self.modules.get(entry.short_id)
        if module is not None and 0 < entry.address < 0xFFF0:
            module.address, module.heard = entry.address, self._wall()
        if entry.kind == KIND_MEASUREMENT:
            samples = measure.decode(bytes([measure.FORM_RECORD]) + entry.data, position)
            if samples and module is not None:
                self.stats["reports"] += 1
                self.listener.samples(entry.short_id, module, samples, _NO_SIGNAL)
        elif entry.kind == OP_TEXT_REPLY:
            text = entry.data.split(b"\x00")[0].decode("latin-1").rstrip("\r")
            if len(text) >= 2:
                self.stats["texts"] += 1
                self.listener.text(entry.short_id, text)
        else:
            self.stats["other_entries"] += 1
