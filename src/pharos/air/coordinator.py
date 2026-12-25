"""The coordinator: keeps the network alive, admits modules, relays commands and collects reports.

It is driven by the records of the radio stick (:meth:`Coordinator.feed`) and a regular
:meth:`Coordinator.tick`, and it never blocks.  Every frame it sends is handed to the stick for an
exact slot some time ahead.

Sending is off until :meth:`Coordinator.switch` turns it on, and that needs the permission given at
construction.  Without it the coordinator only listens.
"""
import collections
import time
from dataclasses import dataclass
from typing import Optional

from ..wire import mac, measure, packets, tree
from ..wire.packets import SLOTS_PER_BLOCK
from . import link
from .clock import SlotClock
from .outbox import Outbox
from .roster import Roster

BEACONS_PER_BLOCK = 3
BLOCKS_AHEAD = 2               # beacons are with the stick this many blocks in advance
LEAD_SLOTS = 40                # nothing is planned closer to "now" than this (USB and host latency)
REPLIES_PER_BLOCK = 4
ATTEMPTS = 3
STAR_BLOCK_SLOTS = 52          # length of one star block, see docs/PROTOCOL.md "Search"
SILENT_BLOCKS = 2              # another coordinator counts as gone after this many blocks without a beacon
FOREIGN_SECONDS = 20.0         # so long after its last beacon a gateway of another network counts as running
RESUME_SECONDS = 10.0          # after a start, listen this long before sending again
STAR_CALL = b"^00Dis_FF\rNS12345"   # what a gateway sends at the start of the star blocks during a search
DEFAULT_ADMISSION = (20, 20)   # threshold and floor announced in beacons; the stick is a weak sender
OWN_SERIAL = "504841524F530001"

KIND_BEACON, KIND_CALL, KIND_REPLY, KIND_DOWN = "beacon", "call", "reply", "down"


@dataclass
class Module:
    serial: str
    found: bool = True                         # False: registered, but not yet seen in a search
    address: Optional[int] = None              # where it sits in the tree right now
    heard: Optional[float] = None              # wall clock of the last frame
    rssi: Optional[int] = None


@dataclass
class Search:
    strangers: bool = False                    # also admit modules that are not registered
    only_new: bool = False                     # grant only to modules without a network


@dataclass
class Listener:
    """Callbacks of the coordinator; replace the ones you need."""
    samples: callable = lambda short_id, module, samples, heard: None
    text: callable = lambda short_id, text: None
    stranger: callable = lambda serial, short_id, pan: None
    changed: callable = lambda: None           # something worth saving changed
    heard: callable = lambda record: None      # every record the stick delivers, before any decoding


