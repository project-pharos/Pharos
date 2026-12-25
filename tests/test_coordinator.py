"""The coordinator on an in-memory stick: what it sends, when, and what it makes of received frames."""
from dataclasses import replace

import pytest

from bench import Bench
from pharos.air.coordinator import Coordinator, Listener, Module
from pharos.air.identity import Identity
from pharos.wire import mac, measure, packets, tree

KEY = bytes(range(16))
PAN = 0x5A5A
IDENTITY = Identity(channel=15, pan=PAN, key=KEY)
SERIAL = "AABBCC4000A1%04X"


class Net:
    def __init__(self, modules=(3, 4), **options):
        self.bench = Bench()
        self.samples, self.texts, self.strangers, self.saves = [], [], [], []
        listener = Listener(samples=lambda sid, module, samples, record: self.samples.append((sid, samples)),
                            text=lambda sid, text: self.texts.append((sid, text)),
                            stranger=lambda serial, sid, pan: self.strangers.append(serial),
                            changed=lambda: self.saves.append(1))
        options.setdefault("may_send", True)
        options.setdefault("identity", IDENTITY)
        self.c = Coordinator(self.bench.write, modules={n: Module(SERIAL % n) for n in modules}, epoch=5,
                             listener=listener, now=self.bench.now, wall=self.bench.now, **options)
        self.bench.host = self.c
        self.c.port_opened()
        self.bench.seconds(2)

    def frames(self, key=KEY, since=0):
        return [(slot, mac.parse(frame, key, with_check=False)) for slot, frame in self.bench.sent if slot >= since]

    def beacons(self, key=KEY, since=0):
        return [(slot, packets.Beacon.unpack(frame.body)) for slot, frame in self.frames(key, since)
                if frame.body and packets.kind_of(frame.body) == packets.BEACON and frame.route.dest == 0xFFF1]

    def join(self, number, short_id=None, pan=PAN, key=KEY, src_pan=None):
        request = packets.JoinRequest(SERIAL % number, tree.ROOT, number if short_id is None else short_id)
        self.bench.hear(mac.build(request.pack(), seq=1, dst_pan=pan, src_pan=src_pan,
                                  dst=mac.Route(tree.ROOT, 0, tree.ROOT, request.short_id), key=key, counter=1))

    def uplink(self, number, address, data, key=KEY, relay=tree.ROOT, counter=2):
        self.bench.hear(mac.build(data.pack(), seq=2, dst_pan=0, src_pan=PAN, key=key, counter=counter,
                                  dst=mac.Route(tree.ROOT, address, relay, number)))


def test_nothing_is_sent_without_permission():
    net = Net(may_send=False)
    assert net.c.switch(True, confirm=True) == (False, "not_permitted")
    net.bench.seconds(10)
    assert not net.bench.sent and not net.bench.allowed and net.bench.channel == 15


def test_switching_on_needs_confirmation_key_and_a_running_stick():
    net = Net()
    assert net.c.switch(True) == (False, "needs_confirm")
    net.c.set_identity(Identity(channel=15, pan=PAN))
    assert net.c.switch(True, confirm=True) == (False, "no_network")
    net.c.set_identity(IDENTITY)
    net.c.port_lost()
    assert net.c.switch(True, confirm=True) == (False, "stick_not_ready")


def test_three_protected_beacons_open_every_block():
    net = Net()
    assert net.c.switch(True, confirm=True) == (True, "on") and net.bench.allowed
    net.bench.seconds(13)
    beacons = net.beacons()
    assert len(beacons) >= 6 and all(frame.protected for _slot, frame in net.frames())
    assert [b.cycle_slot % 800 for _s, b in beacons[:6]] == [0, 1, 2, 0, 1, 2]
    assert all(b.epoch == 6 and b.power_on and not b.searching and b.command == 0 and b.alert == 0 and
               b.pan == PAN and (b.threshold, b.floor) == (20, 20) for _s, b in beacons)
    assert beacons[3][0] - beacons[0][0] == 800
    counters = [frame.counter for _slot, frame in net.frames()]
    assert counters == sorted(counters) and len(set(counters)) == len(counters)
    assert net.c.power_confirmed is True and net.c.wanted and net.saves


