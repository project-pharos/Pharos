"""The radio stick as a USB device: finding it, asking its version and writing the bundled firmware."""
import glob
import hashlib
import json
import os
import stat
import struct
import time

from ..system import in_container

SYS_USB = "/sys/bus/usb/devices"
SYS_BLOCK = "/sys/block"
SYS_TTY = "/sys/class/tty"
DEV = "/dev"

PHAROS_ID = ("1209", "7154")
BOOTLOADER_IDS = {("2886", "f00f"): "Makerdiary nRF52840 MDK USB Dongle"}
FOREIGN_HINTS = ("nrf52", "nrf528", "makerdiary", "mdk")
FOREIGN_IDS = {("1915", "c00a"), ("1915", "521f"), ("1915", "cafe"), ("2886", "f00e")}
UF2_MAGIC0, UF2_MAGIC1, UF2_MAGIC_END = 0x0A324655, 0x9E5D5157, 0x0AB16F30
WRITE_OFFSET = 512 * 4096
def _fw_root():
    """Bundled stick firmware: next to the package when installed, at the top of the source tree otherwise."""
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = (os.environ.get("PHAROS_FIRMWARE"), os.path.join(os.path.dirname(package), "firmware"),
                  os.path.join(os.path.dirname(os.path.dirname(package)), "firmware"))
    return next((c for c in candidates if c and os.path.isdir(c)), candidates[1])


FW_ROOT = _fw_root()
FW_DIR = os.path.join(FW_ROOT, "pharos-radio")

BOARDS = {
    "mdk_nrf52840": {
        "name": "Makerdiary nRF52840 MDK USB Dongle", "chip": "nRF52840", "tx_dbm_max": 8, "fw_dir": "pharos-radio",
        "flasher": "uf2", "baud": 115200, "tested": True,
    },
    "sonoff_zbdongle_p": {
        "name": "SONOFF Zigbee 3.0 USB Dongle Plus (ZBDongle-P)", "chip": "TI CC2652P",
        "tx_dbm_max": 17,
        "fw_dir": "pharos-radio-cc2652p", "flasher": "ti_bsl", "baud": 460800,
        "tested": True,
        "usb_ids": [("10c4", "ea60")], "product_hints": ("sonoff zigbee 3.0 usb dongle plus",),
        "product_exclude": ("v2",),
        "flash_size": 0x58000, "bsl_pin": 15, "bsl_level": 0, "bsl_baud": 115200,
        "bsl_sequences": [
            [(False, None, 0.0), (None, True, 0.0), (True, None, 0.0), (None, False, 0.002), (None, True, 0.1)],
            [(True, False, 0.0), (True, True, 0.002), (True, False, 0.002), (False, False, 0.25)],
            [(False, True, 0.0), (True, True, 0.002), (False, True, 0.002), (False, False, 0.25)],
        ],
        "run_sequence": [(False, False, 0.0)],
        "open_lines": (False, False),
        "boot_after_open_s": 1.0,
    },
    "sonoff_dongle_m": {
        "name": "SONOFF Dongle Max (Dongle-M)", "chip": "EFR32MG24", "tx_dbm_max": 17,
        "fw_dir": "pharos-radio-efr32mg24", "flasher": "gecko", "baud": 115200,
        "tested": False,
        "usb_ids": [("10c4", "ea60")], "product_hints": ("sonoff dongle max mg24",),
        # The ESP32 between USB and the radio chip restarts if DTR goes off before RTS; both on leaves it alone.
        "open_lines": (True, True),
        "link": "esp32",
    },
    "sonoff_dongle_mp10": {
        "name": "SONOFF Dongle Max CC2674P10 (Dongle-MP10)", "chip": "TI CC2674P10", "tx_dbm_max": 17,
        "fw_dir": "pharos-radio-cc2674p10", "flasher": "ti_bsl", "baud": 115200,
        "tested": False,
        "usb_ids": [("303a", "4001")], "product_hints": ("sonoff dongle max cc2674p10",),
        "ccfg_page": True, "bsl_pin": 15, "bsl_level": 0, "bsl_baud": 115200,
        # The ESP32-S3 is the USB port: RTS alone holds the radio chip in reset, DTR chooses what starts after that.
        "bsl_sequences": [[(True, True, 0.0), (False, True, 0.1), (True, True, 0.6)]],
        "run_sequence": [(True, True, 0.0)],
        "open_lines": (True, True),
        "no_answer": "Funkchip meldet sich nicht. Der Stick braucht zuerst einmal die Netzwerk-Firmware von Pharos "
                     "(firmware/pharos-link-esp32/README.md)",
        "link": "esp32s3",
    },
}
DEFAULT_BOARD = "mdk_nrf52840"


