"""Writing firmware through the Gecko bootloader of Silicon Labs chips (EFR32).

The bootloader has no button here: the running firmware has to start it.  That works from the Pharos
firmware, from a Zigbee coordinator (EZSP) and from a Thread radio (Spinel).  A failed upload leaves the
bootloader in place, so the next attempt starts from there.
"""
import binascii
import re
import struct
import time

MENU = b"BL > "
SOH, EOT, ACK, NAK, CAN = 0x01, 0x04, 0x06, 0x15, 0x18
BLOCK = 128
GBL_HEADER, GBL_PROGRAM, GBL_PROGRAM_ERASE, GBL_END = 0x03A617EB, 0xFE0101FE, 0xFD0303FD, 0xFC0404FC
GBL_APPLICATION = 0xF40A0AF4                   # name and version of the application, nothing that is written
FLAG, ESCAPE = 0x7E, 0x7D


class GeckoError(Exception):
    pass


def check_image(data, base=0x08006000, end=0x08180000):
    """Refuse everything that is not a complete, unencrypted GBL file for the application area."""
    at, kinds, programs = 0, [], 0
    while at + 8 <= len(data):
        kind, length = struct.unpack_from("<II", data, at)
        if at + 8 + length > len(data):
            break
        body = data[at + 8:at + 8 + length]
        if not kinds and kind != GBL_HEADER:
            break
        if kind not in (GBL_HEADER, GBL_APPLICATION, GBL_PROGRAM, GBL_PROGRAM_ERASE, GBL_END):
            raise GeckoError("GBL-Datei enthaelt mehr als eine Anwendung (%08X) - abgelehnt" % kind)
        if kind == GBL_HEADER and (length != 8 or struct.unpack("<I", body[4:])[0] != 0):
            raise GeckoError("GBL-Datei ist verschluesselt oder signiert - abgelehnt")
        if kind in (GBL_PROGRAM, GBL_PROGRAM_ERASE):
            start = struct.unpack_from("<I", body)[0]
            if start < base or start + length - 4 > end:
                raise GeckoError("GBL schreibt ausserhalb der Anwendung (%08X) - abgelehnt" % start)
            programs += 1
        kinds.append(kind)
        at += 8 + length
        if kind == GBL_END:
            if length != 4 or binascii.crc32(data[:at - 4]) != struct.unpack("<I", body)[0]:
                raise GeckoError("Pruefsumme der GBL-Datei stimmt nicht")
            if not programs:
                raise GeckoError("GBL-Datei ohne Programm")
            return at
    raise GeckoError("keine vollstaendige GBL-Datei")


def _crc_x25(data):                            # HDLC frames of Spinel
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def _stuff(data, special):
    out = bytearray()
    for byte in data:
        out += bytes([ESCAPE, byte ^ 0x20]) if byte in special else bytes([byte])
    return bytes(out)


def spinel(payload):
    framed = payload + struct.pack("<H", _crc_x25(payload))
    return bytes([FLAG]) + _stuff(framed, (FLAG, ESCAPE, 0x11, 0x13, 0xF8)) + bytes([FLAG])


SPINEL_TO_BOOTLOADER = spinel(b"\x80\x01\x03")            # reset, into the bootloader


def ash(control, payload=b""):
    """One frame of ASH, the serial protocol below EZSP.  Data is mixed with a fixed pseudo-random row."""
    mixed, state = bytearray(), 0x42
    for byte in payload:
        mixed.append(byte ^ state)
        state = state >> 1 ^ 0xB8 if state & 1 else state >> 1
    framed = bytes([control]) + bytes(mixed)
    framed += struct.pack(">H", binascii.crc_hqx(framed, 0xFFFF))
    return _stuff(framed, (FLAG, ESCAPE, 0x11, 0x13, 0x18, 0x1A)) + bytes([FLAG])


def ash_frames(data):
    """The intact frames in ``data`` as (control, payload)."""
    for part in bytes(data).split(bytes([FLAG]))[:-1]:
        raw, escaped = bytearray(), False
        for byte in part:
            if byte in (0x11, 0x13):
                continue
            if byte == 0x1A:
                raw.clear()
            elif byte == ESCAPE:
                escaped = True
            else:
                raw.append(byte ^ 0x20 if escaped else byte)
                escaped = False
        if len(raw) >= 3 and binascii.crc_hqx(bytes(raw[:-2]), 0xFFFF) == struct.unpack(">H", raw[-2:])[0]:
            mixed, state = bytearray(), 0x42
            for byte in raw[1:-2]:
                mixed.append(byte ^ state)
                state = state >> 1 ^ 0xB8 if state & 1 else state >> 1
            yield raw[0], bytes(mixed) if not raw[0] & 0x80 else bytes(raw[1:-2])