def test_known_module_gets_a_seat_and_is_listed():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.join(3)
    asked = net.bench.slot
    net.bench.seconds(9)
    replies = [(slot, packets.JoinReply.unpack(frame.body), frame) for slot, frame in net.frames()
               if packets.kind_of(frame.body) == packets.JOIN_REPLY]
    assert len(replies) == 1
    slot, reply, frame = replies[0]
    assert (reply.serial, reply.parent, reply.index, reply.status, reply.pan) == (SERIAL % 3, 1, 0, 0, PAN)
    assert reply.key_check == packets.key_check(KEY) and frame.protected and frame.route.dest == 0xFFFE
    first, last = net.c._window(net.c.clock.block_start(slot) - 800)
    assert asked < slot <= asked + 1600 and first <= slot <= last
    listed = [b for s, b in net.beacons(since=slot) if b.children == 1 and b.child_tags[0] == 0x0003]
    assert listed and net.c.modules[3].address == 2 and net.c.info()["seated"][0]["serial"] == SERIAL % 3


def test_stranger_gets_no_answer():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.join(9)
    net.bench.seconds(9)
    assert not [f for _s, f in net.frames() if packets.kind_of(f.body) == packets.JOIN_REPLY]
    assert net.strangers == [SERIAL % 9] and net.c.stats["join_stranger"] == 1


def test_seat_is_freed_when_a_module_stays_silent():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.join(3)
    net.bench.seconds(100)
    assert len(net.c.roster) == 1 and list(net.c.roster)[0].listed
    assert net.beacons()[-1][1].child_tags == (0x0003,) + (0x0001,) * 7       # unused places: the own tag
    net.bench.seconds(40)                                           # more than two minutes without a frame
    seated = list(net.c.roster)
    assert seated and not seated[0].listed                          # no longer listed, seat still reserved
    assert net.beacons()[-1][1].children == 1 and 0x0003 not in net.beacons()[-1][1].child_tags
    net.bench.seconds(100)                                          # the reservation has run out as well
    assert len(net.c.roster) == 0 and net.beacons()[-1][1].children == 0


def test_search_opens_the_network_and_hands_out_the_identity():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.c.begin_search(strangers=True)
    net.bench.seconds(9)
    start = net.bench.slot
    net.bench.seconds(5)
    open_beacons = net.beacons(key=None, since=start)
    assert open_beacons and all(b.searching and b.star_blocks == 1 for _s, b in open_beacons)
    assert all(not frame.protected for _s, frame in net.frames(None, since=start))
    assert any(frame.control == 0x8C41 and frame.body[4:13] == b"^00Dis_FF" for _s, frame in net.frames(None, start))
    request = packets.SearchRequest(SERIAL % 9, 2, 1, 0, 0x4D4D)
    net.bench.hear(mac.build(packets.Data(packets.OP_SEARCH_REQUEST, request.pack(), sender=2, seq=7).pack(), seq=3,
                             dst_pan=0, src_pan=mac.SEARCH_PAN, dst=mac.Route(tree.ROOT, 2, tree.ROOT, 0)))
    net.bench.seconds(9)
    grants = [(frame, packets.Data.unpack(frame.body)) for _s, frame in net.frames(None, since=start)
              if packets.kind_of(frame.body) == packets.DATA]
    assert len(grants) == 1
    frame, data = grants[0]
    grant = packets.SearchGrant.unpack(data.body)
    assert (grant.serial, grant.short_id, grant.pan, grant.channel, grant.key, grant.mode) == \
        (SERIAL % 9, 2, PAN, 15, KEY, 2)
    assert (frame.src_pan, frame.dst_pan, data.seq, data.opcode) == (mac.SEARCH_PAN, 4, 7, packets.OP_SEARCH_GRANT)
    assert frame.route == mac.Route(2, 1, 2, 1) and net.c.modules[2].serial == SERIAL % 9
    net.c.end_search()
    net.bench.seconds(13)
    late = net.frames(since=net.bench.slot - 800)
    assert late and all(frame.protected for _s, frame in late) and min(f.counter for _s, f in late) < 20


