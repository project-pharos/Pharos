"""Writing firmware through the serial ROM bootloader of CC13xx/CC26xx chips."""
import binascii
import struct
import time

ACK, NACK = b"\x00\xcc", b"\x00\x33"
CMD_PING, CMD_DOWNLOAD, CMD_GET_STATUS, CMD_SEND_DATA, CMD_RESET = 0x20, 0x21, 0x23, 0x24, 0x25
CMD_SECTOR_ERASE, CMD_CRC32, CMD_GET_CHIP_ID, CMD_MEMORY_READ, CMD_BANK_ERASE = 0x26, 0x27, 0x28, 0x2A, 0x2C
ST_SUCCESS = 0x40
STATUS_TEXT = {0x40: "ok", 0x41: "unbekannter Befehl", 0x42: "ungueltiger Befehl", 0x43: "ungueltige Adresse",
               0x44: "Flash-Fehler"}
CHUNK = 248

FLASH_SIZE_CC26X2 = 0x58000
PAGE = 0x2000
CCFG_SIZE = 0x58
BL_CONFIG_OFF = 0x30
FCFG_FLASH_SIZE_REG = 0x4003002C

# CC13x4/CC26x4: the configuration has a page of its own outside of the flash.  An image holds the used pages of
# the flash and then that page.
CCFG_X4 = 0x50000000
PAGE_X4 = 0x800
FLASH_SIZE_X4 = 0x100000
CCFG_SIZE_X4 = 0x7C
BL_CONFIG_OFF_X4 = 0x28
IMAGE_START_OFF_X4 = 0x40
ICEPICK_ID_X4 = 0x50000B18
WAFER_X4 = 0xBB78


class BslError(Exception):
    pass


def ccfg_bl_config(image, flash_size=FLASH_SIZE_CC26X2):
    if len(image) < flash_size:
        raise BslError("Abbild kleiner als der Flash (%d < %d): CCFG fehlt" % (len(image), flash_size))
    return _bl_config(image, flash_size - CCFG_SIZE + BL_CONFIG_OFF)


def _bl_config(image, off):
    raw = struct.unpack_from("<I", image, off)[0]
    return {"raw": raw, "enable": (raw >> 24) & 0xFF == 0xC5, "backdoor": raw & 0xFF == 0xC5,
            "pin": (raw >> 8) & 0xFF, "level": (raw >> 16) & 1}


def check_image(image, board):
    if board.get("ccfg_page"):
        if len(image) % PAGE_X4 or not 2 * PAGE_X4 <= len(image) <= FLASH_SIZE_X4 + PAGE_X4:
            raise BslError("Abbild hat eine ungueltige Groesse (%d Byte)" % len(image))
        ccfg = image[-PAGE_X4:]
        if ccfg[CCFG_SIZE_X4:].count(0xFF) != PAGE_X4 - CCFG_SIZE_X4 or \
                struct.unpack_from("<I", ccfg, IMAGE_START_OFF_X4)[0] != 0:
            raise BslError("Abbild ohne gueltige CCFG-Seite - abgelehnt")
        bl = _bl_config(ccfg, BL_CONFIG_OFF_X4)
    else:
        fs = int(board.get("flash_size", FLASH_SIZE_CC26X2))
        if len(image) != fs:
            raise BslError("Abbild muss genau %d Byte gross sein (ist %d)" % (fs, len(image)))
        bl = ccfg_bl_config(image, fs)
    if not bl["enable"]:
        raise BslError("CCFG schaltet den ROM-Bootloader ab - abgelehnt (Stick waere ohne Programmiergeraet verloren)")
    if not bl["backdoor"]:
        raise BslError("CCFG ohne Bootloader-Backdoor - abgelehnt")
    pin, level = board.get("bsl_pin"), board.get("bsl_level")
    if pin is not None and bl["pin"] != int(pin):
        raise BslError("CCFG-Backdoor auf DIO%d, die Platine nutzt DIO%d - abgelehnt" % (bl["pin"], int(pin)))
    if level is not None and bl["level"] != int(level):
        raise BslError("CCFG-Backdoor-Pegel %d passt nicht zur Platine (%d) - abgelehnt" % (bl["level"], int(level)))
    return bl


