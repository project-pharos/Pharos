"""Reading an existing gateway: framing and the read-only conversation."""
import pytest

from pharos.wire.crc import packet_check
from pharos.wired import frame, reader, session

KEY = bytes(range(0x30, 0x40))
CONFIG = bytes([0, 22]) + (0x4D4D).to_bytes(2, "big") + bytes([12, 2, 2, 1, 0, 0xD7, 0xC1, 0x76]) + \
    bytes([28, 1, 90]) + KEY + (0x200).to_bytes(4, "big") + bytes([60])


class FakeGateway:
    """Answers like a gateway and records every request."""

    def __init__(self, address=0x1201, serial="AABBCC300000010E", table=None, config=CONFIG, stored=CONFIG):
        self.address, self.serial, self.table = address, serial, dict(table or {})
        self.config, self.stored = config, stored
        self.requests = []
        self._reader, self._out = frame.Reader(), bytearray()
        # in operation: what it collected from the modules, numbered from ``first``
        self.entries, self.first, self.position, self.free, self.silent = [], 0x12F0, 30000, 8, False
        self.power, self.commands, self._last_header = [], [], None
        self.word = 22                                           # channel, plus 0x8000 while it only listens
        self.kept, self.knows_keep = 22, True                    # the word it starts with after a power cut

    def write(self, data):
        for address, opcode, body in self._reader.feed(data):
            self.requests.append((address, opcode, body))
            if address == self.address:
                answer = self._answer(opcode, body)
                if answer:
                    self._out += b"\xff" + frame.encode(address | frame.REPLY_BIT, *answer)[3:] + b"\xff"

    def read(self, timeout):
        data, self._out = bytes(self._out), bytearray()
        return data

    def _answer(self, opcode, body):
        if self.silent:
            return None
        if opcode == session.ASK_ENTRIES:
            remembered, wanted, count = int.from_bytes(body[0:2], "big"), int.from_bytes(body[2:4], "big"), body[4]
            at = (wanted - self.first) & 0xFFFF
            if at > 0x7FFF:                                  # older than anything still kept: start at the oldest
                at = 0
            if not count or at > len(self.entries):
                at = len(self.entries)
            chunk = self.entries[at:at + count]
            answer = bytearray(session.write_entries(1, self.first + at, self.position, chunk, free=self.free))
            header = bytes(answer[3:9])                      # free, special, capacity, number high
            if remembered and header == self._last_header:   # unchanged fields are left out
                answer[1] = 0x1E
                del answer[3:9]
            self._last_header = header
            return session.ENTRIES, bytes(answer)
        if opcode == reader.ASK_CHANNEL:
            return reader.CHANNEL, self.word.to_bytes(2, "big")
        if opcode == reader.SET_CHANNEL:
            self.word = int.from_bytes(body[:2], "big")
            return reader.CHANNEL_SET, b""
        if opcode == reader.KEEP:
            if not self.knows_keep or body[:4] != reader.KEEP_WORD:
                return reader.REFUSED, b""
            self.kept = self.word
            return reader.KEPT, b""
        if opcode == session.SET_POWER:
            self.power.append(body[0])
            return session.POWER, body[:1]
        if opcode == reader.RELAY and body[3] == 0x06:       # a text command for a module
            sequence, short_id, text = body[4], int.from_bytes(body[5:7], "big"), body[7:]
            self.commands.append((short_id, text))
            if text == b"^00Version\r":
                self.entries.append(session.Entry(0x07, short_id, 2 + short_id, sequence, b"Module 1.0 (41)\r"))
            return reader.RELAYED, b"\x00\x08" + bytes([0, 0x06, sequence])
        if opcode == reader.ASK_SERIAL:
            return reader.SERIAL, bytes.fromhex(self.serial) + self.address.to_bytes(2, "big")
        if opcode == reader.ASK_VERSION:
            return reader.VERSION, b"Gateway 1.0\rbuild\r\x00"
        if opcode == reader.RELAY:
            command, tag, data = body[3], body[4], body[5:]
            head = b"\x00\x08"
            if command == reader.ASK_CONFIG:
                block = self.stored if data[1] else self.config
                return reader.RELAYED, head + bytes([0, reader.CONFIG, tag]) + block + b"\x00"
            if command == reader.ASK_TABLE:
                start = int.from_bytes(data[:2], "big")
                rows = [(sid, entry) for sid, entry in sorted(self.table.items()) if sid >= start][:12]
                return reader.RELAYED, head + bytes([0, reader.TABLE, tag]) + start.to_bytes(2, "big") + \
                    len(rows).to_bytes(2, "big") + b"".join(
                        bytes.fromhex(serial) + (sid | (0 if joined else 0x8000)).to_bytes(2, "big")
                        for sid, (serial, joined) in rows)
            return reader.REFUSED, b"\x00\x03"
        return None


