"""Writing the firmware of the EFR32 stick, against a bootloader and firmwares that exist only here."""
import binascii
import json
import os
import struct

import pytest

from pharos.air import gecko, stick

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MENU = b"\r\nGecko Bootloader v2.04.02\r\n1. upload gbl\r\n2. run\r\n3. ebl info\r\nBL > \x00"


def image():
    man = stick.bundled("sonoff_dongle_m")
    with open(man["path"], "rb") as f:
        return f.read()


class Chip:
    """A serial port with a chip behind it.  ``runs`` is what the chip executes."""

    def __init__(self, runs, reject=False, garble=()):
        self.runs, self.reject, self.garble = runs, reject, set(garble)
        self.baudrate, self.out, self.stored, self.upload, self.time = 115200, bytearray(), None, None, 0.0
        self.expects = 0                                   # EZSP: next frame number of the host

    in_waiting = property(lambda self: len(self.out))

    def read(self, size):
        self.time += 0.0 if self.out else 0.05
        data, self.out = bytes(self.out[:size]), self.out[size:]
        return data

    def reset_input_buffer(self):
        self.out.clear()

    def write(self, data):
        if self.runs == "bootloader":
            return self._bootloader(data) if self.baudrate == 115200 else None
        if self.runs == "pharos" and self.baudrate == 115200 and b"\nB\n" in data:
            self.runs = "bootloader"
        if self.runs == "thread" and self.baudrate == 460800 and gecko.SPINEL_TO_BOOTLOADER in data:
            self.runs = "bootloader"
        if self.runs == "zigbee" and self.baudrate == 115200:
            for control, body in gecko.ash_frames(data):
                if control == 0xC0:
                    self.out += b"\x1a" + gecko.ash(0xC1)
                elif not control & 0x80:
                    assert control >> 4 == self.expects
                    self.expects += 1
                    if body == b"\x00\x00\x00\x04":
                        self.out += gecko.ash(0x01, b"\x00\x80\x00\x0d\x02\x30\x74")
                    elif body == b"\x01\x00\x01\x00\x00\x0d":
                        self.out += gecko.ash(0x12, b"\x01\x80\x01\x00\x00\x0d\x02\x30\x74")
                    elif body == b"\x02\x00\x01\x8f\x00\x01":
                        self.runs = "bootloader"

    def _bootloader(self, data):
        if self.upload is None:
            for byte in data:
                if byte == ord("1"):
                    self.upload = bytearray()
                    self.out += b"\r\nbegin upload\r\nC"
                    return
                if byte == ord("2"):
                    self.runs = "pharos"
                    return
                self.out += MENU
        elif data[0] == gecko.EOT:
            self.out.append(gecko.ACK)
            self.out += b"\r\nSerial upload aborted\r\nfile invalid\r\n" if self.reject else b"\r\nSerial upload complete\r\n"
            self.stored, self.upload = bytes(self.upload), None
        else:
            number, block = data[1], data[3:-2]
            assert data[0] == gecko.SOH and data[2] == 0xFF - number and len(block) == 128
            assert struct.unpack(">H", data[-2:])[0] == binascii.crc_hqx(block, 0)
            if number in self.garble:
                self.garble.discard(number)
                self.out.append(gecko.NAK)
                return
            assert number == len(self.upload) // 128 + 1 & 0xFF
            self.upload += block
            self.out.append(gecko.ACK)


def loader(chip):
    return gecko.Bootloader(chip, clock=lambda: chip.time, sleep=lambda s: setattr(chip, "time", chip.time + s))


@pytest.mark.parametrize("runs", ["bootloader", "pharos", "thread", "zigbee"])
def test_the_firmware_is_written_whatever_runs_on_the_stick(runs):
    chip, data = Chip(runs, garble=(3, 200)), image()
    work = loader(chip)
    assert work.enter() == "2.04.02"
    work.upload(data)
    work.run()
    assert chip.stored[:len(data)] == data and not chip.stored[len(data):].strip(b"\xff") and chip.runs == "pharos"


def test_a_stick_that_does_not_answer_is_reported():
    with pytest.raises(gecko.GeckoError, match="115200"):
        loader(Chip("something else")).enter()


def test_a_refused_file_is_reported_and_nothing_is_started():
    chip = Chip("bootloader", reject=True)
    with pytest.raises(gecko.GeckoError, match="file invalid"):
        loader(chip).upload(image())
    assert chip.runs == "bootloader"


def test_only_complete_files_for_the_application_area_are_accepted():
    data = image()
    assert gecko.check_image(data) == len(data)
    for broken in (b"", data[:-9], data[:500] + bytes([data[500] ^ 1]) + data[501:], b"\x7fELF" + data):
        with pytest.raises(gecko.GeckoError):
            gecko.check_image(broken)
    at = data.index(struct.pack("<I", gecko.GBL_PROGRAM_ERASE)) + 8
    over_bootloader = data[:at] + struct.pack("<I", 0x08000000) + data[at + 4:-4]
    with pytest.raises(gecko.GeckoError, match="ausserhalb"):
        gecko.check_image(over_bootloader + struct.pack("<I", binascii.crc32(over_bootloader)))


def test_a_file_that_would_replace_the_bootloader_is_refused():
    data, end = image(), struct.pack("<II", gecko.GBL_END, 4)
    assert data[-12:-4] == end
    with_bootloader = data[:-12] + struct.pack("<II", 0xF50909F5, 8) + bytes(8) + end
    with pytest.raises(gecko.GeckoError, match="F50909F5"):
        gecko.check_image(with_bootloader + struct.pack("<I", binascii.crc32(with_bootloader)))


def test_the_bundled_firmware_belongs_to_its_manifest_and_board():
    man = json.load(open(os.path.join(ROOT, "firmware", "pharos-radio-efr32mg24", "manifest.json"), encoding="utf-8"))
    assert man["board"] in stick.BOARDS and b"pharos-radio " + man["version"].encode() + b" " in image()
    import hashlib
    assert hashlib.sha256(image()).hexdigest() == man["sha256"]


def test_the_sonoff_sticks_are_told_apart():
    ids = ("10c4", "ea60")
    assert stick._serial_board(*ids, "SONOFF Dongle Max MG24") == "sonoff_dongle_m"
    assert stick._serial_board(*ids, "Sonoff Zigbee 3.0 USB Dongle Plus") == "sonoff_zbdongle_p"
    assert stick._serial_board(*ids, "SONOFF Dongle Plus MG24") is None
    assert stick._serial_board(*ids, "CP2102N USB to UART Bridge Controller") is None
    rules = open(os.path.join(ROOT, "packaging", "udev", "99-pharos-radio.rules"), encoding="utf-8").read()
    assert 'ATTRS{product}=="SONOFF Dongle Max MG24"' in rules
