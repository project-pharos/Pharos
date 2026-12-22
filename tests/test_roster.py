"""The seats of the coordinator: who is listed in the beacon and when a seat is free again."""
from pharos.air.roster import LISTED_SECONDS, RESERVED_SECONDS, Roster

FANOUT = (12, 2, 2, 1, 0, 0, 0, 0)
SERIAL = "AABBCC40000001%02X"
SECOND = 200
OWN = 0x0001


def full(count, now=0):
    roster = Roster(FANOUT)
    for n in range(count):
        assert roster.take(SERIAL % (n + 0x10), 2 + n, now).index == n
    return roster


def test_a_module_keeps_its_seat_and_a_full_roster_refuses():
    roster = full(12)
    assert roster.take(SERIAL % 0x13, 99, 50).index == 3 and len(roster) == 12
    assert roster.take(SERIAL % 0x40, 77, 50) is None
    assert [seat.address for seat in roster][:3] == [roster.address_of(0), roster.address_of(1), roster.address_of(2)]
    assert roster.seat_of_address(roster.address_of(7)) == 7


def test_few_modules_are_listed_in_order_and_the_rest_is_blank():
    roster = full(3)
    assert roster.tags(OWN) == (0x0110, 0x0111, 0x0112) + (OWN,) * 5
    assert roster.tags(OWN) == (0x0110, 0x0111, 0x0112) + (OWN,) * 5


def test_many_modules_take_turns():
    roster = full(12)
    first, second, third = roster.tags(OWN), roster.tags(OWN), roster.tags(OWN)
    assert first == tuple(0x0110 + n for n in range(8))
    assert second == tuple(0x0110 + n for n in (8, 9, 10, 11, 0, 1, 2, 3))
    assert third == tuple(0x0110 + n for n in range(4, 12))
    for n in range(12):                                             # everyone at least in every second beacon
        assert (0x0110 + n in first) or (0x0110 + n in second)
        assert (0x0110 + n in second) or (0x0110 + n in third)


def test_silence_unlists_then_frees_the_seat():
    roster = full(2)
    quiet = roster.address_of(0)
    roster.note(roster.address_of(1), LISTED_SECONDS * SECOND)
    assert not roster.sweep(LISTED_SECONDS * SECOND)                # exactly at the limit nothing happens
    assert roster.sweep(LISTED_SECONDS * SECOND + 1)
    assert roster.tags(OWN) == (0x0111,) + (OWN,) * 7 and len(roster) == 2
    assert roster.take(SERIAL % 0x40, 9, LISTED_SECONDS * SECOND + 2).index == 2      # the seat is not handed on yet
    roster.note(roster.address_of(1), (LISTED_SECONDS + RESERVED_SECONDS) * SECOND)
    roster.note(roster.address_of(2), (LISTED_SECONDS + RESERVED_SECONDS) * SECOND)
    assert roster.sweep((LISTED_SECONDS + RESERVED_SECONDS) * SECOND + 1) and len(roster) == 2
    assert roster.seat_of_address(quiet) == 0 and roster.find(SERIAL % 0x10) is None
    assert roster.take(SERIAL % 0x41, 10, (LISTED_SECONDS + RESERVED_SECONDS) * SECOND + 2).index == 0


def test_a_module_that_is_heard_again_is_listed_again():
    roster = full(1)
    assert roster.sweep(LISTED_SECONDS * SECOND + 5) and roster.tags(OWN) == (OWN,) * 8
    seat = roster.note(roster.address_of(0), LISTED_SECONDS * SECOND + 9)
    assert seat.listed and roster.tags(OWN)[0] == 0x0110
    assert roster.sweep(LISTED_SECONDS * SECOND + 10) and not roster.sweep(LISTED_SECONDS * SECOND + 11)
    assert roster.note(roster.address_of(5), 1) is None and roster.note(0x3F0, 1) is None


def test_learning_from_another_coordinator_and_resizing():
    roster = Roster(FANOUT)
    assert roster.learn(4, SERIAL % 0x10, 5, 10).address == roster.address_of(4)
    assert roster.learn(2, SERIAL % 0x10, 5, 20).index == 2 and len(roster) == 1     # it moved
    assert roster.learn(12, SERIAL % 0x11, 6, 20) is None
    roster.learn(9, SERIAL % 0x12, 7, 30)
    small = roster.resized((4, 2, 0, 0, 0, 0, 0, 0))
    assert [seat.index for seat in small] == [2] and small.size == 4
    assert small.find(SERIAL % 0x10).address == small.address_of(2)
