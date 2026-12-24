"""First setup with a stick as it comes out of the box: the assistant finds it, writes the firmware and uses it.

Every stick without a button takes the same way through the web API.  Port, chips and bootloaders exist only here.
"""
import binascii
import hashlib
import os
import struct
import sys
import time
import types

import pytest

from pharos.air import gecko, stick, tibsl
from pharos.app import api
from pharos.app.radio import Radio
from pharos.app.service import Refused, Service
from pharos.plant.store import Store
from test_gecko import Chip

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def answer_version(chip, data, board_id):
    """What the Pharos firmware says to ``V``."""
    if chip.runs == "pharos" and chip.baudrate == stick.BOARDS[board_id]["baud"] and b"V\n" in data:
        text = b"pharos-radio " + stick.bundled(board_id)["version"].encode() + b" (test)"
        chip.out += bytes([0xA5, 0x5B, len(text)]) + text


class DongleMax(Chip):
    """The EFR32 stick with its Zigbee firmware.  The ESP32 in front of the chip restarts if only DTR is off."""

    board, product = "sonoff_dongle_m", "SONOFF Dongle Max MG24"

    def __init__(self):
        super().__init__("zigbee")
        self.restarts = 0

    def lines(self, before, after):
        self.restarts += after == (False, True)

    def write(self, data):
        super().write(data)
        answer_version(self, data, self.board)

    def holds(self, image):
        return self.restarts == 0 and self.stored[:len(image)] == image


