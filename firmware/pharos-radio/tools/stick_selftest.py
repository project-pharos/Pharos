#!/usr/bin/env python3
import argparse
import struct
import sys
import time

import serial

TX_CHANNEL = 26
TX_DBM = -20
TX_PAN = 0xBEEF
RX_CHANNEL = 22
KNOWN = {0x5A, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F}
RESULT = {0: "gesendet", 1: "zu spaet", 2: "Kanal belegt", 3: "verworfen", 4: "Warteschlange voll", 5: "gesperrt"}

failures = []


def check(cond, text):
    print(("  OK    " if cond else "  FEHLER ") + text)
    if not cond:
        failures.append(text)
    return cond


class Stick:
    def __init__(self, tty):
        self.tty = tty
        self.open()

    def open(self):
        self.s = serial.Serial(self.tty, 115200, timeout=0.003)
        self.buf = bytearray()
        time.sleep(0.2)
        self.s.reset_input_buffer()

    def close(self):
        self.s.close()

    def line(self, txt):
        self.s.write(txt.encode() + b"\n")

    def rec(self, typ, data=b""):
        self.s.write(bytes([0xA5, typ, len(data)]) + bytes(data))

    def records(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.buf += self.s.read(4096)
            while True:
                i = self.buf.find(0xA5)
                if i < 0:
                    self.buf.clear()
                    break
                if i:
                    del self.buf[:i]
                if len(self.buf) < 3:
                    break
                if self.buf[1] not in KNOWN:
                    del self.buf[:1]
                    continue
                n = self.buf[2]
                if len(self.buf) < 3 + n:
                    break
                typ, d = self.buf[1], bytes(self.buf[3:3 + n])
                del self.buf[:3 + n]
                yield typ, d, time.monotonic()

    def wait(self, pred, seconds):
        for typ, d, t in self.records(seconds):
            if pred(typ, d):
                return typ, d, t
        return None

    def text(self, seconds=1.0):
        r = self.wait(lambda t, d: t == 0x5B and not d.startswith(b"D rx="), seconds)
        return r[1].decode("utf-8", "replace") if r else None

    def cmd(self, txt, seconds=1.0):
        self.line(txt)
        return self.text(seconds)

    def bincmd(self, typ, data, seconds=1.0):
        self.rec(typ, data)
        return self.text(seconds)

    def diag(self):
        t = self.cmd("D")
        out = {"raw": t}
        if t:
            for tok in t.split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    out[k] = v
        return out

    def hslot(self):
        return int(self.diag()["h"])


def mac_info(p):
    if len(p) < 3:
        return None
    fc = p[0] | p[1] << 8
    dm, sm = (fc >> 10) & 3, (fc >> 14) & 3
    if dm == 1 or sm == 1:
        return None
    o, m = 3, {"fc": fc, "secured": bool(fc & 8), "dst": None}
    try:
        if dm:
            m["dst_pan"] = struct.unpack_from("<H", p, o)[0]
            o += 2
            m["dst"] = int.from_bytes(p[o:o + (8 if dm == 3 else 2)], "little")
            o += 8 if dm == 3 else 2
        if sm:
            if not (fc & 0x40 and dm):
                o += 2
            o += 8 if sm == 3 else 2
    except struct.error:
        return None
    if o > len(p):
        return None
    m["hdr"] = o
    if dm == 3:
        m["ziel"], m["quelle"] = m["dst"] >> 48, (m["dst"] >> 32) & 0xFFFF
    return m


def is_beacon(p):
    m = mac_info(p[:-2])
    return m is not None and m.get("ziel") == 0xFFF1, m


def test_frame(seq, text):
    fc = 0x0001 | (2 << 10) | (2 << 14) | 0x40
    return struct.pack("<HBHHH", fc, seq & 0xFF, TX_PAN, 0xFFFF, 0x7068) + text.encode()


def legacy_beacon(sk=0, flags_a=0x10, flags_d=0):
    b = bytearray(0x42)
    b[0:2] = b"\x00\x03"
    b[0x14] = flags_a
    struct.pack_into(">I", b, 0x1C, sk)
    b[0x20] = flags_d
    fc = 0x0001 | (3 << 10) | (3 << 14) | 0x40
    return struct.pack("<HBH", fc, 1, TX_PAN) + (0xFFF1 << 48).to_bytes(8, "little") + bytes(8) + bytes(b)


def p61(hs, ident, flags, psdu):
    return struct.pack("<IBB", hs & 0xFFFFFFFF, ident, flags) + bytes(psdu)


def results(st, seconds, want=None):
    out = {}
    for typ, d, t in st.records(seconds):
        if typ == 0x5E:
            out[d[0]] = (d[1], struct.unpack_from("<I", d, 2)[0], t)
            if want is not None and len(out) >= want:
                break
    return out


def test_version(st):
    print("Version")
    v = st.cmd("V")
    check(bool(v) and v.startswith("pharos-radio"), "Version: %r" % v)
    return v


def test_v1(st, seconds):
    print("V1-Empfang (Kanal %d, %d s)" % (RX_CHANNEL, seconds))
    check(st.cmd("C%d" % RX_CHANNEL) == "OK C%d" % RX_CHANNEL, "Kanal %d" % RX_CHANNEL)
    n5a = n5c = nbad = 0
    stat = None
    for typ, d, _ in st.records(seconds):
        if typ == 0x5A:
            n5a += 1
            if len(d) < 7 + 3 or d[6] != RX_CHANNEL:
                nbad += 1
        elif typ == 0x5C:
            n5c += 1
            stat = struct.unpack_from("<IIIIB", d)
        elif typ in (0x5D, 0x5F):
            nbad += 1
    check(n5a > 0, "%d Rahmen 0x5A (%.1f/s)" % (n5a, n5a / seconds))
    check(n5c >= seconds - 1, "%d Status 0x5C, letzter: t_us=%s ok=%s crc_fehler=%s ueberlauf=%s" %
          ((n5c,) + (stat[:4] if stat else (None,) * 4)))
    check(nbad == 0, "keine V2-/falschen Datensaetze im V1-Betrieb (%d)" % nbad)
    if stat:
        check(stat[3] == 0, "kein Ring-Ueberlauf")


def collect_v2(st, seconds):
    frames, stats = [], []
    for typ, d, t in st.records(seconds):
        if typ == 0x5D:
            hs, su, rssi, crc, ch = struct.unpack_from("<IHbBB", d)
            frames.append({"h": hs, "us": su, "rssi": rssi, "crc": crc, "ch": ch, "p": d[9:], "t": t})
        elif typ == 0x5F:
            stats.append(struct.unpack_from("<IIIIIBBBbH", d))
    return frames, stats


def beacon_blocks(frames):
    by = {}
    for f in frames:
        if not f["crc"]:
            continue
        ok, m = is_beacon(f["p"])
        if ok:
            by.setdefault(m["quelle"], []).append(f)
    blocks = {}
    for q, fl in by.items():
        bl = []
        for f in fl:
            if bl and 0 <= abs_us(f) - abs_us(bl[-1][-1]) <= 20000:
                bl[-1].append(f)
            else:
                bl.append([f])
        blocks[q] = bl
    return blocks


def abs_us(f):
    return f["h"] * 5000 + f["us"]


def test_v2(st, seconds):
    print("V2-Empfang mit Zeitschlitz-Zaehler (%d s je Phase)" % seconds)
    check(st.cmd("L2") == "OK L2", "L2")
    frames, stats = collect_v2(st, seconds)
    check(len(frames) > 0, "%d Rahmen 0x5D" % len(frames))
    check(len(stats) >= seconds - 1, "%d Status 0x5F" % len(stats))
    if stats:
        s = stats[-1]
        print("        letzter 0x5F: t_us=%d hslot=%d ok=%d crc=%d ueberlauf=%d kanal=%d frei=%d warteschlange=%d "
              "dbm=%d sfd_offset=%d" % s)
        check(s[6] == 0, "Senden nach Start gesperrt (tx_frei=0)")
        if len(stats) >= 3:
            dh = (stats[-1][1] - stats[0][1]) / ((stats[-1][0] - stats[0][0]) / 1e6)
            check(abs(dh - 200) < 1, "Zaehler laeuft mit %.2f Slots/s (soll 200)" % dh)
    check(all(0 <= f["us"] < 5000 for f in frames), "slot_us immer 0..4999")
    blocks = beacon_blocks(frames)
    if not blocks:
        check(False, "keine Beacons gehoert")
        return None
    q, bl = max(blocks.items(), key=lambda kv: sum(len(b) for b in kv[1]))
    print("        Beacon-Absender (Absender-Adresse: Bloecke): " +
          ", ".join("%d: %d" % (k, len(v)) for k, v in sorted(blocks.items())))
    print("        meistgehoerter Absender %d, erste Bloecke (hslot, slot_us):" % q)
    for b in bl[:4]:
        print("          " + " ".join("%d/%d" % (f["h"], f["us"]) for f in b))
    first = bl[-1][0]
    drift = 0.0
    if len(bl) >= 2:
        dt = abs_us(bl[-1][0]) - abs_us(bl[0][0])
        k = round(dt / 4e6)
        drift = (dt - k * 4e6) / k
        print("        Gangunterschied altes Gateway <-> Stick vor dem Abgleich: %+.0f us je Block = %+.1f ppm"
              % (drift, drift / 4.0))
    d = first["us"] - 1000
    if d > 2500:
        d -= 5000
    if d < -2500:
        d += 5000
    check(st.bincmd(0x65, struct.pack("<h", d)) == "OK PH%d" % d, "Phase um %d us verschoben" % d)
    frames, _ = collect_v2(st, seconds)
    bl = beacon_blocks(frames).get(q, [])
    if bl:
        print("        nach Phasenabgleich: " + " ".join("%d/%d" % (f["h"], f["us"]) for f in bl[0]))
        k = round((abs_us(bl[0][0]) + d - abs_us(first)) / 4e6)
        pred = (first["us"] + drift * k - d) % 5000
        err = abs((bl[0][0]["us"] - pred + 2500) % 5000 - 2500)
        check(err < 30, "Phasenverschiebung wirkt: slot_us %d, erwartet %.0f (Gang %+.0f us/Block eingerechnet)" %
              (bl[0][0]["us"], pred, drift))
        now = st.hslot()
        v = (now - bl[0][0]["h"] % 800) & 0xFFFFFFFF
        check(st.bincmd(0x62, struct.pack("<I", v)) == "OK H%d" % v, "Zaehler gesetzt auf %d" % v)
    frames, _ = collect_v2(st, seconds)
    blocks = beacon_blocks(frames)
    bl = blocks.get(q, [])
    check(len(bl) >= 2, "%d Beacon-Bloecke von %d nach dem Abgleich" % (len(bl), q))
    for b in bl[:6]:
        print("          " + " ".join("%d/%d (mod800=%d)" % (f["h"], f["us"], f["h"] % 800) for f in b))
    full = [b for b in bl if len(b) == 3]
    check(len(full) >= 1, "%d Bloecke mit 3 Beacons in aufeinanderfolgenden Slots" % len(full))
    if full:
        spread = max(max(f["us"] for f in b) - min(f["us"] for f in b) for b in full)
        check(spread <= 12, "slot_us innerhalb eines Blocks konstant (max. Spanne %d us; Muster des altes Gateway: %s)" %
              (spread, " ".join("%+d" % (f["us"] - full[0][0]["us"]) for f in full[0])))
        cons = all(b[1]["h"] == b[0]["h"] + 1 and b[2]["h"] == b[0]["h"] + 2 for b in full)
        check(cons, "3 Beacons in hslot n, n+1, n+2")
    starts = [b[0]["h"] for b in bl if len(b) >= 1]
    if len(starts) >= 2:
        diffs = [b - a for a, b in zip(starts, starts[1:])]
        check(all(x % 800 == 0 for x in diffs), "Blockabstand Vielfaches von 800 Slots: %s" % diffs)
        mods = sorted({s % 800 for s in starts})
        print("        Blockbeginn mod 800: %s" % mods)
        us0 = [(b[0]["h"], b[0]["us"]) for b in bl]
        if len(us0) >= 2 and us0[-1][0] != us0[0][0]:
            ppm = (us0[-1][1] - us0[0][1]) / ((us0[-1][0] - us0[0][0]) * 5000.0) * 1e6
            print("        Gangunterschied altes Gateway <-> Stick: %+.1f ppm (slot_us %d -> %d); der Host gleicht ihn mit 0x65 nach"
                  % (ppm, us0[0][1], us0[-1][1]))
    dg = st.diag()
    print("        Diagnose: %s" % dg["raw"])
    pr = dg.get("per", "0..0").split("..")
    check(pr[0] == "5000" and pr[1] == "5000", "Slotperiode gemessen %s us (TIMER0)" % dg.get("per"))
    return q


def test_lock(st):
    print("Sendesperre (ohne Freigabe, Kanal %d, nichts wird gesendet)" % RX_CHANNEL)
    h = st.hslot()
    st.rec(0x61, p61(h + 1000, 77, 0, test_frame(0, "LOCKTEST")))
    r = results(st, 1.0, 1)
    check(r.get(77, (None,))[0] == 5, "0x61 ohne 0x60 -> Ergebnis %s (soll 5)" % (r.get(77, (None,))[0],))
    check(st.bincmd(0x60, b"PHTY\x01") == "ERR 0x60 ohne Kennung", "0x60 mit falscher Kennung abgelehnt")
    st.rec(0x61, p61(h + 1000, 78, 0, test_frame(0, "LOCKTEST")))
    r = results(st, 1.0, 1)
    check(r.get(78, (None,))[0] == 5, "danach weiter gesperrt (Ergebnis %s)" % (r.get(78, (None,))[0],))


def test_power(st):
    print("Sendeleistung (0x63, Rundung)")
    for want, got in ((-30, -40), (-18, -20), (-20, -20), (1, 0), (-1, 0), (3, 3), (10, 8), (-100, -40), (0, 0)):
        r = st.bincmd(0x63, struct.pack("<b", want))
        check(r == "OK P%d" % got, "%+d dBm -> %s (soll %+d)" % (want, r, got))


def test_tx(st):
    print("Sendetest NUR auf Kanal %d, %d dBm, PAN 0x%04X, Ziel 0xFFFF" % (TX_CHANNEL, TX_DBM, TX_PAN))
    assert TX_CHANNEL == 26
    if not check(st.cmd("C%d" % TX_CHANNEL) == "OK C%d" % TX_CHANNEL, "Kanal %d" % TX_CHANNEL):
        return
    if not check(st.bincmd(0x63, struct.pack("<b", TX_DBM)) == "OK P%d" % TX_DBM, "Sendeleistung %d dBm" % TX_DBM):
        return
    check(st.bincmd(0x60, b"PHTX\x01") == "OK TX frei", "Freigabe 0x60")
    h = st.hslot()
    plan = {}
    base = h + 100
    for k in range(3):
        plan[1 + k] = (base + k, 0)
    plan[4] = (base + 10, 0)
    plan[5] = (base + 10, 0)
    plan[6] = (base + 20, 1)
    plan[7] = (base + 21, 1)
    for k in range(20):
        plan[10 + k] = (base + 30 + 3 * k, 0)
    t_plan = time.monotonic()
    for ident, (hs, fl) in plan.items():
        st.rec(0x61, p61(hs, ident, fl, test_frame(ident, "PHAROS-TX-TEST %d" % ident)))
    st.rec(0x61, p61(h - 10, 99, 0, test_frame(99, "PHAROS-TX-TEST spaet")))
    r = results(st, 2.5, len(plan) + 1)
    check(r.get(99, (None,))[0] == 1, "Rahmen fuer vergangenen Slot -> Ergebnis %s (soll 1)" % (r.get(99, (None,))[0],))
    bad = {i: r.get(i, (None,))[0] for i in plan if r.get(i, (None,))[0] not in ((0, 2) if plan[i][1] else (0,))}
    check(not bad, "%d eingeplante Rahmen gesendet (Ergebnis 0)%s" %
          (sum(1 for i in plan if r.get(i, (None,))[0] == 0), (" -- abweichend: %s" % bad) if bad else ""))
    check(all(r[i][1] == plan[i][0] for i in plan if i in r), "Ergebnis meldet den geplanten hslot")
    if 1 in r and 3 in r:
        dt = (r[3][2] - r[1][2]) * 1000
        print("        Ergebnisse 1..3 kamen im Abstand %.1f ms an (USB-Takt, nur grob)" % dt)
    if 10 in r and 29 in r:
        dt = (r[29][2] - r[10][2]) * 1000
        check(abs(dt - 19 * 3 * 5.0) < 15, "Ergebnis 10 -> 29: %.1f ms (soll %.0f ms)" % (dt, 19 * 15.0))
    dg = st.diag()
    print("        Diagnose: %s" % dg["raw"])
    sfd = dg.get("sfd")
    check(sfd is not None and 150 <= int(sfd) <= 300, "Abstand Slotgrenze -> SFD %s us" % sfd)
    raw = dg["raw"]
    try:
        mm = raw.split("sfd=")[1].split()[1].strip("()").split("..")
        check(int(mm[1]) - int(mm[0]) <= 1, "Jitter des Sendezeitpunkts (TIMER1-Erfassung): %s..%s us" % tuple(mm))
        cc = raw.split("cca=")[1].split()
        print("        mit CCA: letzter %s, Bereich %s us" % (cc[0], cc[1]))
    except (IndexError, ValueError):
        check(False, "Diagnose nicht lesbar")
    st.line("L2")
    s = st.wait(lambda t, d: t == 0x5F, 2.5)
    if check(s is not None, "Status 0x5F"):
        v = struct.unpack_from("<IIIIIBBBbH", s[1])
        check(v[5] == TX_CHANNEL and v[6] == 1 and v[8] == TX_DBM,
              "0x5F: kanal=%d frei=%d warteschlange=%d dbm=%d sfd_offset=%d" % v[5:])
    h = st.hslot()
    far = h + 200000
    for k in range(33):
        st.rec(0x61, p61(far + k, 100 + k, 0, test_frame(k, "PHAROS-TX-TEST voll")))
    r = results(st, 1.0, 1)
    check(r.get(132, (None,))[0] == 4, "33. Rahmen -> Ergebnis %s (soll 4)" % (r.get(132, (None,))[0],))
    st.rec(0x64)
    r = results(st, 1.5, 32)
    check(sum(1 for k in range(32) if r.get(100 + k, (None,))[0] == 3) == 32, "0x64 leert: 32 x Ergebnis 3")
    cases = {140: legacy_beacon(sk=0xBABE), 141: legacy_beacon(flags_d=0x20), 142: legacy_beacon(flags_a=0x00)}
    for ident, f in cases.items():
        st.rec(0x61, p61(far, ident, 0, f))
    r = results(st, 1.0, 3)
    st.rec(0x64)
    results(st, 0.5)
    for ident, name in ((140, "Sonderkommando 0xBABE"), (141, "Flags D Bit 5"), (142, "Flags A Bit 4 = 0")):
        check(r.get(ident, (None,))[0] == 3, "Beacon mit %s sofort verworfen (Ergebnis %s)" %
              (name, r.get(ident, (None,))[0]))
    st.rec(0x61, p61(far, 150, 0, test_frame(150, "PHAROS-TX-TEST setzen")))
    st.rec(0x62, struct.pack("<I", 5000000))
    r = results(st, 1.0, 1)
    check(r.get(150, (None,))[0] == 3, "0x62: eingeplanter Rahmen verfallen (Ergebnis %s)" % (r.get(150, (None,))[0],))
    check(abs(st.hslot() - 5000000) < 400, "Zaehler steht nach 0x62 bei ~5000000")
    check(st.bincmd(0x60, b"PHTX\x00") == "OK TX gesperrt", "Sperre 0x60 0")
    h = st.hslot()
    st.rec(0x61, p61(h + 100, 160, 0, test_frame(160, "PHAROS-TX-TEST gesperrt")))
    r = results(st, 1.0, 1)
    check(r.get(160, (None,))[0] == 5, "nach Sperre -> Ergebnis %s (soll 5)" % (r.get(160, (None,))[0],))
    st.bincmd(0x60, b"PHTX\x01")
    st.close()
    time.sleep(0.5)
    st.open()
    h = st.hslot()
    st.rec(0x61, p61(h + 100, 161, 0, test_frame(161, "PHAROS-TX-TEST dtr")))
    r = results(st, 1.0, 1)
    st.rec(0x64)
    results(st, 0.3)
    check(r.get(161, (None,))[0] == 5, "nach Schliessen/Oeffnen des Ports gesperrt (Ergebnis %s)" % (r.get(161, (None,))[0],))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tty", nargs="?", default="/dev/pharos-radio")
    ap.add_argument("--tx-test", action="store_true", help="auch senden (nur Kanal 26, -20 dBm)")
    ap.add_argument("--listen", type=int, default=12, help="Sekunden je Empfangsphase (Standard 12)")
    a = ap.parse_args()
    st = Stick(a.tty)
    try:
        test_version(st)
        st.cmd("L1")
        test_v1(st, a.listen)
        test_v2(st, max(a.listen, 13))
        test_lock(st)
        test_power(st)
        if a.tx_test:
            test_tx(st)
            print("Empfang nach dem Senden wieder auf Kanal %d" % RX_CHANNEL)
            st.cmd("L1")
            test_v1(st, 5)
    finally:
        try:
            st.bincmd(0x60, b"PHTX\x00", 0.5)
            st.rec(0x64)
            st.bincmd(0x63, b"\x00", 0.5)
            st.cmd("C%d" % RX_CHANNEL, 0.5)
            st.cmd("L1", 0.5)
            st.close()
        except Exception:  # noqa: BLE001
            pass
    print("\n%s (%d Fehler)" % ("BESTANDEN" if not failures else "NICHT BESTANDEN", len(failures)))
    for f in failures:
        print("  - " + f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