def test_search_without_star_blocks_sends_no_call_and_keeps_the_slots_for_data():
    net = Net(identity=replace(IDENTITY, star_blocks=0))
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.c.begin_search(strangers=True)
    net.bench.seconds(9)
    start = net.bench.slot
    net.bench.seconds(9)
    open_beacons = net.beacons(key=None, since=start)
    assert len(open_beacons) >= 6 and all(b.searching and b.star_blocks == 0 for _s, b in open_beacons)
    assert not [frame for _s, frame in net.frames(None, since=start) if frame.control == 0x8C41]
    with_star = Net()
    assert net.c._window(0)[1] - with_star.c._window(0)[1] == 0          # nobody searches: same window
    with_star.c.begin_search()
    net_last, star_last = net.c._window(0)[1], with_star.c._window(0)[1]
    assert net_last - star_last == 52 and net_last == 800 - 28 - 1


def test_a_module_from_another_network_is_not_taken_for_the_one_with_its_old_number():
    net = Net()
    net.c.modules[3].address = 13
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.join(4, short_id=3)                                       # module 4 still carries number 3 of its old network
    net.bench.seconds(5)
    seat = net.c.roster.find(SERIAL % 4)
    assert net.c.modules[3].address == 13 and net.c.modules[4].address == seat.address
    net.uplink(3, seat.address, _report(10))
    assert [sid for sid, _samples in net.samples] == [4] and net.c.modules[3].address == 13
    net.uplink(4, seat.address, _report(20), counter=3)           # and with its new number
    assert [sid for sid, _samples in net.samples] == [4, 4]


def test_other_networks_are_noticed_although_our_key_does_not_open_them():
    net = Net()
    beacon = packets.Beacon(pan=0x1234, epoch=1, children=0).at(0)
    net.bench.hear(mac.build(beacon.pack(), seq=1, dst_pan=0x1234, key=bytes(range(1, 17)), counter=1,
                             dst=mac.Route(packets.BEACON_GROUP, tree.ROOT, 0, tree.ROOT)))
    assert net.c.networks[0x1234]["coordinator"] and [g["pan"] for g in net.c.info()["foreign_gateways"]] == ["1234"]
    net.bench.seconds(30)
    assert net.c.info()["foreign_gateways"] == [] and not net.c.info()["other_coordinator"]


def test_without_search_a_stranger_is_never_granted():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    request = packets.SearchRequest(SERIAL % 9, 2, 1, 0, 0x4D4D)
    net.bench.hear(mac.build(packets.Data(packets.OP_SEARCH_REQUEST, request.pack(), sender=2).pack(), seq=3,
                             dst_pan=0, src_pan=mac.SEARCH_PAN, dst=mac.Route(tree.ROOT, 2, tree.ROOT, 0)))
    net.bench.seconds(9)
    assert net.strangers == [SERIAL % 9] and 2 not in net.c.modules
    assert not [f for _s, f in net.frames(None) if f.body and packets.kind_of(f.body) == packets.DATA]


def _report(when_second, minute=0, vin=0x2D0):
    entry = bytes([when_second]) + (0x20).to_bytes(2, "big") + bytes([255, 0]) + \
        (vin << 28 | minute << 24 | 0x190 << 12 | 0x100).to_bytes(5, "big")
    body = bytes([measure.FORM_SERIES, 0x09, 0x01, 0x23, 0x40]) + entry + bytes([0xFF] + [0] * 9) * 5 + b"\x00"
    return packets.Data(packets.OP_REPORT, body, sender=2)