class Bootloader:
    def __init__(self, port, clock=time.monotonic, sleep=time.sleep):
        self.port, self._clock, self._sleep = port, clock, sleep

    def _read(self, seconds, done):
        """Collect until ``done(data)`` is true or the time is over."""
        data, end = bytearray(), self._clock() + seconds
        while self._clock() < end:
            data += self.port.read(max(1, min(512, getattr(self.port, "in_waiting", 0) or 1)))
            if done(data):
                break
        return bytes(data)

    def _ask(self, data, seconds, done):
        self.port.reset_input_buffer()
        self.port.write(data)
        return self._read(seconds, done)

    def menu(self, seconds=0.7):
        """The version of the bootloader if it is the one that answers."""
        text = self._ask(b"\r\n", seconds, lambda data: MENU in data)
        match = re.search(rb"Bootloader v([0-9A-Za-z.]+)", text)
        return match.group(1).decode() if match and MENU in text else None

    def _from_zigbee(self):
        answer = self._ask(b"\x1a" + ash(0xC0), 2.0, lambda data: any(c == 0xC1 for c, _ in ash_frames(data)))
        if not any(control == 0xC1 for control, _ in ash_frames(answer)):
            return False
        # EZSP wants its version agreed first: once in the old format, then in the format of that version
        answers = lambda data: [body for control, body in ash_frames(data) if not control & 0x80]    # noqa: E731
        first = answers(self._ask(ash(0x00, b"\x00\x00\x00\x04"), 1.5, answers))
        if not first or len(first[0]) < 4:
            return False
        version = first[0][3]
        self.port.write(ash(0x81))
        if version >= 8:
            if not answers(self._ask(ash(0x11, b"\x01\x00\x01\x00\x00" + bytes([version])), 1.5, answers)):
                return False
            self.port.write(ash(0x82))
            launch = ash(0x22, b"\x02\x00\x01\x8f\x00\x01")
        else:
            launch = ash(0x11, b"\x01\x00\x8f\x01" if version < 5 else b"\x01\x00\xff\x00\x8f\x01")
        self.port.write(launch)
        return True

    def enter(self, bauds=(115200, 460800)):
        """Bring the chip into the bootloader, whatever runs on it.  Returns the bootloader's version."""
        for _ in range(2):
            self.port.baudrate = 115200                   # the bootloader always speaks this
            version = self.menu()
            if version:
                return version
            for baud in bauds:
                self.port.baudrate = baud
                self.port.write(b"\nB\n")                 # Pharos firmware
                self._sleep(0.1)
                self.port.write(bytes([FLAG]) + SPINEL_TO_BOOTLOADER)
                self._sleep(0.6)
                self.port.baudrate = 115200
                version = self.menu()
                if version:
                    return version
                self.port.baudrate = baud
                if self._from_zigbee():
                    self._sleep(1.0)
                    self.port.baudrate = 115200
                    version = self.menu(1.5)
                    if version:
                        return version
        raise GeckoError("Bootloader meldet sich nicht (Stick im USB-Betrieb mit 115200 Baud? Sonst in der "
                         "Weboberflaeche des Sticks umstellen)")

    def upload(self, data, progress=None):
        data += b"\xff" * (-len(data) % BLOCK)
        answer = self._ask(b"1", 5.0, lambda got: got.endswith(b"C"))
        if not answer.endswith(b"C"):
            raise GeckoError("Bootloader nimmt keine Datei an")
        self.port.reset_input_buffer()
        blocks = len(data) // BLOCK
        for index in range(blocks):
            block = data[index * BLOCK:(index + 1) * BLOCK]
            number = (index + 1) & 0xFF
            self._send(bytes([SOH, number, 0xFF - number]) + block + struct.pack(">H", binascii.crc_hqx(block, 0)))
            if progress and index % 16 == 0:
                progress(index / blocks)
        self._send(bytes([EOT]))
        text = self._read(5.0, lambda got: b"Serial upload" in got and b"\r\n" in got.split(b"Serial upload", 1)[1])
        if b"Serial upload complete" not in text:
            raise GeckoError("Bootloader hat die Datei abgelehnt: %s"
                             % text.decode("ascii", "replace").replace("\x00", "").strip())

    def _send(self, packet, tries=5):
        for _ in range(tries):
            self.port.write(packet)
            end = self._clock() + 3.0
            while self._clock() < end:
                answer = self.port.read(1)
                if not answer or answer == b"C":           # a late "ready" of the start
                    continue
                if answer[0] == ACK:
                    return
                if answer[0] == CAN:
                    raise GeckoError("Bootloader hat die Uebertragung abgebrochen")
                break
        raise GeckoError("Uebertragung an den Bootloader fehlgeschlagen")

    def run(self):
        if not any(self.menu(1.0) for _ in range(6)):      # it needs a moment after an upload
            raise GeckoError("Bootloader antwortet nach dem Schreiben nicht")
        self.port.write(b"2")
        self._sleep(0.3)


def _serial_port(tty, board):
    import serial
    port = serial.Serial()
    port.port, port.baudrate, port.timeout = tty, 115200, 0.05
    port.dtr, port.rts = board.get("open_lines") or (True, True)
    port.open()
    return port


def open_and_flash(tty, image, board, progress=None, opener=None):
    """``opener`` gives the port of a stick that is not on USB."""
    say = progress or (lambda *_: None)
    check_image(image)
    port = None
    try:
        port = opener(tty) if opener else _serial_port(tty, board)
        port.timeout = 0.05
        loader = Bootloader(port)
        say("bootloader")
        version = loader.enter()
        say("writing")
        loader.upload(image)
        say("restart")
        loader.run()
        return {"ok": True, "bytes": len(image), "bootloader": version}
    except OSError as reason:                              # unplugged, or another program has the port
        raise GeckoError("Port %s: %s" % (tty, reason)) from reason
    finally:
        if port is not None:
            port.close()