def test_framing_escapes_and_checks():
    wire = frame.encode(0x1201, 0x3A, bytes([0x7E, 0x24, 0xA5, 0x01]))
    assert wire.startswith(b"\x00\xff\xff\x7e\x07") and wire.endswith(b"\x7e\x08")
    assert wire[5:15] == bytes([0x12, 0x01, 0x00, 0x3A, 0x7E, 0x00, 0x7E, 0x01, 0x7E, 0x06])
    read = frame.Reader()
    assert read.feed(wire[:7]) == [] and read.feed(wire[7:]) == [(0x1201, 0x3A, bytes([0x7E, 0x24, 0xA5, 0x01]))]
    broken = bytearray(wire)
    broken[6] ^= 1
    assert read.feed(bytes(broken)) == []
    message = bytes([0x12, 0x01, 0x00, 0x3A])
    assert frame.encode(0x1201, 0x3A)[5:-2] == message + packet_check(message).to_bytes(2, "little")


def test_reads_identity_and_modules_without_changing_anything():
    table = {2 + i: ("AABBCC40%08X" % (0x00B00000 + i), i % 7 != 0) for i in range(30)}
    gateway = FakeGateway(table=table)
    found = reader.read_all(gateway, addresses=range(0x1201, 0x1204))
    assert len(found) == 1
    result = found[0]
    assert (result.address, result.serial, result.version) == (0x1201, "AABBCC300000010E", "Gateway 1.0 build")
    identity = result.identity
    assert (identity.channel, identity.pan, identity.key) == (22, 0x4D4D, KEY) and identity.complete
    assert identity.fanout == (12, 2, 2, 1, 0, 0, 0, 0)            # the filler behind the end of the tree is dropped
    assert (identity.contention_slots, identity.star_blocks) == (28, 1)
    assert result.modules == [(sid, serial, joined) for sid, (serial, joined) in sorted(table.items())]
    asked = {(opcode, body[3] if opcode == reader.RELAY else None) for _a, opcode, body in gateway.requests}
    assert asked == {(reader.ASK_SERIAL, None), (reader.ASK_VERSION, None), (reader.RELAY, reader.ASK_CONFIG),
                     (reader.RELAY, reader.ASK_TABLE)}
    assert all(body[5] == 0 for _a, opcode, body in gateway.requests
               if opcode == reader.RELAY and body[3] == reader.ASK_CONFIG)          # always "read", never "set"


def test_stored_settings_are_used_when_no_key_is_active():
    blank = CONFIG[:15] + bytes(16) + CONFIG[31:]
    gateway = FakeGateway(config=blank)
    assert reader.read_identity(reader.Conversation(gateway), 0x1201).key == KEY
    with pytest.raises(reader.NoAnswer):
        reader.read_identity(reader.Conversation(FakeGateway(config=blank, stored=blank)), 0x1201)


def test_gateway_can_be_told_to_stop_and_to_run_its_network_again():
    gateway = FakeGateway()
    talk = reader.Conversation(gateway)
    assert reader.read_passive(talk, 0x1201) == (22, False)
    assert reader.set_passive(talk, 0x1201, True) == (22, True) and gateway.word == 0x8016
    assert reader.set_passive(talk, 0x1201, False) == (22, False) and gateway.word == 0x0016


def test_a_silenced_gateway_can_keep_its_silence_over_a_power_cut():
    gateway = FakeGateway()
    talk = reader.Conversation(gateway, timeout=0.05)
    reader.set_passive(talk, 0x1201, True)
    assert gateway.kept == 22                                    # not stored yet: a power cut undoes it
    assert reader.keep_settings(talk, 0x1201) and gateway.kept == 0x8016
    gateway.word = gateway.kept                                  # power cut
    assert reader.read_passive(talk, 0x1201) == (22, True)
    old = FakeGateway()
    old.knows_keep = False
    assert reader.keep_settings(reader.Conversation(old, timeout=0.05), 0x1201) is False


def test_silent_line():
    conversation = reader.Conversation(FakeGateway(address=0x1300), timeout=0.02)
    assert reader.find(conversation, range(0x1201, 0x1203)) == []
    with pytest.raises(reader.NoAnswer):
        conversation.ask(0x1201, reader.ASK_VERSION, expect=reader.VERSION, attempts=1)


def test_a_network_adapter_may_lose_the_first_message():
    gateway = FakeGateway()
    write, lost = gateway.write, []
    gateway.write = lambda data: write(data) if lost else lost.append(data)
    assert [g.address for g in reader.find(reader.Conversation(gateway), range(0x1201, 0x1203))] == [0x1201]
    assert len(lost) == 1