def test_reports_are_delivered_once_and_texts_reach_the_listener():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    net.uplink(3, 2, _report(10))
    net.uplink(3, 2, _report(10), counter=3)                       # the module repeats its last measurements
    net.uplink(3, 2, _report(10), relay=13, counter=4)             # the same frame overheard on its way to a relay
    net.uplink(3, 2, _report(12), counter=5)
    assert [(sid, [s.when for s in samples]) for sid, samples in net.samples] == [(3, [2000]), (3, [2400])]
    assert net.samples[0][1][0].reading(0x41)["vin"] == pytest.approx(36.0)
    assert net.c.modules[3].address == 2 and net.c.modules[3].rssi == -60
    net.uplink(3, 2, packets.Data(packets.OP_TEXT_REPLY, b"Module 1.0 (41)\r\x00", sender=2), counter=6)
    assert net.texts == [(3, "Module 1.0 (41)\r")]
    net.uplink(3, 2, _report(14), key=bytes(16), counter=7)        # wrong key: ignored
    assert len(net.samples) == 2 and net.c.stats["wrong_key"] == 1


def test_text_command_is_routed_through_the_tree():
    net = Net(modules=(3, 5))
    net.c.switch(True, confirm=True)
    net.bench.seconds(5)
    assert net.c.ask(5, "Version") is None                         # address not known yet
    net.uplink(5, 14, _report(10))                                 # module 5 sits below the seat with address 13
    seq = net.c.ask(5, "Version")
    net.bench.seconds(9)
    commands = [(f, packets.Data.unpack(f.body)) for _s, f in net.frames() if packets.kind_of(f.body) == packets.DATA]
    assert len(commands) == 1
    frame, data = commands[0]
    assert frame.route == mac.Route(14, 1, 13, 1) and (frame.dst_pan, frame.src_pan) == (4, PAN) and frame.protected
    assert (data.opcode, data.seq, data.body) == (packets.OP_TEXT, seq, b"^00Version\r\x00")


def test_power_off_is_confirmed_only_when_a_beacon_went_out():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(9)
    net.c.set_power(False)
    assert net.c.power_confirmed is True
    net.bench.seconds(9)
    assert net.c.power_confirmed is False and not net.beacons()[-1][1].power_on
    assert all(frame.protected for _s, frame in net.frames())
    net.c.set_power(True)
    net.bench.seconds(9)
    assert net.c.power_confirmed is True and net.beacons()[-1][1].power_on


def _foreign_beacon(net, cycle_slot, epoch=40):
    beacon = packets.Beacon(pan=PAN, epoch=epoch, children=1).at(cycle_slot)
    net.bench.hear(mac.build(beacon.pack(), seq=0, dst_pan=PAN, dst=mac.Route(0xFFF1, 1, 0, 1), key=KEY, counter=9))


def test_second_coordinator_on_the_same_network_stops_sending():
    net = Net()
    net.c.switch(True, confirm=True)
    net.bench.seconds(9)
    _foreign_beacon(net, 800)
    assert not net.c.active and net.c.stopped_because == "second_coordinator" and not net.bench.allowed
    sent = len(net.bench.sent)
    for position in (1600, 2400):                                  # as long as the other one sends: silence
        net.bench.run(800)
        _foreign_beacon(net, position)
    assert len(net.bench.sent) == sent and net.c.armed
    net.bench.seconds(10)                                          # the other one is gone: carry on, same epoch
    assert net.c.active and net.c.epoch == 40
    net.bench.seconds(8)
    assert len(net.bench.sent) > sent


def test_a_start_next_to_a_running_gateway_waits_and_then_continues():
    net = Net(wanted=True)
    position = 4000
    for _ in range(5):                                             # the gateway is there when the service starts
        _foreign_beacon(net, position)
        net.bench.run(800)
        position += 800
    assert not net.c.active and net.c.armed and not net.bench.sent
    assert net.c.stats["resume_coordinator_present"] == 1
    net.bench.seconds(10)
    assert net.c.active and net.c.epoch == 40
    waiting = Net()                                                # never asked to send: stays out of it
    _foreign_beacon(waiting, 4000)
    waiting.bench.seconds(12)
    assert not waiting.c.active and not waiting.c.armed