class Bsl:

    def __init__(self, ser, timeout=2.0, clock=time.monotonic, sleep=time.sleep):
        self.s = ser
        self.timeout = timeout
        self.clock, self.sleep = clock, sleep

    def invoke(self, sequence):
        for dtr, rts, wait in sequence:
            if dtr is not None:
                self.s.dtr = bool(dtr)
            if rts is not None:
                self.s.rts = bool(rts)
            if wait:
                self.sleep(wait)

    def sync(self, tries=3):
        for _ in range(tries):
            try:
                if hasattr(self.s, "reset_input_buffer"):
                    self.s.reset_input_buffer()
                self.s.write(b"\x55\x55")
                if self._ack(quiet=True):
                    return True
            except BslError:
                pass
        return False

    def _read_exact(self, n):
        out = bytearray()
        end = self.clock() + self.timeout
        while len(out) < n:
            b = self.s.read(n - len(out))
            if b:
                out += b
                end = self.clock() + self.timeout
            elif self.clock() > end:
                raise BslError("keine Antwort vom Bootloader")
        return bytes(out)

    def _ack(self, quiet=False):
        end = self.clock() + self.timeout
        while True:
            b = self.s.read(1)
            if not b:
                if self.clock() > end:
                    if quiet:
                        return False
                    raise BslError("keine Quittung vom Bootloader")
                continue
            if b == b"\x00":
                continue
            if b == b"\xcc":
                return True
            if b == b"\x33":
                if quiet:
                    return False
                raise BslError("Bootloader meldet NACK")

    def _send(self, cmd, data=b""):
        body = bytes([cmd]) + bytes(data)
        if len(body) + 2 > 255:
            raise BslError("Paket zu gross")
        self.s.write(bytes([len(body) + 2, sum(body) & 0xFF]) + body)
        self._ack()

    def _recv(self):
        n = self._read_exact(1)[0]
        if n < 2:
            raise BslError("Antwortpaket ungueltig")
        chk = self._read_exact(1)[0]
        data = self._read_exact(n - 2)
        if sum(data) & 0xFF != chk:
            self.s.write(NACK)
            raise BslError("Pruefsumme der Antwort falsch")
        self.s.write(ACK)
        return data

    def status(self):
        self._send(CMD_GET_STATUS)
        return self._recv()[0]

    def _cmd_ok(self, cmd, data=b"", what=""):
        self._send(cmd, data)
        st = self.status()
        if st != ST_SUCCESS:
            raise BslError("%s: %s (0x%02X)" % (what or "Befehl 0x%02X" % cmd, STATUS_TEXT.get(st, "?"), st))

    def ping(self):
        self._send(CMD_PING)
        return True

    def chip_id(self):
        self._send(CMD_GET_CHIP_ID)
        return struct.unpack(">I", self._recv()[:4])[0]

    def read32(self, addr):
        self._send(CMD_MEMORY_READ, struct.pack(">IBB", addr, 1, 1))
        return struct.unpack("<I", self._recv()[:4])[0]

    def crc32(self, addr, size):
        self._send(CMD_CRC32, struct.pack(">III", addr, size, 0))
        return struct.unpack(">I", self._recv()[:4])[0]

    def bank_erase(self):
        self._cmd_ok(CMD_BANK_ERASE, what="Loeschen")

    def sector_erase(self, addr):
        self._cmd_ok(CMD_SECTOR_ERASE, struct.pack(">I", addr), what="Seite loeschen @%05X" % addr)

    def write(self, addr, data):
        if addr % 4 or len(data) % 4:
            raise BslError("Schreiben nur 4-Byte-ausgerichtet")
        self._cmd_ok(CMD_DOWNLOAD, struct.pack(">II", addr, len(data)), what="Download @%05X" % addr)
        for i in range(0, len(data), CHUNK):
            self._cmd_ok(CMD_SEND_DATA, data[i:i + CHUNK], what="Daten @%05X" % (addr + i))

    def reset(self):
        self._send(CMD_RESET)


def _crc(data):
    return binascii.crc32(data) & 0xFFFFFFFF


def _write_pages(bsl, image, page_size):
    written = 0
    for a in range(0, len(image), page_size):
        page = image[a:a + page_size]
        if page.count(0xFF) == len(page):
            continue
        bsl.write(a, page)
        written += len(page)
    return written


