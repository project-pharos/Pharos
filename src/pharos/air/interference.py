"""Is something else using the radio channel?  Counts damaged frames and compares with the Wi-Fi networks nearby."""
import collections
import os
import re
import shutil
import subprocess
import threading
import time

STRONG_DBM = -75
MIN_LEN = 16
WINDOW_S = 600
BUCKET_S = 60
MIN_FRAMES = 100
STRONG_MIN_FAIL = 20
STRONG_FAIL_SHARE = 0.6
CRC_RATE_MIN = 0.3
HIGH_CRC_RATE = 0.5

WIFI_EDGE_MARGIN_MHZ = 5
WIFI_MAX_AGE_MS = 600000


def channel_mhz(channel):
    return 2405 + 5 * (int(channel) - 11)


def wifi_channel(mhz):
    mhz = int(round(mhz))
    if mhz == 2484:
        return 14
    if 2412 <= mhz <= 2472 and (mhz - 2407) % 5 == 0:
        return (mhz - 2407) // 5
    return None


def wifi_band(mhz, secondary=None):
    if secondary == "above":
        return mhz - 10, mhz + 30
    if secondary == "below":
        return mhz - 30, mhz + 10
    return mhz - 10, mhz + 10


def overlap_state(band, ch_mhz):
    lo, hi = band
    if lo - 1 <= ch_mhz <= hi + 1:
        return "ueberlappt"
    if lo - 1 - WIFI_EDGE_MARGIN_MHZ <= ch_mhz <= hi + 1 + WIFI_EDGE_MARGIN_MHZ:
        return "angrenzend"
    return "frei"


def recommend_wifi_channels(channel):
    f = channel_mhz(channel)
    return [c for c in (1, 6, 11, 13) if overlap_state(wifi_band(2407 + 5 * c), f) == "frei"]