def test_takeover_continues_cycle_and_epoch_of_the_previous_coordinator():
    net = Net()
    position = 4000
    for _ in range(3):                                             # the previous coordinator is still sending
        _foreign_beacon(net, position)
        net.bench.run(800)
        position += 800
    _foreign_beacon(net, position)
    assert net.c.switch(True, confirm=True) == (False, "coordinator_present")
    assert net.c.switch(True, confirm=True, takeover=True) == (True, "armed")
    net.bench.seconds(6)
    assert not net.c.active and not net.bench.sent
    net.bench.seconds(8)                                           # two blocks of silence: take over
    assert net.c.active and net.c.epoch == 40
    slot, beacon = net.beacons()[0]
    assert beacon.epoch == 40 and beacon.cycle_slot % 800 == 0
    assert (beacon.cycle_slot - position) % 800 == 0 and (slot - 1400) % 800 == 0     # same grid as before


def test_sending_resumes_after_restart_and_after_the_stick_returns():
    net = Net(wanted=True)
    assert not net.c.active
    net.bench.seconds(11)
    assert net.c.active and net.c.epoch == 6
    net.c.port_lost()
    assert not net.c.active and net.c.stopped_because == "stick_lost" and net.c.wanted
    net.c.port_opened()
    net.bench.seconds(11)
    assert net.c.active and net.c.epoch == 7
    assert Net(wanted=True, may_send=False).c._resume_at is None


def _waiting_next_to_a_gateway():
    net = Net(wanted=True)
    for position in range(4000, 8000, 800):
        _foreign_beacon(net, position)
        net.bench.run(800)
    assert net.c.armed and not net.c.active and not net.bench.sent
    return net


def _replug(net, noticed):
    if noticed:                                                    # unplugged; otherwise the port was given away
        net.c.port_lost()
        assert not net.c.armed
    net.bench.replug()
    net.c.port_opened()


@pytest.mark.parametrize("noticed", [True, False])
def test_a_replugged_stick_does_not_take_a_silent_gateway_for_a_running_one(noticed):
    net = _waiting_next_to_a_gateway()
    _replug(net, noticed)                                          # the gateway was switched off meanwhile
    net.bench.seconds(9)
    assert not net.c.active and not net.bench.sent                 # listens first
    net.bench.seconds(3)
    assert net.c.active and net.bench.allowed
    net.bench.seconds(8)
    assert net.beacons()


@pytest.mark.parametrize("noticed", [True, False])
def test_a_replugged_stick_still_waits_for_a_running_gateway(noticed):
    net = _waiting_next_to_a_gateway()
    _replug(net, noticed)
    for position in range(8000, 12000, 800):
        _foreign_beacon(net, position)
        net.bench.run(800)
    assert net.c.armed and not net.c.active and not net.bench.sent
    net.bench.seconds(10)                                          # now it falls silent: same epoch, same network
    assert net.c.active and net.c.epoch == 40


def test_the_beacons_of_an_older_gateway_count_as_a_coordinator():
    """Gateway G8.59 marks its beacons with kind 2, which elsewhere means a join reply."""
    net = Net()

    def old_beacon(cycle_slot):
        body = bytearray(packets.Beacon(pan=PAN, epoch=66, children=1).at(cycle_slot).pack())
        body[1] = packets.OLD_BEACON
        body[64:66] = packets.packet_check(bytes(body[:64])).to_bytes(2, "big")
        net.bench.hear(mac.build(bytes(body), seq=1, dst_pan=PAN, src_pan=PAN, key=KEY, counter=9,
                                 dst=mac.Route(packets.BEACON_GROUP, tree.ROOT, packets.BEACON_GROUP, 0)))

    old_beacon(1600)
    assert net.c.other["epoch"] == 66 and net.c.other_recent()
    assert net.c.switch(True, confirm=True) == (False, "coordinator_present")
    net.bench.seconds(13)
    assert net.c.switch(True, confirm=True) == (True, "on") and net.c.epoch == 66
    old_beacon(2400)
    assert not net.c.active and net.c.stopped_because == "second_coordinator"
