"""Ask a gateway for its network identity and its module list."""
import socket
import time
from dataclasses import dataclass, field

from ..air.identity import Identity
from . import frame

FIRST_ADDRESS = 0x1201         # bus addresses are handed out upwards from here
ADDRESSES = range(FIRST_ADDRESS, FIRST_ADDRESS + 16)

ASK_VERSION, VERSION = 0x0A, 0x0B
ASK_SERIAL, SERIAL = 0x3A, 0x3B
RELAY, RELAYED, REFUSED = 0xB0F, 0xB10, 0x146      # commands for the radio side travel inside these
ASK_CONFIG, CONFIG = 0x0D, 0x0E
ASK_CHANNEL, CHANNEL = 0x0E, 0x0F                  # answers a word: the channel, and PASSIVE when it only listens
SET_CHANNEL, CHANNEL_SET = 0x0C, 0x0D
KEEP, KEPT = 0x12, 0x13                            # store the settings, the channel word included
KEEP_WORD = (0x37249266).to_bytes(4, "big")        # the gateway takes the request only with this word
PASSIVE = 0x8000
ASK_TABLE, TABLE = 0x26, 0x27

SCAN_TIMEOUT = 0.4             # per address when looking for gateways; a gateway answers much sooner
CONFIG_SIZE = 36
RECORD_SIZE = 10               # serial(8) + word(2); the lower ten bits of the word are the short id
LISTED_ONLY = 0x8000           # the module is registered but has not joined yet


class NoAnswer(Exception):
    pass


@dataclass
class Gateway:
    address: int
    serial: str
    version: str = ""
    identity: Identity = None
    modules: list = field(default_factory=list)       # (short id, serial, joined)


class SerialLine:
    def __init__(self, device, baud=38400):
        import serial                                  # pyserial, only needed for a real line
        self._port = serial.Serial(device, baud, bytesize=8, parity="N", stopbits=1, timeout=0)

    def write(self, data):
        self._port.write(data)

    def read(self, timeout):
        """Whatever has arrived; waits at most ``timeout`` for the first byte."""
        self._port.timeout = timeout
        first = self._port.read(1)
        return first + self._port.read(self._port.in_waiting) if first else b""

    def close(self):
        self._port.close()


class TcpLine:
    def __init__(self, host, port):
        self._sock = socket.create_connection((host, port), timeout=5)

    def write(self, data):
        self._sock.sendall(data)

    def read(self, timeout):
        self._sock.settimeout(timeout)
        try:
            return self._sock.recv(256)
        except socket.timeout:
            return b""

    def close(self):
        self._sock.close()


class Conversation:
    """Request and answer on one line."""

    def __init__(self, line, timeout=1.0, attempts=3):
        self.line, self.timeout, self.attempts = line, timeout, attempts
        self._reader = frame.Reader()
        self._tag = 0

    def ask(self, address, opcode, data=b"", *, expect, attempts=None, timeout=None):
        for _ in range(attempts or self.attempts):
            self.line.write(frame.encode(address, opcode, data))
            deadline = time.monotonic() + (timeout or self.timeout)
            while time.monotonic() < deadline:
                chunk = self.line.read(max(0.01, deadline - time.monotonic()))
                for sender, kind, body in self._reader.feed(chunk):
                    if sender == address | frame.REPLY_BIT and kind in (expect, REFUSED):
                        if kind == REFUSED:
                            raise NoAnswer("gateway refused opcode %04X" % opcode)
                        return body
        raise NoAnswer("no answer from %04X to opcode %04X" % (address, opcode))

    def relay(self, address, command, data, *, expect):
        """A command for the radio side of the gateway; the answer comes back in the same exchange."""
        self._tag = self._tag % 255 + 1
        body = self.ask(address, RELAY, bytes([0, 0, 0, command, self._tag]) + bytes(data), expect=RELAYED)
        if len(body) < 5 or int.from_bytes(body[2:4], "big") != expect or body[4] != self._tag:
            raise NoAnswer("unexpected answer to command %02X" % command)
        return body[5:]