class InterferenceMonitor:

    def __init__(self, window_s=WINDOW_S, bucket_s=BUCKET_S, clock=time.time):
        self.window_s, self.bucket_s, self.clock = window_s, bucket_s, clock
        self._b = collections.deque()
        self._lock = threading.Lock()

    def add(self, rssi, crc_ok, length, now=None):
        if length is None or length < MIN_LEN or rssi is None:
            return
        now = self.clock() if now is None else now
        k = int(now // self.bucket_s)
        lvl = int(rssi) // 10 * 10
        strong = rssi >= STRONG_DBM
        with self._lock:
            if not self._b or self._b[-1][0] != k:
                self._b.append([k, {"n": 0, "fail": 0, "s_ok": 0, "s_fail": 0, "lv": {}}])
                self._trim(now)
            c = self._b[-1][1]
            c["n"] += 1
            if not crc_ok:
                c["fail"] += 1
            if strong:
                c["s_ok" if crc_ok else "s_fail"] += 1
            lv = c["lv"].setdefault(lvl, [0, 0])
            lv[0 if crc_ok else 1] += 1

    def _trim(self, now):
        lim = int((now - self.window_s) // self.bucket_s)
        while self._b and self._b[0][0] <= lim:
            self._b.popleft()

    def summary(self, now=None):
        now = self.clock() if now is None else now
        n = fail = s_ok = s_fail = 0
        lv = {}
        with self._lock:
            self._trim(now)
            for _, c in self._b:
                n += c["n"]
                fail += c["fail"]
                s_ok += c["s_ok"]
                s_fail += c["s_fail"]
                for k, (o, f) in c["lv"].items():
                    a = lv.setdefault(k, [0, 0])
                    a[0] += o
                    a[1] += f
        rate = fail / n if n else None
        strong = s_ok + s_fail
        if n < MIN_FRAMES:
            verdict = "wenig_daten"
        elif s_fail >= STRONG_MIN_FAIL and s_fail >= STRONG_FAIL_SHARE * strong and rate >= CRC_RATE_MIN:
            verdict = "stoerer"
        elif rate >= HIGH_CRC_RATE:
            verdict = "hohe_fehlerquote"
        else:
            verdict = "ok"
        return {"window_s": self.window_s, "frames": n, "crc_fail": fail,
                "crc_rate": None if rate is None else round(rate, 3),
                "strong_dbm": STRONG_DBM, "strong_ok": s_ok, "strong_fail": s_fail,
                "by_level": {str(k): {"ok": o, "fail": f, "rate": round(f / (o + f), 3)}
                             for k, (o, f) in sorted(lv.items())},
                "verdict": verdict}


def wifi_interfaces(sysfs="/sys/class/net"):
    try:
        return sorted(n for n in os.listdir(sysfs) if os.path.isdir(os.path.join(sysfs, n, "wireless")))
    except OSError:
        return []


_BSS = re.compile(r"^BSS ([0-9a-f:]{17})", re.I)


def parse_iw_scan(text):
    out, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        m = _BSS.match(line)
        if m:
            cur = {"bssid": m.group(1).lower(), "ssid": "", "mhz": None, "dbm": None, "secondary": None, "age_ms": None}
            out.append(cur)
            continue
        if cur is None:
            continue
        if line.startswith("freq:"):
            try:
                cur["mhz"] = float(line.split(":", 1)[1])
            except ValueError:
                pass
        elif line.startswith("signal:"):
            m = re.search(r"(-?\d+(?:\.\d+)?)", line)
            if m:
                cur["dbm"] = float(m.group(1))
        elif line.startswith("SSID:"):
            cur["ssid"] = line[5:].strip()
        elif line.startswith("last seen:"):
            m = re.search(r"(\d+)\s*ms", line)
            if m:
                cur["age_ms"] = int(m.group(1))
        elif "secondary channel offset:" in line:
            v = line.split(":", 1)[1].strip().lower()
            cur["secondary"] = v if v in ("above", "below") else None
    return [b for b in out if b["mhz"] is not None]


def parse_nmcli(text):
    out = []
    for line in text.splitlines():
        parts = [x.replace("\\:", ":") for x in re.split(r"(?<!\\):", line)]
        if len(parts) < 4:
            continue
        m = re.search(r"(\d+)", parts[2])
        if not m:
            continue
        try:
            sig = int(parts[3])
        except ValueError:
            sig = None
        out.append({"bssid": parts[1].lower(), "ssid": parts[0], "mhz": float(m.group(1)),
                    "dbm": None if sig is None else sig / 2 - 100, "secondary": None, "age_ms": None})
    return out


def _run(cmd, runner, timeout=8):
    r = runner(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout or ""


def wifi_scan(channel, runner=subprocess.run, interfaces=None, which=shutil.which):
    f = channel_mhz(channel)
    res = {"ok": False, "source": None, "channel": int(channel), "mesh_mhz": f, "aps": [], "overlap": 0,
           "adjacent": 0, "recommend": recommend_wifi_channels(channel), "stale": False, "error": None}
    aps = None
    if which("nmcli"):
        try:
            rc, txt = _run(["nmcli", "-t", "-f", "SSID,BSSID,FREQ,SIGNAL", "dev", "wifi", "list", "--rescan", "auto"],
                           runner, timeout=20)
            if rc == 0:
                aps, res["source"] = parse_nmcli(txt), "nmcli"
        except (OSError, subprocess.SubprocessError) as e:
            res["error"] = "nmcli: %s" % e
    if aps is None:
        for ifc in (wifi_interfaces() if interfaces is None else interfaces):
            try:
                rc, txt = _run(["iw", "dev", ifc, "scan", "dump"], runner)
            except (OSError, subprocess.SubprocessError) as e:
                res["error"] = res["error"] or "iw: %s" % e
                break
            if rc == 0:
                aps = (aps or []) + parse_iw_scan(txt)
                res["source"] = "iw"
    if aps is None:
        res["error"] = res["error"] or "keine WLAN-Liste (kein WLAN-Geraet oder weder nmcli noch iw)"
        return res
    seen = {}
    for a in aps:
        if not (2400 <= a["mhz"] <= 2500):
            continue
        if a["age_ms"] is not None and a["age_ms"] > WIFI_MAX_AGE_MS:
            continue
        st = overlap_state(wifi_band(a["mhz"], a["secondary"]), f)
        e = {"ssid": a["ssid"], "bssid": a["bssid"], "mhz": int(round(a["mhz"])), "channel": wifi_channel(a["mhz"]),
             "dbm": a["dbm"], "width": 40 if a["secondary"] else 20, "state": st}
        old = seen.get(e["bssid"])
        if old is None or (e["dbm"] or -999) > (old["dbm"] or -999):
            seen[e["bssid"]] = e
    order = {"ueberlappt": 0, "angrenzend": 1, "frei": 2}
    res["aps"] = sorted(seen.values(), key=lambda x: (order[x["state"]], -(x["dbm"] if x["dbm"] is not None else -999)))
    res["overlap"] = sum(1 for x in res["aps"] if x["state"] == "ueberlappt")
    res["adjacent"] = sum(1 for x in res["aps"] if x["state"] == "angrenzend")
    res["stale"] = res["source"] == "iw" and not res["aps"]
    res["ok"] = True
    return res


_CACHE = {"t": 0.0, "channel": None, "res": None}
_CACHE_LOCK = threading.Lock()
CACHE_S = 120


def wifi_scan_cached(channel, now=None, **kw):
    now = time.time() if now is None else now
    with _CACHE_LOCK:
        if _CACHE["res"] is not None and _CACHE["channel"] == channel and now - _CACHE["t"] < CACHE_S:
            return _CACHE["res"]
    res = wifi_scan(channel, **kw)
    with _CACHE_LOCK:
        _CACHE.update(t=now, channel=channel, res=res)
    return res
