"""A plant that stays on its gateway: fetching what the gateway collected, commands, the power switch."""
import pytest

from pharos.air.coordinator import Listener
from pharos.wired import reader, session
from test_wired import FakeGateway

SERIAL = "AABBCC40000000%02X"


def record(vin, vout, iin, position, duty=200, extra=0x123, status=0x0020, link=0x50, powerline=7):
    """A measurement as a gateway hands it over (15 bytes)."""
    bits = vin << 44 | vout << 32 | duty << 24 | iin << 12 | extra
    minute, slot = divmod(position, 12000)
    return bits.to_bytes(7, "big") + bytes([0]) + status.to_bytes(2, "big") + \
        ((minute & 3) << 14 | slot).to_bytes(2, "big") + bytes([link, minute >> 2, powerline])


class Plant:
    def __init__(self, modules=4, **options):
        self.gateway = FakeGateway(table={2 + i: (SERIAL % (2 + i), True) for i in range(modules)})
        self.samples, self.texts, self.saved = [], [], []
        self.clock = [0.0]
        listener = Listener(samples=lambda *a: self.samples.append(a), text=lambda *a: self.texts.append(a),
                            changed=lambda: self.saved.append(1))
        self.session = session.Session(listener, now=lambda: self.clock[0], wall=lambda: 1000 + self.clock[0],
                                       **options)
        found = reader.read_all(self.gateway, addresses=[0x1201])
        self.session.attach(reader.Conversation(self.gateway, timeout=0.05, attempts=1), found[0])

    def steps(self, count=1):
        return [self.session.step() for _ in range(count)]

    def collected(self, short_id, **values):
        position = values.pop("position", self.gateway.position)
        self.gateway.entries.append(session.Entry(session.KIND_MEASUREMENT, short_id, 11 + short_id, 0,
                                                  record(position=position, **values)))


def test_answer_with_fields_left_out_uses_what_was_remembered():
    inbox = session.Inbox()
    entry = session.Entry(0x31, 5, 16, 9, bytes(15))
    full = session.write_entries(1, 0x0102, 3 * 12000 + 77, [entry], free=6, capacity=0x0304)
    assert session.read_entries(full, inbox) == (3 * 12000 + 77, 0x0102, 6, [entry])
    short = bytearray(full)
    short[1] = 0x1E                                        # free, special, capacity and number high left out
    del short[3:9]
    short[3] = 0x03                                        # low byte of the number moves on
    assert session.read_entries(bytes(short), inbox) == (3 * 12000 + 77, 0x0103, 6, [entry])
    with pytest.raises(session.Malformed):
        session.read_entries(bytes(short), session.Inbox())      # nothing remembered: cannot be read
    with pytest.raises(session.Malformed):
        session.read_entries(full[:-3], inbox)


def test_position_covers_the_whole_cycle_only_with_a_version():
    late = 14 * 12000 + 135
    assert session.read_entries(session.write_entries(1, 0, late, []), session.Inbox())[0] == late
    assert session.read_entries(session.write_entries(0, 0, late, []), session.Inbox())[0] == 2 * 12000 + 135


def test_measurements_reach_the_listener_once_and_place_the_module():
    plant = Plant()
    assert plant.session.active and plant.session.own_serial == "AABBCC300000010E"
    assert sorted(plant.session.modules) == [2, 3, 4, 5] and plant.session.identity.channel == 22
    assert plant.steps(2) == [0, 0]                        # first: where is the gateway, then: nothing new
    plant.collected(3, vin=720, vout=400, iin=256)
    plant.collected(4, vin=700, vout=390, iin=200)
    assert plant.steps(3) == [2, 0, 0]
    assert [short_id for short_id, *_ in plant.samples] == [3, 4]
    short_id, module, samples, heard = plant.samples[0]
    reading = samples[0].reading(0x41)
    assert module.serial == SERIAL % 3 and module.address == 14 and module.heard == 1000.0 and heard.rssi is None
    assert reading["vin"] == pytest.approx(36.0) and reading["vout"] == pytest.approx(40.0)
    assert reading["iin"] == pytest.approx(1.28) and reading["link"] == 0x50 and reading["powerline"] == 7
    assert samples[0].when == plant.gateway.position
    asked = [body for _a, opcode, body in plant.gateway.requests if opcode == session.ASK_ENTRIES]
    assert asked[0][:2] == b"\x00\x00" and asked[0][4] == 0          # nothing remembered, just "where are you"
    assert asked[-1][:2] == b"\x00\x01" and asked[-1][4] == session.BATCH