def _flash_x4(bsl, image, bl, say):
    if bsl.read32(ICEPICK_ID_X4) >> 12 & 0xFFFF != WAFER_X4:
        raise BslError("Der Funkchip ist kein CC26x4 - nichts geschrieben")
    app, ccfg = image[:-PAGE_X4], image[-PAGE_X4:]
    say("erase")
    bsl.bank_erase()
    bsl.sector_erase(CCFG_X4)                      # the chip puts values there that keep the bootloader reachable
    say("writing")
    written = _write_pages(bsl, app, PAGE_X4)
    if bsl.crc32(0, len(app)) != _crc(app):
        raise BslError("Pruefung nach dem Schreiben fehlgeschlagen (CRC) - CCFG nicht geschrieben, Bootloader bleibt")
    say("ccfg")
    bsl.write(CCFG_X4, ccfg[:CCFG_SIZE_X4])
    if bsl.crc32(CCFG_X4, CCFG_SIZE_X4) != _crc(ccfg[:CCFG_SIZE_X4]):
        raise BslError("Pruefung der CCFG fehlgeschlagen (CRC)")
    say("reset")
    bsl.reset()
    return {"ok": True, "bytes": written + CCFG_SIZE_X4, "bl_config": "%08X" % bl["raw"], "crc32": "%08X" % _crc(image)}


def flash_image(bsl, image, board, progress=None):
    say = progress or (lambda *_: None)
    bl = check_image(image, board)
    if board.get("ccfg_page"):
        return _flash_x4(bsl, image, bl, say)
    fs = len(image)
    try:
        pages = bsl.read32(FCFG_FLASH_SIZE_REG) & 0xFF
        if pages and pages * PAGE != fs:
            raise BslError("Chip meldet %d KiB Flash, Abbild ist fuer %d KiB" % (pages * PAGE // 1024, fs // 1024))
    except BslError as e:
        if "Flash" in str(e):
            raise
    cid = None
    try:
        cid = bsl.chip_id()
    except BslError:
        pass
    say("erase")
    bsl.bank_erase()
    body = fs - PAGE
    say("writing")
    written = _write_pages(bsl, image[:body], PAGE)
    if bsl.crc32(0, body) != _crc(image[:body]):
        raise BslError("Pruefung nach dem Schreiben fehlgeschlagen (CRC) - CCFG nicht geschrieben, Bootloader bleibt")
    say("ccfg")
    bsl.write(body, image[body:])
    if bsl.crc32(0, fs) != _crc(image):
        raise BslError("Pruefung des ganzen Abbilds fehlgeschlagen (CRC)")
    say("reset")
    bsl.reset()
    return {"ok": True, "bytes": written + PAGE, "chip_id": "%08X" % cid if cid is not None else None,
            "bl_config": "%08X" % bl["raw"], "crc32": "%08X" % _crc(image)}


def open_and_flash(tty, image, board, progress=None, serial_mod=None, opener=None, starter=None):
    """``opener`` gives the port of a stick that is not on USB, ``starter`` starts its radio chip again."""
    check_image(image, board)
    if opener is not None:
        with opener(tty) as port:
            starter(True)
            bsl = Bsl(port)
            try:
                if not bsl.sync():
                    raise BslError("ROM-Bootloader meldet sich nicht")
                return flash_image(bsl, image, board, progress)
            finally:
                starter(False)
    if serial_mod is None:
        import serial as serial_mod
    s = serial_mod.Serial()
    s.port = tty
    s.baudrate = int(board.get("bsl_baud", 115200))
    s.timeout = 0.2
    s.dtr = False
    s.rts = False
    s.open()
    try:
        bsl = Bsl(s)
        for seq in board.get("bsl_sequences") or [[]]:
            bsl.invoke(seq)
            if bsl.sync():
                break
        else:
            raise BslError(board.get("no_answer") or "ROM-Bootloader meldet sich nicht (DTR/RTS-Folge der Platine?)")
        return flash_image(bsl, image, board, progress)
    finally:
        try:
            bsl.invoke(board.get("run_sequence") or [])
        except Exception:  # noqa: BLE001
            pass
        s.close()