class Coordinator:
    def __init__(self, write, *, identity=None, modules=None, epoch=0, power_on=True, wanted=False,
                 may_send=False, max_dbm=8, own_serial=OWN_SERIAL, admission=DEFAULT_ADMISSION, always_open=True,
                 listener=None, now=time.monotonic, wall=time.time):
        self._write = write
        self._now, self._wall = now, wall
        self.identity = identity
        self.modules = dict(modules or {})     # short id -> Module
        self.epoch = epoch & 0xFF
        self.power_on = bool(power_on)
        self.wanted = bool(wanted)             # the user switched sending on (survives restarts)
        self.may_send = bool(may_send)
        self.max_dbm = max_dbm
        self.own_serial = own_serial
        self.admission = tuple(admission)
        self.always_open = bool(always_open)
        self.listener = listener or Listener()
        self.search = None
        self.clock = SlotClock(now)
        self.outbox = Outbox(write)
        self.roster = None
        self.active = False
        self.armed = False                     # start as soon as the other coordinator falls silent
        self.stopped_because = None
        self.power_confirmed = None            # power state of the beacon sent last
        self.other = {}                        # another coordinator of this network: slot, epoch, children
        self.networks = {}                     # network id -> where and when a beacon of it was heard
        self.stats = collections.Counter()
        self.stick = None                      # last status record
        self.stick_text = ""
        self.channel = identity.channel if identity else 22
        self._replies = collections.deque()
        self._downs = collections.deque()
        self._frame_seq = 0
        self._data_seq = 0
        self._counter = 0
        self._counter_key = None
        self._beacon_blocks = set()
        self._stale = False                    # queued beacons no longer match the state
        self._block = None
        self._searching_planned = False
        self._recent = collections.defaultdict(lambda: collections.deque(maxlen=40))
        self._resume_at = now() + RESUME_SECONDS if self.wanted and self.may_send else None
        self._resume_on_open = False

    # ------------------------------------------------------------------------------- state queries
    @property
    def configured(self):
        return self.identity is not None

    @property
    def searching(self):
        return self.search is not None

    @property
    def open_to_known(self):
        """Accept unprotected requests of registered modules: during a search, or always."""
        return self.searching or (self.always_open and self.configured)

    def short_id_of(self, serial):
        serial = serial.upper()
        return next((sid for sid, module in self.modules.items() if module.serial == serial), None)

    def other_recent(self):
        slot, now = self.other.get("slot"), self.clock.stick_slot()
        return slot is not None and now is not None and now - slot <= SILENT_BLOCKS * SLOTS_PER_BLOCK + 10

    def foreign_gateways(self):
        """Coordinators of other networks heard on this channel just now, for example the old gateway."""
        own = self.identity.pan if self.identity else None
        return [{"pan": "%04X" % pan, "rssi": seen["rssi"]} for pan, seen in self.networks.items()
                if pan != own and seen["channel"] == self.channel and
                self._wall() - seen.get("coordinator_wall", 0) <= FOREIGN_SECONDS]

    def info(self):
        return {"active": self.active, "armed": self.armed, "stopped_because": self.stopped_because,
                "wanted": self.wanted, "may_send": self.may_send, "configured": self.configured,
                "key_set": bool(self.identity and self.identity.key), "channel": self.channel, "epoch": self.epoch,
                "power_on": self.power_on, "power_confirmed": self.power_confirmed, "searching": self.searching,
                "queued": len(self.outbox), "seated": [
                    {"index": s.index, "address": s.address, "short_id": s.short_id, "serial": s.serial,
                     "listed": s.listed} for s in (self.roster or ())],
                "other_coordinator": self.other_recent(), "foreign_gateways": self.foreign_gateways(), "stats": dict(self.stats), "stick": self.stick_text}

    # ------------------------------------------------------------------------------- configuration
    def set_identity(self, identity):
        """Use another network.  An active coordinator starts over with it."""
        changed = identity != self.identity
        self.identity = identity
        if identity is not None and identity.channel != self.channel:
            self.retune(identity.channel)
        if changed:
            self._counter_key = None
            self._stale = True
            self.listener.changed()

    def retune(self, channel):
        self.channel = channel
        self._write(link.tune(channel))

    def register(self, serial, short_id=None, found=True):
        """Remember a module.  Without ``short_id`` the lowest free one is taken."""
        serial = serial.upper()
        known = self.short_id_of(serial)
        if known is not None:
            return known
        if short_id is None:
            short_id = next((n for n in range(2, 0x400) if n not in self.modules), None)
        if short_id is None or not 2 <= short_id <= 0x3FF or short_id in self.modules:
            return None
        self.modules[short_id] = Module(serial, found)
        self.listener.changed()
        return short_id

    def forget(self, serial):
        short_id = self.short_id_of(serial)
        if short_id is not None:
            del self.modules[short_id]
            self.listener.changed()
        return short_id

    def begin_search(self, strangers=False, only_new=False):
        self.search = Search(strangers, only_new)
        self._plan()

    def end_search(self):
        self.search = None
        self._plan()

    def set_power(self, on):
        """Let the modules produce power or switch them off.  Takes effect with the next beacon."""
        if bool(on) != self.power_on:
            self.power_on = bool(on)
            self.listener.changed()
            self._refresh()

    def ask(self, short_id, text):
        """Send a text command to a module.  Returns the sequence number or None if it cannot be reached."""
        address = (self.modules.get(short_id) or Module("")).address
        if not self.active or address is None or tree.first_hop(self.identity.fanout, address) is None:
            self.stats["unreachable"] += 1
            return None
        self._data_seq = (self._data_seq + 1) & 0xFF
        self._downs.append({"address": address, "opcode": packets.OP_TEXT, "body": packets.text_command(text),
                            "seq": self._data_seq, "tries": 0})
        self._plan()
        return self._data_seq

    # ------------------------------------------------------------------------------- on and off
    def switch(self, on, confirm=False, takeover=False):
        """Switch sending.  Returns ``(done, reason)``."""
        if not on:
            self._stop("manual")
            self.wanted = False
            self.listener.changed()
            return True, "off"
        if not self.may_send:
            return False, "not_permitted"
        if not confirm:
            return False, "needs_confirm"
        if not (self.identity and self.identity.complete):
            return False, "no_network"
        if not self.clock.running or self.channel != self.identity.channel:      # a scan is still on other channels
            return False, "stick_not_ready"
        if takeover:
            if not self.other_recent():
                return False, "no_coordinator_heard"
            self._write(link.set_power(self.max_dbm))
            self.armed = self.wanted = True
            self.listener.changed()
            return True, "armed"
        if self.other_recent():
            return False, "coordinator_present"
        follow = self.other.get("epoch") is not None and self.clock.shift is not None
        self._write(link.set_power(self.max_dbm))
        self._start(self.other["epoch"] if follow else self.epoch + 1)
        self.wanted = True
        self.listener.changed()
        return True, "on"

    def _start(self, epoch):
        if self.clock.shift is None:
            self.clock.start_cycle_now()
        self.epoch = epoch & 0xFF
        self.listener.changed()
        self._seats()
        self._searching_planned = self.searching
        self.active, self.armed, self.stopped_because = True, False, None
        self._write(link.allow_sending(True))
        self._recall()
        self._plan()

    def _stop(self, why):
        was_active = self.active
        self.active = self.armed = False
        self.stopped_because = why
        self._recall(keep=False)
        self._write(link.allow_sending(False))
        if was_active:
            self.stats["stopped_" + why] += 1

    def port_opened(self):
        """The serial port was (re)opened: the stick has forgotten everything."""
        self.outbox.forget()
        self._beacon_blocks.clear()
        self.other = {}                        # noted in slots of a count that has ended: listen again
        if self.armed:
            self.armed, self._resume_on_open = False, True
        self._write(link.HELLO)
        if self.active:
            self._write(link.allow_sending(True))
        if self._resume_on_open:
            self._resume_on_open = False
            self._resume_at = self._now() + RESUME_SECONDS
        self._write(link.tune(self.channel))

    def port_lost(self):
        """The stick is gone.  Sending counts as off at once; it resumes when a stick is back."""
        if self.active or self.armed:
            self._stop("stick_lost")
        if self.wanted and self.may_send:
            self._resume_on_open = True
        self._resume_at = None
        self.clock.reset()

    # ------------------------------------------------------------------------------- stick records
    def feed(self, kind, payload):
        record = link.read(kind, payload) if kind is not None else None
        if isinstance(record, link.Heard):
            self.clock.learn(record.slot, record.micros / 1e6)
            self._heard(record)
        elif isinstance(record, link.Outcome):
            self._outcome(record)
        elif isinstance(record, link.Status):
            self.stick = record
            self.clock.learn(record.slot)
            if self.active and not record.sending_allowed:
                self._write(link.allow_sending(True))
                self.stats["allowed_again"] += 1
            if record.channel and record.channel != self.channel:
                self.stats["retuned"] += 1
                self._write(link.tune(self.channel))
        elif isinstance(record, str):
            if record.startswith("pharos-radio"):
                self.stick_text = record
        self.tick()

    def tick(self):
        if self._resume_at is not None and self._now() >= self._resume_at and self.clock.running:
            self._resume_at = None
            outcome = self.switch(True, confirm=True)[1]
            self.stats["resume_" + outcome] += 1
            if outcome == "coordinator_present":
                self._wait_for_silence()
        self._plan()

    def _wait_for_silence(self):
        """Sending is wanted, but another coordinator runs the network: carry on once it has fallen silent."""
        if self.wanted and self.may_send and self.identity and self.identity.complete:
            self.armed = True
            self.stats["waiting_for_silence"] += 1

    # ------------------------------------------------------------------------------- receiving
    def _heard(self, record):
        self.stats["frames"] += 1
        self.listener.heard(record)
        if not record.intact:
            self.stats["damaged"] += 1
            return
        identity = self.identity
        try:
            frame = mac.parse(record.frame, identity.key if identity else None)
        except mac.Malformed:
            self.stats["unreadable"] += 1
            return
        route = frame.route
        if route is not None and route.dest == packets.BEACON_GROUP and frame.dst_pan is not None:
            # before the key is looked at: the beacons of other networks do not open with ours
            seen = self.networks.setdefault(frame.dst_pan, {"coordinator": False})
            seen.update(channel=record.channel, rssi=record.rssi, wall=self._wall(), protected=frame.protected)
            if route.origin == tree.ROOT:
                seen.update(coordinator=True, coordinator_wall=self._wall())
        if frame.authentic is False:
            self.stats["wrong_key"] += 1
            return
        ours = identity is not None and identity.pan in (frame.dst_pan, frame.src_pan)
        ours = ours or (self.open_to_known and frame.src_pan == mac.SEARCH_PAN)
        if ours and route and route.origin not in (0, tree.ROOT) and self.roster is not None:
            self.roster.note(route.origin, record.slot)
        if frame.body is None or not frame.is_data or route is None:
            return
        kind = packets.kind_of(frame.body)
        to_me = route.dest == tree.ROOT and route.relay == tree.ROOT
        try:
            if route.dest == packets.BEACON_GROUP and packets.is_beacon(frame.body):
                self._beacon_heard(packets.Beacon.unpack(frame.body), frame, record, ours)
            elif kind == packets.JOIN_REQUEST:
                if self.active and to_me and ours:
                    self.stats["join_" + self._join(packets.JoinRequest.unpack(frame.body), frame, record.slot)] += 1
            elif kind == packets.DATA:
                self._data_heard(packets.Data.unpack(frame.body), frame, route, record, ours, to_me)
        except packets.BadPacket:
            self.stats["unreadable"] += 1

    def _beacon_heard(self, beacon, frame, record, ours):
        self.stats["beacons"] += 1
        if not (ours and frame.dst_pan == self.identity.pan):
            return
        if not self.active:
            self.clock.follow(beacon.cycle_slot, record.slot, record.micros)
        if beacon.depth:
            return
        if beacon.slot % SLOTS_PER_BLOCK == 0:
            self.other = {"slot": record.slot, "epoch": beacon.epoch, "children": beacon.children,
                          "wall": self._wall(), "rssi": record.rssi, "power_on": beacon.power_on}
        elif self.other:
            self.other["slot"] = record.slot
        if self.active:
            self.stats["second_coordinator"] += 1
            self._stop("second_coordinator")     # two coordinators on one network confuse the modules
            self._wait_for_silence()

    def _data_heard(self, data, frame, route, record, ours, to_me):
        identity = self.identity
        if not ours:
            return
        if to_me and self.active and self.open_to_known and data.opcode == packets.OP_SEARCH_REQUEST:
            self.stats["search_" + self._search_request(data)] += 1
            return
        if to_me and self.active and self.open_to_known and data.opcode == packets.OP_SEARCH_CONFIRM:
            if len(data.body) >= 12 and int.from_bytes(data.body[10:12], "big") == identity.pan:
                self._found(int.from_bytes(data.body[8:10], "big"))
            return
        short_id = self._sender(route)
        module = self.modules.get(short_id)
        if to_me and 1 < short_id <= 0x3FF and 0 < route.origin <= 0x3FF:
            if module is not None and module.address != route.origin:
                module.address = route.origin
            if self.searching and data.opcode == packets.OP_REPORT:
                self._found(short_id)
            if not self.active and module is not None:
                index = self._seats().seat_of_address(route.origin)
                if index is not None:
                    self.roster.learn(index, module.serial, short_id, record.slot)
        if data.opcode == packets.OP_TEXT_REPLY and route.relay == tree.ROOT:
            text = data.body.split(b"\x00")[0].decode("latin-1")
            if text and short_id and not (self.active and text.startswith("%")):
                self.stats["texts"] += 1
                self.listener.text(short_id, text)
        elif data.opcode == packets.OP_REPORT:
            self._report(data, route, record)

    def _sender(self, route):
        """Short id of the module that sent a frame.

        A module that comes from another network keeps the short id it had there until it got its new
        one.  Here that number may belong to a different module, so the seat decides who it is.
        """
        seat = next((s for s in self.roster or () if s.address == route.origin), None)
        if seat is not None and seat.short_id == route.short_id:
            return self.short_id_of(seat.serial) or route.short_id
        return route.short_id

    def _report(self, data, route, record):
        """Reports arrive directly or are overheard on their way to a relay; each sample counts once."""
        short_id = self._sender(route) or route.origin
        if not route.origin or not short_id:
            return
        if route.relay != tree.ROOT:
            self.stats["overheard"] += 1
        position = self.clock.cycle_slot(record.slot)
        seen = self._recent[short_id]          # by module, not by address: modules move within the tree
        fresh = []
        for sample in measure.decode(data.body, position or 0):
            mark = (sample.when, sample.vin, sample.vout, sample.iin)
            if mark not in seen:
                seen.append(mark)
                fresh.append(sample)
        self.stats["reports"] += 1
        module = self.modules.get(short_id)
        if module is not None:
            module.heard, module.rssi = self._wall(), record.rssi
            if module.address is None:
                module.address = route.origin
        if fresh:
            self.stats["samples"] += len(fresh)
            self.listener.samples(short_id, module, fresh, record)

    def _found(self, short_id):
        module = self.modules.get(short_id & 0x3FF)
        if module is not None and not module.found:
            module.found = True
            self.listener.changed()

    # ------------------------------------------------------------------------------- admitting modules
    def _seats(self):
        fanout = self.identity.fanout
        if self.roster is None:
            self.roster = Roster(fanout)
        elif self.roster.fanout != tuple(fanout):
            self.roster = self.roster.resized(fanout)
        return self.roster

    def _join(self, request, frame, heard_slot):
        """A module asks for a seat.  Returns what was done with the request.

        A module that is not welcome gets no answer at all: a refusal would lock it out for a quarter
        of an hour.
        """
        identity = self.identity
        from_search = frame.src_pan == mac.SEARCH_PAN
        if request.parent != tree.ROOT:
            return "other_parent"
        if frame.dst_pan != identity.pan and not (self.open_to_known and from_search and
                                                  frame.dst_pan == mac.SEARCH_PAN):
            return "other_network"
        if (not frame.protected or from_search) and not self.open_to_known:
            return "unprotected"
        seats = self._seats()
        known = seats.find(request.serial) is not None or self.short_id_of(request.serial) is not None
        if self.open_to_known and not known and not (self.searching and self.search.strangers):
            self.listener.stranger(request.serial, request.short_id, frame.src_pan)
            return "stranger"
        seat = seats.take(request.serial, request.short_id, heard_slot)
        if seat is None:
            return "no_seat"
        module = self.modules.get(self.short_id_of(request.serial))      # not by the number it brings along
        if module is not None:
            module.address = seat.address
        earliest = heard_slot + 2
        first, last = self._window(self.clock.block_start(earliest) - SLOTS_PER_BLOCK)
        if not first <= earliest <= last:
            earliest = self._window(self.clock.block_start(earliest))[0]
        self._replies.append({"earliest": earliest, "serial": request.serial, "index": seat.index,
                              "unassigned": request.short_id == 0, "src_pan": frame.src_pan, "tries": 0})
        self._refresh()
        return "seated"

    def _search_request(self, data):
        """A module without a network asks for one: hand out short id, network id, channel and key."""
        identity = self.identity
        if len(data.body) < 18:
            return "short"
        request = packets.SearchRequest.unpack(data.body)
        short_id = self.short_id_of(request.serial)
        if short_id is None and self.searching and self.search.strangers:
            short_id = self.register(request.serial)
        if short_id is None:
            self.listener.stranger(request.serial, request.short_id, request.pan)
            return "stranger"
        if request.address in tree.GROUPS or tree.first_hop(identity.fanout, request.address) is None:
            return "unroutable"
        self.modules[short_id].address = request.address
        grant = packets.SearchGrant(request.serial, short_id, identity.pan, identity.channel, identity.key,
                                    1 if self.searching and self.search.only_new else 2)
        self._downs.appendleft({"address": request.address, "opcode": packets.OP_SEARCH_GRANT, "body": grant.pack(),
                                "seq": data.seq, "open": True, "tries": 0})
        self._plan()
        return "granted"

    # ------------------------------------------------------------------------------- sending
    def _key(self):
        """Frames are unprotected during a search, so that modules without the key can follow."""
        return None if self.searching else self.identity.key

    def _next_seq(self):
        seq, self._frame_seq = self._frame_seq, (self._frame_seq + 1) & 0xFF
        return seq

    def _next_counter(self, key):
        if key != self._counter_key:
            self._counter_key, self._counter = key, 0
        counter, self._counter = self._counter, (self._counter + 1) & 0xFFFFFFFF
        return counter

    def _window(self, block):
        """First and last slot for replies and commands within the block starting at ``block``."""
        identity = self.identity
        groups = identity.star_blocks if self.searching else 0
        return (block + tree.first_data_slot(identity.fanout),
                block + SLOTS_PER_BLOCK - identity.contention_slots - STAR_BLOCK_SLOTS * groups - 1)

    def _free_slot(self, earliest):
        now = self.clock.stick_slot()
        earliest = max(earliest, now + LEAD_SLOTS)
        block = self.clock.block_start(earliest)
        if block != earliest:
            block -= SLOTS_PER_BLOCK
        for _ in range(4):
            first, last = self._window(block)
            if self.outbox.count((KIND_REPLY, KIND_DOWN), first, last) < REPLIES_PER_BLOCK:
                slot = max(first, earliest)
                while slot <= last and self.outbox.taken(slot):
                    slot += 1
                if slot <= last:
                    return slot
            block += SLOTS_PER_BLOCK
        return None

    def _refresh(self):
        """The beacon content changed: queued beacons have to be replaced."""
        self._stale = True
        if self.active:
            self._plan()

    def _recall(self, keep=True):
        for parcel in self.outbox.recall():
            if keep and parcel.kind == KIND_REPLY:
                self._replies.appendleft(parcel.note)
            elif keep and parcel.kind == KIND_DOWN:
                self._downs.appendleft(parcel.note)
        self._beacon_blocks.clear()

    def _beacon(self, cycle_slot):
        identity, seats = self.identity, self._seats()
        threshold, floor = self.admission
        mode = packets.MODE_MARK | packets.MODE_LISTED | (packets.MODE_POWER if self.power_on else 0) | \
            (packets.MODE_SEARCH if self.searching else 0)
        return packets.Beacon(pan=identity.pan, fanout=tuple(identity.fanout),
                              contention_slots=identity.contention_slots,
                              star_blocks=identity.star_blocks if self.searching else 0,
                              threshold=threshold, floor=min(floor, threshold), epoch=self.epoch, mode=mode,
                              children=len(seats), child_tags=seats.tags(int(self.own_serial[-4:], 16))).at(cycle_slot)

    def _queue_beacons(self, block):
        identity, key = self.identity, self._key()
        if key is None and not self.searching:
            self.stats["no_key"] += 1
            return
        for i in range(BEACONS_PER_BLOCK):
            beacon = self._beacon(self.clock.cycle_slot(block + i))
            if beacon.command or beacon.alert:
                raise AssertionError("maintenance commands are never sent")
            frame = mac.build(beacon.pack(), seq=self._next_seq(), dst_pan=identity.pan,
                              dst=mac.Route(packets.BEACON_GROUP, tree.ROOT, 0, tree.ROOT), key=key,
                              counter=self._next_counter(key) if key else 0)
            self.outbox.post(block + i, KIND_BEACON, frame, {"power_on": beacon.power_on})
        if self.searching and identity.star_blocks:
            # Pharos does not speak the star protocol.  It repeats this frame only because gateways send it
            # in every search; a network with 0 star blocks gets neither the blocks nor the frame.
            call = bytearray(packets.BEACON_SIZE)
            call[4:4 + len(STAR_CALL)] = STAR_CALL
            slot = block + SLOTS_PER_BLOCK - STAR_BLOCK_SLOTS * identity.star_blocks - identity.contention_slots
            self.outbox.post(slot, KIND_CALL, mac.build(bytes(call), seq=self._next_seq(), dst_pan=1,
                                                        dst=mac.Route(0, 1, 0, 1), src=1, src_size=2), {})
        self._beacon_blocks.add(block)

    def _reply_frame(self, note):
        identity = self.identity
        reply = packets.JoinReply(note["serial"], tree.ROOT, note["index"], identity.pan,
                                  packets.key_check(identity.key)).pack()
        to = mac.Route(packets.JOIN_REPLY_GROUP, tree.ROOT, 0, tree.ROOT)
        if note["unassigned"]:
            source = identity.pan if note["src_pan"] is None else note["src_pan"]
            return mac.build(reply, seq=self._next_seq(), dst_pan=mac.SEARCH_PAN, src_pan=source, dst=to)
        key = self._key()
        counter = self._next_counter(key) if key else 0
        return mac.build(reply, seq=self._next_seq(), dst_pan=identity.pan, dst=to, key=key, counter=counter)

    def _down_frame(self, note):
        identity = self.identity
        address = note["address"]
        hop = address if address in tree.GROUPS else tree.first_hop(identity.fanout, address)
        hops = (tree.depth_count(identity.fanout) - 1) & 0x1F
        body = packets.Data(note["opcode"], note["body"], seq=note["seq"]).pack()
        to = mac.Route(address, tree.ROOT, hop, tree.ROOT)
        if note.get("open"):
            return mac.build(body, seq=self._next_seq(), dst_pan=hops, src_pan=mac.SEARCH_PAN, dst=to)
        key = self._key()
        frame_seq = self._next_seq()
        return mac.build(body, seq=frame_seq, dst_pan=hops, src_pan=identity.pan, dst=to, key=key,
                         counter=self._next_counter(key) if key else 0)

    def _plan(self):
        now = self.clock.stick_slot()
        if now is None or self.clock.shift is None or not self.configured:
            return
        seats = self._seats()
        block = self.clock.block_start(now) - SLOTS_PER_BLOCK
        if block != self._block:
            self._block = block
            if seats.sweep(now):
                self._stale = True
        if self.armed and not self.active and self.other.get("slot") is not None and \
                now - self.other["slot"] > SILENT_BLOCKS * SLOTS_PER_BLOCK + 10:
            self.stats["takeover"] += 1
            self._start(self.other.get("epoch", self.epoch + 1))
            return
        if not self.active:
            return
        if self.searching != self._searching_planned:
            self._searching_planned = self.searching
            if not self.searching:
                self._counter_key = None           # the key is loaded again: its counter restarts
            self._stale = True
        if self._stale and not self.outbox.any_between(now, now + LEAD_SLOTS + 3):
            self._stale = False
            self._recall()
        self._beacon_blocks = {b for b in self._beacon_blocks if b + SLOTS_PER_BLOCK > now}
        first = self.clock.block_start(now + LEAD_SLOTS)
        for ahead in range(BLOCKS_AHEAD + 1):
            if first + ahead * SLOTS_PER_BLOCK not in self._beacon_blocks:
                self._queue_beacons(first + ahead * SLOTS_PER_BLOCK)
        self._drain(self._replies, KIND_REPLY, self._reply_frame, lambda note: note["earliest"])
        self._drain(self._downs, KIND_DOWN, self._down_frame, lambda note: now)

    def _drain(self, queue, kind, build, earliest):
        for _ in range(len(queue)):
            note = queue.popleft()
            slot = self._free_slot(earliest(note))
            if slot is None or not self.outbox.post(slot, kind, build(note), note, listen_first=True):
                queue.appendleft(note)
                break

    def _outcome(self, outcome):
        parcel = self.outbox.settle(outcome.tag)
        self.stats["stick_" + link.OUTCOME_NAMES[outcome.result] if outcome.result < 6 else "stick_other"] += 1
        if parcel is None:
            return
        if outcome.result == link.SENT:
            self.stats["sent_" + parcel.kind] += 1
            if parcel.kind == KIND_BEACON:
                self.power_confirmed = parcel.note["power_on"]
            return
        if outcome.result == link.FORBIDDEN and self.active:
            self._write(link.allow_sending(True))
        if parcel.kind in (KIND_BEACON, KIND_CALL):
            self.stats["beacon_missed"] += 1
            return
        if parcel.note["tries"] < ATTEMPTS and outcome.result in (link.LATE, link.BUSY, link.FULL, link.FORBIDDEN):
            parcel.note["tries"] += 1
            (self._replies if parcel.kind == KIND_REPLY else self._downs).append(parcel.note)