class DonglePlus:
    """The CC2652P stick with its Zigbee firmware and the ROM bootloader, which DTR and RTS start."""

    board, product = "sonoff_zbdongle_p", "Sonoff Zigbee 3.0 USB Dongle Plus"

    def __init__(self):
        self.runs, self.baudrate, self.out, self.time = "zigbee", 115200, bytearray(), 0.0
        self.flash, self.at, self.status = bytearray(b"\xff" * 0x58000), 0, 0x40

    in_waiting = property(lambda self: len(self.out))
    read, reset_input_buffer = Chip.read, Chip.reset_input_buffer

    def lines(self, before, after):
        if before[1] and not after[1]:                     # end of the reset: DTR chooses what starts
            self.runs = "bootloader" if after[0] else "pharos" if self.flash[0] != 0xFF else "zigbee"

    def write(self, data):
        if self.runs != "bootloader":
            answer_version(self, data, self.board)
        elif data == b"\x55\x55":
            self.out += tibsl.ACK
        elif data not in (tibsl.ACK, tibsl.NACK):
            assert data[0] == len(data) and data[1] == sum(data[2:]) & 0xFF
            self.out += tibsl.ACK
            answer = self._command(data[2], data[3:])
            if answer is not None:
                self.out += bytes([len(answer) + 2, sum(answer) & 0xFF]) + answer

    def _command(self, command, body):
        if command == tibsl.CMD_GET_STATUS:
            return bytes([self.status])
        if command == tibsl.CMD_GET_CHIP_ID:
            return b"\x00\x00\x00\x01"
        if command == tibsl.CMD_MEMORY_READ:
            return struct.pack("<I", len(self.flash) // tibsl.PAGE)
        if command == tibsl.CMD_CRC32:
            start, size, _ = struct.unpack(">III", body)
            return struct.pack(">I", binascii.crc32(self.flash[start:start + size]))
        if command == tibsl.CMD_BANK_ERASE:
            self.flash[:] = b"\xff" * len(self.flash)
        elif command == tibsl.CMD_DOWNLOAD:
            self.at = struct.unpack(">II", body)[0]
        elif command == tibsl.CMD_SEND_DATA:
            self.flash[self.at:self.at + len(body)] = body
            self.at += len(body)
        elif command == tibsl.CMD_RESET:
            self.runs = "pharos"
        return None

    def holds(self, image):
        return bytes(self.flash) == image


class DongleMP10(DonglePlus):
    """The CC2674P10 stick: its configuration has a page of its own.  The ESP32-S3 in front of it watches DTR and RTS."""

    board, product, usb_id = "sonoff_dongle_mp10", "SONOFF Dongle Max CC2674P10", ("303a", "4001")
    wafer = tibsl.WAFER_X4

    def __init__(self):
        super().__init__()
        self.flash, self.ccfg, self.held = bytearray(b"\xff" * tibsl.FLASH_SIZE_X4), bytearray(b"\x11" * tibsl.PAGE_X4), False

    def lines(self, before, after):
        if after == (False, True):
            self.held = True
        elif self.held:
            self.held = False
            self.runs = "bootloader" if after[0] else "pharos" if self.flash[0] != 0xFF else "zigbee"

    def _command(self, command, body):
        if command == tibsl.CMD_MEMORY_READ:
            assert struct.unpack(">I", body[:4])[0] == tibsl.ICEPICK_ID_X4
            return struct.pack("<I", 0x20000000 | self.wafer << 12 | 0x02F)
        if command == tibsl.CMD_SECTOR_ERASE:
            assert struct.unpack(">I", body)[0] == tibsl.CCFG_X4
            self.ccfg[:] = b"\xff" * len(self.ccfg)
            return None
        at = struct.unpack(">I", body[:4])[0] if command == tibsl.CMD_CRC32 else self.at
        if at < tibsl.CCFG_X4 or command not in (tibsl.CMD_CRC32, tibsl.CMD_SEND_DATA):
            return super()._command(command, body)
        if command == tibsl.CMD_CRC32:
            return struct.pack(">I", binascii.crc32(self.ccfg[:struct.unpack(">I", body[4:8])[0]]))
        self.ccfg[at - tibsl.CCFG_X4:at - tibsl.CCFG_X4 + len(body)] = body
        self.at += len(body)
        return None

    def holds(self, image):
        size = len(image) - tibsl.PAGE_X4
        return bytes(self.flash[:size]) == image[:size] and bytes(self.ccfg) == image[size:]


def port_class(chip):
    """``serial.Serial`` with ``chip`` behind it."""

    class Port:
        def __init__(self, port=None, baudrate=115200, timeout=None):
            self.port, self.timeout, self.is_open, self._lines = port, timeout, False, (True, True)
            self.baudrate = baudrate
            if port:
                self.open()

        def open(self):
            assert not self.is_open and os.path.exists(self.port)
            self.is_open, chip.baudrate = True, self.baudrate
            chip.lines((False, False), self._lines)

        def close(self):
            self.is_open = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

        def _set(self, lines):
            if self.is_open:
                chip.lines(self._lines, lines)
            self._lines = lines

        dtr = property(lambda self: self._lines[0], lambda self, on: self._set((on, self._lines[1])))
        rts = property(lambda self: self._lines[1], lambda self, on: self._set((self._lines[0], on)))
        in_waiting = property(lambda self: chip.in_waiting)

        def __setattr__(self, name, value):
            object.__setattr__(self, name, value)
            if name == "baudrate" and self.is_open:
                chip.baudrate = value

        def read(self, size=1):
            assert self.is_open
            if not chip.out:
                time.sleep(0.0005)                         # the driver's thread reads on and on
            return chip.read(size)

        def write(self, data):
            assert self.is_open
            chip.write(bytes(data))

        def flush(self):
            pass

        def reset_input_buffer(self):
            chip.reset_input_buffer()

    return Port


@pytest.fixture(params=[DonglePlus, DongleMax, DongleMP10], ids=lambda kind: kind.board)
def plugged_in(request, tmp_path, monkeypatch):
    """A stick on ttyUSB0 and a Pharos that has not been set up."""
    chip = request.param()
    device = tmp_path / "usb" / "1-1"
    (device / "1-1:1.0" / "ttyUSB0").mkdir(parents=True)
    (device / "product").write_text(chip.product + "\n")
    (tmp_path / "dev").mkdir()
    (tmp_path / "dev" / "ttyUSB0").touch()
    monkeypatch.setattr(stick, "DEV", str(tmp_path / "dev"))
    monkeypatch.setattr(stick, "SYS_TTY", str(tmp_path / "tty"))
    monkeypatch.setattr(stick, "_usb_devices", lambda sys_usb=None: [(str(device), *getattr(chip, "usb_id", ("10c4", "ea60")))])
    pyserial = types.ModuleType("serial")                  # the tests run without the real one
    pyserial.Serial, pyserial.SerialException = port_class(chip), type("SerialException", (OSError,), {})
    monkeypatch.setitem(sys.modules, "serial", pyserial)

    def pause(seconds):
        chip.time += seconds
    monkeypatch.setattr(stick, "time", types.SimpleNamespace(sleep=pause, monotonic=lambda: chip.time))
    for bootloader, defaults in ((gecko.Bootloader, (lambda: chip.time, pause)),
                                 (tibsl.Bsl, (2.0, lambda: chip.time, pause))):
        monkeypatch.setattr(bootloader.__init__, "__defaults__", defaults)
    store = Store(str(tmp_path / "store"))
    nothing = lambda *_: None                              # noqa: E731
    radio = Radio(store, nothing, nothing, nothing)
    yield chip, radio, Service(store, radio)
    radio.stop()


def in_use(radio, service):
    """The state of the stick once it has told the driver its version."""
    deadline = time.monotonic() + 8
    while not (radio.connected and radio.coordinator.stick_text) and time.monotonic() < deadline:
        time.sleep(0.01)
    return api.GET["/api/radio/stick"](service, {})


def test_the_assistant_writes_the_firmware_and_uses_the_stick(plugged_in):
    chip, radio, service = plugged_in
    before = api.GET["/api/radio/stick"](service, {})
    assert before["board"] == chip.board and before["state"] == "foreign" and not before["connected"]
    assert before["bundled"] and before["flash_without_button"]        # the button is there, and no other to be held
    radio._look()
    assert radio.driver is None                                        # not used while something else runs on it

    with pytest.raises(Refused):
        api.POST["/api/radio/flash"](service, {})
    assert chip.runs == "zigbee"                                       # never without being asked
    done = api.POST["/api/radio/flash"](service, {"confirm": True})
    with open(stick.bundled(chip.board)["path"], "rb") as firmware:
        assert chip.holds(firmware.read())
    assert done["ok"] and "writing" in done["steps"] and done["board"] == chip.board
    assert done["version"].startswith("pharos-radio " + done["expected"])

    radio._look()                                                      # what the search for a stick does every 5 s
    after = in_use(radio, service)
    assert after["connected"] and after["state"] == "pharos" and not after["error"]
    assert after["version"] == done["version"]
    assert radio.coordinator.max_dbm == min(radio.power_dbm, stick.BOARDS[chip.board]["tx_dbm_max"])

    radio.coordinator.stick_text = None                                # an update later on, while the stick is in use
    assert api.POST["/api/radio/flash"](service, {"confirm": True})["ok"] and chip.runs == "pharos"
    assert in_use(radio, service)["connected"]


@pytest.mark.parametrize("board_id", stick.BOARDS)
def test_every_stick_comes_with_all_it_needs(board_id):
    board, bundled = stick.BOARDS[board_id], stick.bundled(board_id)
    with open(bundled["path"], "rb") as firmware:
        assert hashlib.sha256(firmware.read()).hexdigest() == bundled["sha256"]
    assert board["flasher"] in ("uf2", "ti_bsl", "gecko")
    assert board_id in [entry["id"] for entry in stick.compatible() if entry["firmware"]]
    with open(os.path.join(ROOT, "packaging", "udev", "99-pharos-radio.rules"), encoding="utf-8") as rules:
        text = rules.read()
    for vendor, product in board.get("usb_ids", [stick.PHAROS_ID]):
        assert 'ATTRS{idVendor}=="%s", ATTRS{idProduct}=="%s"' % (vendor, product) in text


def test_the_cc26x4_flasher_refuses_other_chips_and_images():
    board = stick.BOARDS["sonoff_dongle_mp10"]
    with open(stick.bundled("sonoff_dongle_mp10")["path"], "rb") as firmware:
        good = firmware.read()
    bl = len(good) - tibsl.PAGE_X4 + tibsl.BL_CONFIG_OFF_X4
    assert tibsl.check_image(good, board)["pin"] == 15
    for bad in (good[:-4], good[tibsl.PAGE_X4:-tibsl.PAGE_X4], good[:bl] + b"\0\0\0\0" + good[bl + 4:],
                good[:bl + 1] + b"\x07" + good[bl + 2:]):         # no bootloader, or on another pin
        with pytest.raises(tibsl.BslError):
            tibsl.check_image(bad, board)
    chip = DongleMP10()
    chip.wafer, chip.runs, chip.timeout = 0xBB41, "bootloader", 0
    with pytest.raises(tibsl.BslError, match="kein CC26x4"):
        tibsl.flash_image(tibsl.Bsl(chip), good, board)
    assert chip.flash.count(0xFF) == len(chip.flash) and chip.ccfg[0] == 0x11      # nothing written, nothing erased


def test_a_dongle_mp10_without_the_link_firmware_says_what_is_missing():
    """The manufacturer's ESP32-S3 firmware does not pass DTR and RTS on."""
    board = stick.BOARDS["sonoff_dongle_mp10"]
    with open(stick.bundled("sonoff_dongle_mp10")["path"], "rb") as firmware:
        image = firmware.read()
    chip = DongleMP10()
    chip.lines = lambda before, after: None
    serial = types.SimpleNamespace(Serial=port_class(chip))
    with pytest.raises(tibsl.BslError, match="Netzwerk-Firmware"):
        tibsl.open_and_flash(__file__, image, board, serial_mod=serial)
    assert chip.runs == "zigbee"