def board(board_id):
    return BOARDS.get(board_id or DEFAULT_BOARD) or BOARDS[DEFAULT_BOARD]


def compatible():
    out = []
    for bid, b in BOARDS.items():
        m = bundled(bid)
        out.append({"id": bid, "name": b["name"], "chip": b["chip"], "tx_dbm_max": b["tx_dbm_max"],
                    "tested": b["tested"], "flasher": b["flasher"],
                    "firmware": {k: m[k] for k in ("version", "file", "size") if k in m} if m else None})
    return out


class StickError(Exception):
    pass


def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def bundled(board_id=None):
    d = os.path.join(FW_ROOT, board(board_id)["fw_dir"])
    man = os.path.join(d, "manifest.json")
    try:
        with open(man) as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None
    path = os.path.join(d, m.get("file", ""))
    if not os.path.isfile(path):
        return None
    m = dict(m)
    m["path"] = path
    m["size"] = os.path.getsize(path)
    return m


def check_uf2(data, family=None):
    if not data or len(data) % 512:
        raise StickError("UF2-Datei ungueltig (Groesse)")
    n = len(data) // 512
    lo, hi = None, 0
    for i in range(n):
        b = data[i * 512:(i + 1) * 512]
        m0, m1, flags, addr, size, bno, nb, fam = struct.unpack("<8I", b[:32])
        if m0 != UF2_MAGIC0 or m1 != UF2_MAGIC1 or struct.unpack("<I", b[508:512])[0] != UF2_MAGIC_END:
            raise StickError("UF2-Block %d ohne Kennung" % i)
        if bno != i or nb != n:
            raise StickError("UF2-Blocknummern stimmen nicht")
        if family is not None and (flags & 0x2000) and fam != family:
            raise StickError("UF2-Familie %08X passt nicht zum Stick (%08X)" % (fam, family))
        if addr < 0x23000:
            raise StickError("UF2 schreibt unter 0x23000 (MBR/SoftDevice) - abgelehnt")
        lo = addr if lo is None else min(lo, addr)
        hi = max(hi, addr + size)
    return n, lo, hi


def _usb_devices(sys_usb=SYS_USB):
    for d in sorted(glob.glob(os.path.join(sys_usb, "*"))):
        vid, pid = _read(os.path.join(d, "idVendor")).lower(), _read(os.path.join(d, "idProduct")).lower()
        if vid and pid:
            yield d, vid, pid