def test_a_gap_in_the_numbering_is_counted_and_a_restart_is_noticed():
    plant = Plant()
    plant.steps(2)
    plant.collected(2, vin=600, vout=300, iin=100)
    plant.gateway.first += 3                               # three entries were dropped by the gateway
    assert plant.steps(1) == [1] and plant.session.stats["entries_lost"] == 3
    plant.session.set_power(False)
    plant.steps(1)
    assert plant.gateway.power == [0]
    plant.gateway.entries, plant.gateway.first = [], 0x0010            # the gateway restarted and counts anew
    assert plant.steps(1) == [0]
    assert plant.session.stats["gateway_restarts"] == 1 and plant.session.stats["entries_lost"] == 3
    plant.steps(1)
    assert plant.gateway.power == [0, 0]                   # it may have forgotten "off": told again at once
    plant.collected(2, vin=600, vout=300, iin=100)
    assert plant.steps(1) == [1] and len(plant.samples) == 2 and plant.session.stats["numbering_breaks"] == 2
    assert plant.session.stats["starts"] == 1              # no need to ask again where the gateway is


def test_text_commands_wait_for_room_and_their_answers_come_back():
    plant = Plant()
    assert plant.session.ask(9, "Version") is False        # not on the gateway's list
    assert plant.session.ask(3, "Version") is True
    plant.gateway.free = 0
    plant.steps(3)
    assert plant.gateway.commands == []                    # the gateway has no buffer free
    plant.gateway.free = 8
    plant.steps(4)
    assert plant.gateway.commands == [(3, b"^00Version\r")]
    assert plant.texts == [(3, "Module 1.0 (41)")] and plant.session.stats["commands_sent"] == 1


def test_power_is_only_told_when_asked_and_off_is_repeated():
    plant = Plant()
    plant.steps(5)
    assert plant.gateway.power == [] and plant.session.power_confirmed is None  # never switched by itself
    plant.session.set_power(False)
    plant.steps(2)
    assert plant.gateway.power == [0] and plant.session.power_confirmed is False and not plant.session.power_on
    plant.clock[0] += session.REASSERT_SECONDS + 1
    plant.steps(2)
    assert plant.gateway.power == [0, 0]                   # in case the gateway forgot
    plant.session.set_power(True)
    plant.steps(2)
    plant.clock[0] += 2 * session.REASSERT_SECONDS
    plant.steps(2)
    assert plant.gateway.power == [0, 0, 1]                # "on" is told once and never repeated
    assert plant.session.power_confirmed is True

    again = Plant(power_on=False)                          # an "off" from before a restart is told again at once
    again.steps(1)
    assert again.gateway.power == [0]


def switched_off():
    plant = Plant()
    plant.steps(2)
    plant.session.set_power(False)
    plant.steps(1)
    assert plant.gateway.power == [0]
    return plant


def test_off_is_told_again_when_the_gateway_restarts_with_a_high_count():
    plant = switched_off()
    plant.gateway.first = 0x9000                           # far on in the numbering ...
    plant.steps(2)
    assert len(plant.gateway.power) == 2                   # (that jump is a break as well)
    plant.gateway.entries, plant.gateway.first = [], 0x0010            # ... then it restarts near zero:
    plant.steps(1)                                         # from here that looks like entries lost, not a restart
    assert plant.session.stats["gateway_restarts"] == 0
    plant.steps(1)
    assert plant.gateway.power == [0, 0, 0]


def test_off_is_told_again_after_a_new_connection():
    plant = switched_off()
    plant.session.detach()
    found = reader.read_all(plant.gateway, addresses=[0x1201])
    plant.session.attach(reader.Conversation(plant.gateway, timeout=0.05, attempts=1), found[0])
    plant.steps(1)
    assert plant.gateway.power == [0, 0]


def test_off_is_told_again_after_an_unanswered_request():
    plant = switched_off()
    plant.gateway.silent = True
    with pytest.raises(reader.NoAnswer):
        plant.steps(1)
    with pytest.raises(reader.NoAnswer):                   # still down: the attempt to tell it fails as well
        plant.steps(1)
    plant.gateway.silent = False
    plant.steps(1)
    assert plant.gateway.power == [0, 0]
    plant.steps(3)
    assert plant.gateway.power == [0, 0]                   # once is enough


def test_on_is_not_repeated_after_any_of_these():
    plant = Plant()
    plant.steps(2)
    plant.gateway.entries, plant.gateway.first = [], 0x0010
    plant.steps(2)
    plant.gateway.silent = True
    with pytest.raises(reader.NoAnswer):
        plant.steps(1)
    plant.gateway.silent = False
    plant.session.detach()
    found = reader.read_all(plant.gateway, addresses=[0x1201])
    plant.session.attach(reader.Conversation(plant.gateway, timeout=0.05, attempts=1), found[0])
    plant.steps(3)
    assert plant.gateway.power == []


def test_what_only_an_own_network_can_do_is_not_offered():
    plant = Plant()
    assert plant.session.register(SERIAL % 3) == 3 and plant.session.register(SERIAL % 77) is None
    assert plant.session.info()["searching"] is False and plant.session.info()["active"] is True
    plant.gateway.silent = True
    with pytest.raises(reader.NoAnswer):
        plant.steps(1)