def find(conversation, addresses=ADDRESSES):
    """Gateways that answer on the line.  Changes nothing.

    Each address is asked once, and once more if nobody answered at all: a network adapter may lose
    the first message after connecting, and that is the one to the usual address.
    """
    found = []
    for _ in range(2):
        for address in addresses:
            try:
                body = conversation.ask(address, ASK_SERIAL, expect=SERIAL, attempts=1, timeout=SCAN_TIMEOUT)
            except NoAnswer:
                continue
            if len(body) >= 8:
                found.append(Gateway(address, body[:8].hex().upper()))
        if found:
            break
    return found


def read_version(conversation, address):
    body = conversation.ask(address, ASK_VERSION, expect=VERSION)
    return body.split(b"\x00")[0].decode("ascii", "replace").replace("\r", " ").strip()


def read_identity(conversation, address):
    """The network the gateway runs: the active settings, or the stored ones if no key is active."""
    for stored in (0, 1):
        block = conversation.relay(address, ASK_CONFIG, bytes([0, stored]), expect=CONFIG)[:CONFIG_SIZE]
        if len(block) == CONFIG_SIZE and any(block[15:31]):
            return identity_from_block(block)
    raise NoAnswer("the gateway holds no network key")


def read_passive(conversation, address):
    """``(channel, passive)``: a passive gateway only listens and sends no beacons."""
    word = int.from_bytes(conversation.ask(address, ASK_CHANNEL, expect=CHANNEL)[:2], "big")
    return word & 0x3FFF, bool(word & PASSIVE)


def set_passive(conversation, address, passive):
    """Tell the gateway to stop running its network, or to run it again.

    This and `keep_settings` are the only things Pharos ever changes on a gateway.  It is meant for
    handing a plant to the stick without unplugging the gateway, and it is undone by calling it with
    ``passive`` False.
    """
    channel, _was = read_passive(conversation, address)
    conversation.ask(address, SET_CHANNEL, ((PASSIVE if passive else 0) | channel).to_bytes(2, "big"),
                     expect=CHANNEL_SET)
    return read_passive(conversation, address)


def keep_settings(conversation, address):
    """Make the gateway store its settings, so that a silent gateway stays silent after a power cut.

    The channel word with the passive bit is part of the settings; a gateway reads it when it starts.
    Returns False when the gateway does not take the request (an older firmware may not know it).
    """
    try:
        conversation.ask(address, KEEP, KEEP_WORD, expect=KEPT, attempts=1, timeout=2.0)
    except NoAnswer:
        return False
    return True


def identity_from_block(block):
    """36 bytes: 0, channel, network id(2), tree shape(8), contention slots, star blocks,
    threshold, key(16), options(4), floor."""
    shape = list(block[4:12])
    if 0 in shape:                             # the tree ends at the first zero; a gateway may leave junk behind it
        shape[shape.index(0):] = [0] * (8 - shape.index(0))
    return Identity(channel=block[1] & 0x1F, pan=int.from_bytes(block[2:4], "big"), key=bytes(block[15:31]),
                    fanout=tuple(shape), contention_slots=block[12], star_blocks=block[13])


def read_modules(conversation, address):
    """The gateway's module table: ``(short id, serial, joined)`` in the order of the short ids."""
    modules, start = {}, 0
    while start <= 0x3FF:
        body = conversation.relay(address, ASK_TABLE, start.to_bytes(2, "big"), expect=TABLE)
        if len(body) < 4:
            break
        count = int.from_bytes(body[2:4], "big")
        records = [body[4 + RECORD_SIZE * i:4 + RECORD_SIZE * (i + 1)] for i in range(count)]
        highest = None
        for record in records:
            if len(record) < RECORD_SIZE:
                continue
            word = int.from_bytes(record[8:10], "big")
            short_id = word & 0x3FF
            if not 1 <= short_id or word & ~(0x3FF | LISTED_ONLY):
                continue
            modules[short_id] = (short_id, record[:8].hex().upper(), not word & LISTED_ONLY)
            highest = short_id if highest is None else max(highest, short_id)
        if not count or highest is None:
            break
        start = highest + 1
    return [modules[short_id] for short_id in sorted(modules)]


def read_all(line, addresses=ADDRESSES):
    """Everything Pharos needs from the gateways on a line."""
    conversation = Conversation(line)
    gateways = find(conversation, addresses)
    for gateway in gateways:
        gateway.version = read_version(conversation, gateway.address)
        gateway.identity = read_identity(conversation, gateway.address)
        gateway.modules = read_modules(conversation, gateway.address)
    return gateways