def _number(path):
    """Device number of a character device as the kernel writes it, ``major:minor``."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return "%d:%d" % (os.major(info.st_rdev), os.minor(info.st_rdev)) if stat.S_ISCHR(info.st_mode) else None


def _node(name):
    """The device file of a serial port.

    A container sees the names of the host in /sys but can have the port under another name, and another port
    under this one.  The device number is the same on both sides.
    """
    path = os.path.join(DEV, name)
    number = _read(os.path.join(SYS_TTY, name, "dev"))
    if not number or _number(path) == number:
        return path
    return next((other for other in sorted(glob.glob(os.path.join(DEV, "*"))) if _number(other) == number), path)


def _tty_of(usbdev):
    for pat in (("*", "tty", "tty*"), ("*", "ttyUSB*")):
        for t in sorted(glob.glob(os.path.join(usbdev, *pat))):
            return _node(os.path.basename(t))
    return None


def _block_of(usbdev, sys_block=SYS_BLOCK):
    real = os.path.realpath(usbdev)
    for b in sorted(glob.glob(os.path.join(sys_block, "sd*"))):
        if os.path.realpath(b).startswith(real + "/"):
            return os.path.join(DEV, os.path.basename(b))
    return None


def _serial_board(vid, pid, prod):
    p = (prod or "").lower()
    for bid, b in BOARDS.items():
        if (vid, pid) in b.get("usb_ids", ()) and any(h in p for h in b.get("product_hints", ())) and \
                not any(x in p.split() for x in b.get("product_exclude", ())):
            return bid
    return None


def probe(tty, baud, boot_s=0.0, lines=(False, False)):
    return query_version(tty, baud=baud, lines=lines, boot_s=boot_s)


def find(sys_usb=SYS_USB, sys_block=SYS_BLOCK, probe_serial=True):
    best = {"state": "none"}
    for d, vid, pid in _usb_devices(sys_usb):
        prod = _read(os.path.join(d, "product"))
        info = {"usb": "%s:%s" % (vid, pid), "product": prod, "manufacturer": _read(os.path.join(d, "manufacturer")),
                "serial": _read(os.path.join(d, "serial"))}
        if (vid, pid) == PHAROS_ID:
            info.update(state="pharos", tty=_tty_of(d), board=DEFAULT_BOARD)
            return info
        sb = _serial_board(vid, pid, prod)
        if sb:
            tty = _tty_of(d)
            info.update(board=sb, tty=tty, flash_without_button=True)
            passed = bool(tty) and os.path.exists(tty)      # a container sees sticks it was not given
            ver = probe(tty, BOARDS[sb]["baud"], BOARDS[sb].get("boot_after_open_s", 0.0), BOARDS[sb]["open_lines"]) \
                if (probe_serial and passed) else None
            if ver and ver.startswith("pharos-radio"):
                info.update(state="pharos", version=ver)
                return info
            info.update(state="foreign" if probe_serial else "serial", board_name=BOARDS[sb]["name"])
            if tty and not passed:
                info["state"] = "no_access"
            if best["state"] in ("none", "foreign", "no_access"):
                best = info
            continue
        if (vid, pid) in BOOTLOADER_IDS:
            info.update(state="bootloader", block=_block_of(d, sys_block), board=BOOTLOADER_IDS[(vid, pid)])
            best = info
        elif best["state"] == "none" and ((vid, pid) in FOREIGN_IDS or any(h in prod.lower() for h in FOREIGN_HINTS)):
            info.update(state="foreign", tty=_tty_of(d))
            best = info
    return best


def open_serial(tty, baud=115200, lines=None, timeout=0.2):
    import serial
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = tty, baud, timeout
    if lines is not None:
        s.dtr, s.rts = bool(lines[0]), bool(lines[1])
    s.open()
    return s


def query_version(tty, timeout=2.0, baud=115200, lines=None, boot_s=0.0):
    import serial
    try:
        with open_serial(tty, baud, lines) as s:
            if boot_s:
                time.sleep(boot_s)
            return ask_version(s, timeout)
    except (OSError, serial.SerialException):
        return None


def ask_version(port, timeout=2.0):
    """What the program on the stick answers to "V", or None."""
    port.reset_input_buffer()
    port.write(b"V\n")
    buf, end = bytearray(), time.monotonic() + timeout
    while time.monotonic() < end:
        buf += port.read(512)
        i = buf.find(b"\xa5\x5b")
        if i >= 0 and len(buf) >= i + 3 and len(buf) >= i + 3 + buf[i + 2]:
            return bytes(buf[i + 3:i + 3 + buf[i + 2]]).decode("utf-8", "replace")
    return None


def _enter_bootloader(tty):
    import serial
    try:
        with serial.Serial(tty, 115200, timeout=0.2) as s:
            s.write(b"B\n")
            s.flush()
    except (OSError, serial.SerialException):
        pass
    time.sleep(0.3)
    try:
        s = serial.Serial(tty, 1200)
        s.close()
    except (OSError, serial.SerialException):
        pass


def _wait(pred, timeout, step=0.25, **kw):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = pred(**kw)
        if r:
            return r
        time.sleep(step)
    return None


def write_uf2(block_dev, data):
    pad = (-len(data)) % 4096
    buf = data + b"\x00" * pad
    fd = os.open(block_dev, os.O_WRONLY | getattr(os, "O_SYNC", 0))
    try:
        os.lseek(fd, WRITE_OFFSET, os.SEEK_SET)
        view = memoryview(buf)
        while view:
            n = os.write(fd, view[:65536])
            view = view[n:]
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def flash(path=None, progress=None, timeout_bootloader=20.0, timeout_app=25.0, finder=find):
    say = progress or (lambda *_: None)
    st0 = finder()
    if st0.get("board") and board(st0["board"])["flasher"] in ("ti_bsl", "gecko"):
        return flash_serial(st0, path=path, progress=progress)
    man = bundled() if path is None else {"path": path, "version": None, "family": None}
    if not man:
        raise StickError("keine Funkstick-Firmware im Paket gefunden (%s)" % FW_DIR)
    with open(man["path"], "rb") as f:
        data = f.read()
    fam = int(str(man.get("family")), 16) if man.get("family") else None
    n, lo, hi = check_uf2(data, fam)
    if man.get("sha256") and hashlib.sha256(data).hexdigest() != man["sha256"]:
        raise StickError("Pruefsumme der mitgelieferten Firmware stimmt nicht")
    st = finder()
    if st["state"] == "none":
        raise StickError("kein Funkstick gefunden")
    if in_container():                             # the drive of the bootloader appears on the host only
        raise StickError("Dieser Stick laesst sich nicht aus dem Container flashen: am Host in den Bootloader "
                         "bringen und %s auf das Laufwerk UF2BOOT kopieren" % os.path.basename(man["path"]))
    if st["state"] == "foreign":
        raise StickError("Stick hat fremde Firmware: Knopf gedrueckt halten, Stick einstecken, dann erneut flashen")
    if st["state"] == "pharos":
        say("bootloader")
        if not st.get("tty"):
            raise StickError("Funkstick ohne seriellen Port")
        _enter_bootloader(st["tty"])
        st = _wait(lambda: (lambda s: s if s["state"] == "bootloader" and s.get("block") else None)(finder()),
                   timeout_bootloader)
        if not st:
            raise StickError("Bootloader meldet sich nicht (Knopf beim Einstecken gedrueckt halten)")
    if not st.get("block"):
        st = _wait(lambda: (lambda s: s if s.get("block") else None)(finder()), 10.0) or st
        if not st.get("block"):
            raise StickError("Bootloader-Laufwerk nicht gefunden")
    _wait(lambda: os.access(st["block"], os.W_OK), 8.0)
    if not os.access(st["block"], os.W_OK):
        raise StickError("keine Schreibrechte auf %s (udev-Regel 99-pharos-radio.rules fehlt?)" % st["block"])
    say("writing")
    write_uf2(st["block"], data)
    say("restart")
    ok = _wait(lambda: (lambda s: s if s["state"] == "pharos" and s.get("tty") and os.path.exists(s["tty"])
                        else None)(finder()), timeout_app)
    if not ok:
        raise StickError("Stick startet nach dem Flashen nicht mit der Pharos-Firmware")
    time.sleep(0.5)
    ver = query_version(ok["tty"])
    return {"ok": True, "blocks": n, "range": "%05X-%05X" % (lo, hi), "version": ver, "tty": ok["tty"],
            "expected": man.get("version")}


def flash_serial(st, path=None, progress=None, timeout_app=15.0, opener=None, starter=None):
    """``opener`` gives the port of a stick that is not on USB, ``starter`` starts its radio chip again."""
    from . import gecko, tibsl
    b = board(st.get("board"))
    man = bundled(st.get("board")) if path is None else {"path": path, "version": None}
    if not man:
        raise StickError("keine Firmware fuer %s im Paket (%s)" % (b["name"], b["fw_dir"]))
    with open(man["path"], "rb") as f:
        data = f.read()
    if man.get("sha256") and hashlib.sha256(data).hexdigest() != man["sha256"]:
        raise StickError("Pruefsumme der mitgelieferten Firmware stimmt nicht")
    if not st.get("tty"):
        raise StickError("Funkstick ohne seriellen Port")
    try:
        more = {} if opener is None else {"opener": opener}
        if b["flasher"] == "gecko":
            r = gecko.open_and_flash(st["tty"], data, b, progress=progress, **more)
        else:
            r = tibsl.open_and_flash(st["tty"], data, b, progress=progress, starter=starter, **more)
    except (gecko.GeckoError, tibsl.BslError) as e:
        raise StickError(str(e))
    time.sleep(1.0)

    def version():
        if opener is None:
            return query_version(st["tty"], baud=b["baud"], lines=b.get("open_lines"), boot_s=b.get("boot_after_open_s", 0.0))
        try:
            with opener(st["tty"]) as port:
                return ask_version(port)
        except OSError:
            return None
    ver = _wait(version, timeout_app, step=1.0)
    if not ver or not ver.startswith("pharos-radio"):
        raise StickError("Stick startet nach dem Flashen nicht mit der Pharos-Firmware")
    return dict(r, version=ver, tty=st["tty"], board=st.get("board"), expected=man.get("version"))


def status(with_version=True, finder=find):
    st = finder(probe_serial=with_version)
    st["compatible"] = compatible()
    if st.get("board"):
        b = board(st["board"])
        st.update(board_name=b["name"], board_tested=b["tested"], tx_dbm_max=b["tx_dbm_max"])
    man = bundled(st.get("board"))
    st["bundled"] = {k: man[k] for k in ("version", "file", "size") if k in man} if man else None
    if st["state"] == "pharos" and with_version and st.get("tty") and not st.get("version") and not st.get("network"):
        b = board(st.get("board"))
        st["version"] = query_version(st["tty"], baud=b["baud"], lines=b.get("open_lines"),
                                      boot_s=b.get("boot_after_open_s", 0.0))
    return st
