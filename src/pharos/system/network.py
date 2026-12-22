"""Network, Wi-Fi, clock and SSH of the computer Pharos runs on (NetworkManager, timedatectl)."""
import shutil
import subprocess


RUNNER = None
HAVE = None


def _have(tool: str) -> bool:
    if HAVE is not None:
        return HAVE(tool)
    return shutil.which(tool) is not None


def _run(argv, timeout=15):
    if RUNNER is not None:
        return RUNNER(list(argv), timeout)
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def _nmcli_split(line: str):
    out, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1]); i += 2; continue
        if c == ":":
            out.append("".join(cur)); cur = []; i += 1; continue
        cur.append(c); i += 1
    out.append("".join(cur))
    return out


def parse_wifi_list(raw: str):
    best = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        f = _nmcli_split(line)
        f += [""] * (4 - len(f))
        ssid, sig, sec, inuse = f[0], f[1], f[2], f[3]
        if not ssid:
            continue
        try:
            sigv = int(sig)
        except ValueError:
            sigv = 0
        entry = {"ssid": ssid, "signal": sigv,
                 "security": sec or "--", "in_use": inuse.strip() == "*"}
        if ssid not in best or sigv > best[ssid]["signal"] or entry["in_use"]:
            best[ssid] = entry
    return sorted(best.values(), key=lambda e: (-e["in_use"], -e["signal"], e["ssid"]))


def parse_conn_status(raw: str):
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        f = _nmcli_split(line)
        f += [""] * (4 - len(f))
        out.append({"device": f[0], "type": f[1],
                    "state": f[2], "connection": f[3]})
    return out


def build_wifi_connect_cmd(ssid: str, psk: str = None):
    if not ssid:
        raise ValueError("SSID darf nicht leer sein")
    cmd = ["nmcli", "device", "wifi", "connect", ssid]
    if psk:
        cmd += ["password", psk]
    return cmd


def network_status():
    if not _have("nmcli"):
        return {"available": False, "reason": "nmcli not installed",
                "devices": [], "wifi": []}
    out = {"available": True, "devices": [], "wifi": []}
    try:
        rc, so, _ = _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION",
                          "dev", "status"])
        if rc == 0:
            out["devices"] = parse_conn_status(so)
    except Exception as e:
        out["devices_error"] = str(e)
    return out


def wifi_scan():
    if not _have("nmcli"):
        return {"available": False, "reason": "nmcli not installed", "networks": []}
    try:
        _run(["nmcli", "dev", "wifi", "rescan"], timeout=20)
    except Exception:
        pass
    rc, so, se = _run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY,IN-USE",
                       "dev", "wifi", "list"], timeout=20)
    if rc != 0:
        return {"available": True, "networks": [], "error": se.strip()}
    return {"available": True, "networks": parse_wifi_list(so)}


def wifi_connect(ssid: str, psk: str = None):
    if not _have("nmcli"):
        return {"ok": False, "error": "nmcli not installed"}
    cmd = build_wifi_connect_cmd(ssid, psk)
    rc, so, se = _run(cmd, timeout=45)
    return {"ok": rc == 0, "ssid": ssid,
            "output": (so or se).strip()[:500]}


def parse_timedatectl(raw: str):
    kv = {}
    for line in raw.splitlines():
        line = line.strip()
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    def _b(key):
        return kv.get(key, "").lower() in ("yes", "true", "1")
    return {
        "timezone": kv.get("Timezone", ""),
        "ntp": _b("NTP"),
        "ntp_synced": _b("NTPSynchronized"),
        "local_time": kv.get("TimeUSec", ""),
        "rtc_time": kv.get("RTCTimeUSec", ""),
        "raw": kv,
    }


_TIME_CACHE = {"t": 0.0, "st": None}
TIME_CACHE_S = 2.0


def time_status():
    import time as _t
    now = _t.monotonic()
    c = _TIME_CACHE
    if c["st"] is not None and now - c["t"] < TIME_CACHE_S:
        return dict(c["st"])
    st = _time_status()
    c["t"], c["st"] = now, dict(st)
    return st


def _time_cache_clear():
    _TIME_CACHE["st"] = None


def _time_status():
    if not _have("timedatectl"):
        return {"available": False, "reason": "timedatectl not installed"}
    rc, so, se = _run(["timedatectl", "show"])
    if rc != 0:
        return {"available": True, "error": se.strip()}
    st = parse_timedatectl(so)
    st["available"] = True
    return st


def build_set_timezone_cmd(tz: str):
    if not tz or "/" not in tz and tz not in ("UTC",):
        raise ValueError("Ungueltige Zeitzone: %r" % tz)
    return ["timedatectl", "set-timezone", tz]


def build_set_ntp_cmd(enabled: bool):
    return ["timedatectl", "set-ntp", "true" if enabled else "false"]


def set_timezone(tz: str):
    _time_cache_clear()
    if not _have("timedatectl"):
        return {"ok": False, "error": "timedatectl not installed"}
    cmd = build_set_timezone_cmd(tz)
    rc, so, se = _run(cmd)
    return {"ok": rc == 0, "timezone": tz, "output": (so or se).strip()[:300]}


def set_ntp(enabled: bool):
    _time_cache_clear()
    if not _have("timedatectl"):
        return {"ok": False, "error": "timedatectl not installed"}
    cmd = build_set_ntp_cmd(enabled)
    rc, so, se = _run(cmd)
    return {"ok": rc == 0, "ntp": bool(enabled), "output": (so or se).strip()[:300]}


import ipaddress as _ip
import json as _json
import os as _os
import re as _re
import threading as _threading
import time as _time

NET_TARGETS = ("ipv4_mode", "ipv4_address", "ipv4_netmask", "ipv4_gateway", "dns_servers", "eth_enabled",
               "wifi_enabled", "wifi_ipv4_address", "wifi_ipv4_netmask", "wifi_ipv4_gateway", "wifi_dns_servers")
OTHER_TARGETS = ("hostname", "ssh", "ntp_servers")
ROLLBACK_S = 120
TIMESYNCD_DROPIN = "/etc/systemd/timesyncd.conf.d/pharos.conf"
SSH_UNIT = "ssh"
STATE_DIR = _os.environ.get("PHAROS_DATA") or "/var/lib/pharos"     # set by the service at start
_NM_PROPS = ("ipv4.method", "ipv4.addresses", "ipv4.gateway", "ipv4.dns", "connection.autoconnect")


def _pending_file():
    return _os.path.join(STATE_DIR, "network-pending.json")


def _kind(t: str) -> str:
    t = (t or "").lower()
    if "ethernet" in t:
        return "eth"
    if "wireless" in t or t == "wifi":
        return "wifi"
    return ""


def list_connections():
    rc, so, _ = _run(["nmcli", "-t", "-f", "NAME,UUID,TYPE,DEVICE,ACTIVE", "connection", "show"])
    out = []
    if rc != 0:
        return out
    for line in so.splitlines():
        if not line.strip():
            continue
        f = _nmcli_split(line.strip())
        f += [""] * (5 - len(f))
        out.append({"name": f[0], "uuid": f[1], "kind": _kind(f[2]), "device": f[3],
                    "active": f[4].strip().lower() == "yes"})
    return out


def _pick(conns, kind):
    cand = [c for c in conns if c["kind"] == kind]
    act = [c for c in cand if c["active"]]
    return (act or cand or [None])[0]


def _devices():
    rc, so, _ = _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"])
    return parse_conn_status(so) if rc == 0 else []


def _is_up(state):
    return state.startswith("connected") and "disconnected" not in state


def _connected(kind):
    return any(_kind(d["type"]) == kind and _is_up(d["state"]) for d in _devices())


def _con_get(uuid, prop):
    rc, so, _ = _run(["nmcli", "-t", "-g", prop, "connection", "show", uuid])
    return so.strip().replace("\\:", ":") if rc == 0 else ""


def _split_list(v):
    return [x for x in _re.split(r"[,\s]+", v or "") if x]


def prefix_to_mask(p) -> str:
    try:
        return str(_ip.IPv4Network("0.0.0.0/%d" % int(p)).netmask)
    except (ValueError, TypeError):
        return ""


def mask_to_prefix(mask: str) -> int:
    m = (mask or "").strip().lstrip("/")
    if m.isdigit() and 0 <= int(m) <= 32:
        return int(m)
    return _ip.IPv4Network("0.0.0.0/" + m).prefixlen


def _ipv4(v, what):
    try:
        return str(_ip.IPv4Address(v.strip()))
    except (ValueError, AttributeError):
        raise ValueError("%s: keine gueltige IPv4-Adresse: %r" % (what, v))


def _con_values(uuid, prefix):
    if not uuid:
        return {}
    method = _con_get(uuid, "ipv4.method")
    addrs = _split_list(_con_get(uuid, "ipv4.addresses"))
    addr, pfx = (addrs[0].split("/", 1) + [""])[:2] if addrs else ("", "")
    out = {prefix + "ipv4_address": addr, prefix + "ipv4_netmask": prefix_to_mask(pfx) if pfx else "",
           prefix + "ipv4_gateway": _con_get(uuid, "ipv4.gateway"),
           prefix + "dns_servers": ",".join(_split_list(_con_get(uuid, "ipv4.dns")))}
    if not prefix:
        out["ipv4_mode"] = "static" if method == "manual" else "dhcp"
    return out


_SNAP_CACHE = {"t": 0.0, "v": None}


def settings_values():
    now = _time.monotonic()
    if _SNAP_CACHE["v"] is not None and now - _SNAP_CACHE["t"] < TIME_CACHE_S:
        return dict(_SNAP_CACHE["v"])
    v = {}
    if _have("nmcli"):
        conns = list_connections()
        eth, wifi = _pick(conns, "eth"), _pick(conns, "wifi")
        v.update(_con_values(eth and eth["uuid"], ""))
        v.update(_con_values(wifi and wifi["uuid"], "wifi_"))
        if eth:
            v["eth_enabled"] = "0" if _con_get(eth["uuid"], "connection.autoconnect") == "no" else "1"
        rc, so, _ = _run(["nmcli", "radio", "wifi"])
        if rc == 0:
            v["wifi_enabled"] = "1" if so.strip() == "enabled" else "0"
    v["hostname"] = hostname()
    v["ssh"] = ssh_enabled()
    v["ntp_servers"] = ntp_servers()
    _SNAP_CACHE["t"], _SNAP_CACHE["v"] = now, dict(v)
    return v


def settings_cache_clear():
    _SNAP_CACHE["v"] = None


_HOST_RE = _re.compile(r"^(?=.{1,63}$)[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?$")


def hostname():
    import socket
    return socket.gethostname()


def build_set_hostname_cmd(name: str):
    n = (name or "").strip()
    if not _HOST_RE.match(n):
        raise ValueError("Hostname: 1-63 Zeichen, Buchstaben, Ziffern und '-' (nicht am Anfang/Ende)")
    return ["hostnamectl", "set-hostname", n]


def set_hostname(name: str):
    cmd = build_set_hostname_cmd(name)
    if not _have("hostnamectl"):
        raise RuntimeError("hostnamectl not installed")
    rc, so, se = _run(cmd)
    if rc != 0:
        raise RuntimeError((se or so).strip()[:300] or "hostnamectl failed")
    settings_cache_clear()


def _ssh_flag():
    return _os.path.join(STATE_DIR, "ssh-disabled")


def ssh_enabled():
    if not _have("systemctl"):
        return None
    if _os.path.exists(_ssh_flag()):
        return "0"
    rc, so, _ = _run(["systemctl", "is-enabled", SSH_UNIT])
    return "1" if so.strip() in ("enabled", "enabled-runtime", "alias") else "0"


def set_ssh(on: bool):
    if not _have("systemctl"):
        raise RuntimeError("systemctl not available")
    flag = _ssh_flag()
    try:
        if on:
            if _os.path.exists(flag):
                _os.unlink(flag)
        else:
            open(flag, "a").close()
    except OSError as e:
        raise RuntimeError("%s: %s" % (flag, e.strerror))
    rc, so, se = _run(["systemctl", "start" if on else "stop", SSH_UNIT], timeout=30)
    settings_cache_clear()
    if rc != 0:
        raise RuntimeError((se or so).strip()[:300] or "systemctl failed")
    if on:
        rc, so, _ = _run(["systemctl", "is-enabled", SSH_UNIT])
        if so.strip() not in ("enabled", "enabled-runtime", "alias"):
            raise RuntimeError("SSH laeuft jetzt, startet aber nach einem Neustart nicht: ssh.service ist im System "
                               "deaktiviert (einmalig als root: systemctl enable ssh)")


def restart_ssh():
    if not _have("systemctl"):
        return {"ok": False, "error": "systemctl not available"}
    rc, so, se = _run(["systemctl", "restart", SSH_UNIT], timeout=30)
    return {"ok": rc == 0, "output": (so or se).strip()[:300]}


def ntp_servers():
    try:
        with open(TIMESYNCD_DROPIN, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("NTP="):
                    return ",".join(_split_list(line.split("=", 1)[1]))
    except OSError:
        pass
    return ""


def set_ntp_servers(value: str):
    servers = _split_list(value)
    for s in servers:
        if not _re.fullmatch(r"[A-Za-z0-9.-]{1,253}|[0-9a-fA-F:]{2,39}", s):
            raise ValueError("NTP-Server ungueltig: %r" % s)
    text = "# von Pharos (Web-UI) verwaltet\n[Time]\n" + ("NTP=%s\n" % " ".join(servers) if servers else "")
    try:
        with open(TIMESYNCD_DROPIN, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        raise RuntimeError("%s nicht beschreibbar (%s)" % (TIMESYNCD_DROPIN, e.strerror))
    _time_cache_clear()
    settings_cache_clear()
    if _have("systemctl"):
        _run(["systemctl", "restart", "systemd-timesyncd"], timeout=30)


_PENDING = {"changes": {}}
_GUARD = {"timer": None, "token": None, "deadline": 0.0, "snapshot": None, "lock": _threading.Lock()}


def stage_network(target, value):
    _PENDING["changes"][target] = str(value).strip()


def _snapshot(conns):
    snap = {"connections": {}, "wifi_radio": None}
    for c in conns:
        if c["kind"] in ("eth", "wifi"):
            snap["connections"][c["uuid"]] = {"active": c["active"], "kind": c["kind"],
                                              "props": {p: _con_get(c["uuid"], p) for p in _NM_PROPS}}
    rc, so, _ = _run(["nmcli", "radio", "wifi"])
    if rc == 0:
        snap["wifi_radio"] = so.strip()
    return snap


def _ipv4_props(ch, prefix, cur):
    keys = [prefix + k for k in ("ipv4_address", "ipv4_netmask", "ipv4_gateway", "dns_servers")]
    if not prefix:
        keys.append("ipv4_mode")
    if not any(k in ch for k in keys):
        return {}

    def val(k):
        return ch[k] if k in ch else (cur.get(k) or "")
    if prefix:
        static = val("wifi_ipv4_address") != ""
    else:
        static = val("ipv4_mode") == "static"
    props = {}
    if static:
        addr = _ipv4(val(prefix + "ipv4_address"), "Adresse")
        mask = val(prefix + "ipv4_netmask") or "255.255.255.0"
        try:
            pfx = mask_to_prefix(mask)
        except ValueError:
            raise ValueError("Netzmaske ungueltig: %r" % mask)
        props["ipv4.method"] = "manual"
        props["ipv4.addresses"] = "%s/%d" % (addr, pfx)
        gw = val(prefix + "ipv4_gateway")
        props["ipv4.gateway"] = _ipv4(gw, "Router") if gw else ""
        net = _ip.IPv4Network("%s/%d" % (addr, pfx), strict=False)
        if gw and _ip.IPv4Address(props["ipv4.gateway"]) not in net:
            raise ValueError("Router %s liegt nicht im Netz %s" % (gw, net))
    else:
        props["ipv4.method"] = "auto"
        props["ipv4.addresses"] = ""
        props["ipv4.gateway"] = ""
    dns = _split_list(val(prefix + "dns_servers"))
    props["ipv4.dns"] = ",".join(_ipv4(d, "DNS-Server") for d in dns)
    return props


def _of(prefix, k):
    return k.startswith("wifi_") if prefix else not k.startswith("wifi_")


def plan_network(changes, conns, cur, eth_up, wifi_up):
    eth, wifi = _pick(conns, "eth"), _pick(conns, "wifi")
    steps, errors = [], {}
    ipkeys = {k for k in changes if k not in ("eth_enabled", "wifi_enabled")}
    for prefix, con, label in (("", eth, "LAN"), ("wifi_", wifi, "WLAN")):
        mine = [k for k in ipkeys if _of(prefix, k)]
        if not mine:
            continue
        try:
            props = _ipv4_props(changes, prefix, cur)
        except ValueError as e:
            for k in mine:
                errors[k] = str(e)
            continue
        if con is None:
            for k in mine:
                errors[k] = "keine %s-Verbindung im NetworkManager" % label
            continue
        steps.append(("modify", con["uuid"], props))
        if con["active"]:
            steps.append(("up", con["uuid"]))
    if "eth_enabled" in changes:
        on = changes["eth_enabled"] == "1"
        if eth is None:
            errors["eth_enabled"] = "keine LAN-Verbindung im NetworkManager"
        elif not on and not wifi_up:
            errors["eth_enabled"] = "LAN ist die einzige Verbindung - erst WLAN verbinden"
        else:
            steps.append(("modify", eth["uuid"], {"connection.autoconnect": "yes" if on else "no"}))
            steps.append(("up", eth["uuid"]) if on else ("down", eth["uuid"]))
    if "wifi_enabled" in changes:
        on = changes["wifi_enabled"] == "1"
        if not on and not eth_up:
            errors["wifi_enabled"] = "WLAN ist die einzige Verbindung - erst LAN verbinden"
        else:
            steps.append(("radio", "on" if on else "off"))
    return steps, errors


def _apply_steps(steps):
    for st in steps:
        if st[0] == "modify":
            argv = ["nmcli", "connection", "modify", st[1]]
            for k, v in st[2].items():
                argv += [k, v]
            rc, so, se = _run(argv, timeout=30)
            if rc != 0:
                raise RuntimeError((se or so).strip()[:300] or "nmcli modify failed")
        elif st[0] in ("up", "down"):
            rc, so, se = _run(["nmcli", "connection", st[0], st[1]], timeout=45)
            if rc != 0 and st[0] == "up":
                raise RuntimeError((se or so).strip()[:300] or "nmcli up failed")
        elif st[0] == "radio":
            _run(["nmcli", "radio", "wifi", st[1]], timeout=30)


def discard_staged():
    _PENDING["changes"] = {}


def commit_settings(rollback_s=None):
    ch, _PENDING["changes"] = dict(_PENDING["changes"]), {}
    if not ch:
        return None
    if not _have("nmcli"):
        raise ValueError({k: "nmcli not installed" for k in ch})
    conns = list_connections()
    cur = settings_values()
    steps, errors = plan_network(ch, conns, cur, _connected("eth"), _connected("wifi"))
    if errors:
        raise ValueError(errors)
    if not steps:
        return None
    snap = _snapshot(conns)
    token = "%08x" % (int(_time.time() * 1000) & 0xFFFFFFFF)
    rb = ROLLBACK_S if rollback_s is None else rollback_s
    _arm(token, snap, rb)
    try:
        _apply_steps(steps)
    except Exception as e:  # noqa: BLE001
        revert_network(token)
        raise ValueError({k: "nicht angewendet, alter Stand wiederhergestellt: %s" % e for k in ch})
    settings_cache_clear()
    return {"network": {"token": token, "rollback_s": rb, "deadline": _GUARD["deadline"]}}


def _arm(token, snap, rb):
    g = _GUARD
    with g["lock"]:
        if g["timer"] is not None:
            g["timer"].cancel()
        g["token"], g["snapshot"], g["deadline"] = token, snap, _time.time() + rb
        try:
            with open(_pending_file(), "w", encoding="utf-8") as f:
                _json.dump({"token": token, "deadline": g["deadline"], "snapshot": snap}, f)
        except OSError:
            pass
        t = _threading.Timer(rb, revert_network, args=(token,))
        t.daemon = True
        g["timer"] = t
        t.start()


def network_pending():
    g = _GUARD
    if not g["token"]:
        return {"pending": False}
    return {"pending": True, "token": g["token"], "remaining_s": max(0, int(g["deadline"] - _time.time()))}


def keep_network(token):
    g = _GUARD
    with g["lock"]:
        if not g["token"] or token != g["token"]:
            return {"ok": False, "error": "no_pending_change"}
        if g["timer"] is not None:
            g["timer"].cancel()
        g["timer"], g["token"], g["snapshot"] = None, None, None
        try:
            _os.unlink(_pending_file())
        except OSError:
            pass
    return {"ok": True, "kept": True}


def _restore(snap):
    for uuid, c in (snap.get("connections") or {}).items():
        argv = ["nmcli", "connection", "modify", uuid]
        for k, v in c["props"].items():
            argv += [k, v]
        _run(argv, timeout=30)
        if c["active"]:
            _run(["nmcli", "connection", "up", uuid], timeout=45)
    if snap.get("wifi_radio") in ("enabled", "disabled"):
        _run(["nmcli", "radio", "wifi", "on" if snap["wifi_radio"] == "enabled" else "off"], timeout=30)


def revert_network(token=None):
    g = _GUARD
    with g["lock"]:
        if not g["token"] or (token is not None and token != g["token"]):
            return {"ok": False, "error": "no_pending_change"}
        snap = g["snapshot"]
        if g["timer"] is not None:
            g["timer"].cancel()
        g["timer"], g["token"], g["snapshot"] = None, None, None
        try:
            _os.unlink(_pending_file())
        except OSError:
            pass
    _restore(snap or {})
    settings_cache_clear()
    return {"ok": True, "reverted": True}


def recover_pending_network():
    try:
        with open(_pending_file(), encoding="utf-8") as f:
            d = _json.load(f)
    except (OSError, ValueError):
        return None
    rest = d.get("deadline", 0) - _time.time()
    _arm(d.get("token", "x"), d.get("snapshot") or {}, max(1.0, rest))
    return {"token": d.get("token"), "remaining_s": max(1, int(rest))}


def wifi_status():
    if not _have("nmcli"):
        return {"rows": [], "available": False}
    dev = next((d for d in _devices() if _kind(d["type"]) == "wifi"), None)
    if dev is None:
        return {"rows": [], "available": True, "note": "kein WLAN-Geraet"}
    row = {"ssid": "", "ip": "", "state": dev["state"], "quality": "", "signal": "", "noise": "", "speed": "",
           "bssid": ""}
    rc, so, _ = _run(["nmcli", "-t", "-f", "IN-USE,SSID,BSSID,SIGNAL,RATE", "device", "wifi", "list", "ifname",
                      dev["device"], "--rescan", "no"])
    for line in so.splitlines() if rc == 0 else []:
        f = _nmcli_split(line)
        f += [""] * (5 - len(f))
        if f[0].strip() == "*":
            row.update(ssid=f[1], bssid=f[2], quality=(f[3] + " %") if f[3] else "", speed=f[4])
    rc, so, _ = _run(["nmcli", "-t", "-g", "IP4.ADDRESS", "device", "show", dev["device"]])
    if rc == 0 and so.strip():
        row["ip"] = so.strip().splitlines()[0].split("/")[0]
    if _have("iw"):
        rc, so, _ = _run(["iw", "dev", dev["device"], "link"])
        m = _re.search(r"signal:\s*(-?\d+)\s*dBm", so or "")
        if m:
            row["signal"] = m.group(1) + " dBm"
    return {"rows": [row], "available": True}


def wifi_forget():
    if not _have("nmcli"):
        return {"ok": False, "error": "nmcli not installed"}
    wl = [c for c in list_connections() if c["kind"] == "wifi"]
    if not wl:
        return {"ok": True, "deleted": []}
    if any(c["active"] for c in wl) and not _connected("eth"):
        return {"ok": False, "error": "WLAN ist die einzige Verbindung - erst LAN anschliessen"}
    done = []
    for c in wl:
        rc, _, _ = _run(["nmcli", "connection", "delete", c["uuid"]], timeout=30)
        if rc == 0:
            done.append(c["name"])
    settings_cache_clear()
    return {"ok": len(done) == len(wl), "deleted": done}


def network_renew():
    if not _have("nmcli"):
        return {"ok": False, "error": "nmcli not installed"}
    out = []
    for c in list_connections():
        if c["active"] and c["kind"] in ("eth", "wifi"):
            rc, so, se = _run(["nmcli", "device", "reapply", c["device"]], timeout=45)
            out.append({"connection": c["name"], "device": c["device"], "ok": rc == 0})
    return {"ok": all(x["ok"] for x in out), "renewed": out}


def _ping(host, count=1, wait=10):
    if not _have("ping"):
        return None
    rc, so, _ = _run(["ping", "-c", str(count), "-w", str(wait), host], timeout=wait + 5)
    m = _re.findall(r"time=([\d.]+)", so or "")
    return int(float(m[-1])) if rc == 0 and m else None


def _resolve(name):
    import socket
    try:
        return socket.gethostbyname(name)
    except OSError:
        return None


def connection_test(lookup="pool.ntp.org"):
    steps = []

    def add(step, ok, detail=""):
        steps.append({"step": step, "ok": bool(ok), "detail": detail})
        return ok
    devs = _devices() if _have("nmcli") else []
    wifi = next((d for d in devs if _kind(d["type"]) == "wifi" and _is_up(d["state"])), None)
    eth = next((d for d in devs if _kind(d["type"]) == "eth" and _is_up(d["state"])), None)
    if wifi is not None:
        add("Testing Wi-Fi...", True, wifi["connection"])
    ip = ""
    for d in (eth, wifi):
        if d is None:
            continue
        rc, so, _ = _run(["nmcli", "-t", "-g", "IP4.ADDRESS", "device", "show", d["device"]])
        if rc == 0 and so.strip():
            ip = so.strip().splitlines()[0].split("/")[0]
            break
    if not add("IP", ip, ("A" + ip) if ip else "No IP address"):
        return {"ok": False, "steps": steps}
    router = ""
    rc, so, _ = _run(["ip", "-4", "route", "show", "default"]) if _have("ip") else (1, "", "")
    m = _re.search(r"default via (\S+)", so or "")
    if m:
        router = m.group(1)
    if not add("Router", router, ("R" + router) if router else "No default route"):
        return {"ok": False, "steps": steps}
    t = _ping(router)
    add("Ping Router...", t is not None, ("Ping OK: %d ms" % t) if t is not None else "Cannot ping rtr")
    t = _ping("8.8.8.8")
    add("Ping DNS...", t is not None, ("Ping OK: %d ms" % t) if t is not None else "Cannot ping DNS")
    ns = ""
    try:
        with open("/etc/resolv.conf", encoding="utf-8") as f:
            for line in f:
                if line.startswith("nameserver "):
                    ns = line.split()[1]
                    break
    except OSError:
        pass
    if not add("DNS", ns, ("D" + ns) if ns else "No DNS server."):
        return {"ok": False, "steps": steps}
    r = _resolve(lookup)
    add("DNS Lookup...", r, r or "DNS server fail.")
    return {"ok": all(s["ok"] for s in steps if not s["step"].startswith("Ping")), "steps": steps}


CLOCK_MIN_UTS = 1455840000
CLOCK_MIN_DIFF_S = 86400


def set_clock(unix_time, now=None):
    try:
        uts = int(unix_time)
    except (TypeError, ValueError):
        return {"ok": False, "error": "unix_time expected"}
    now = _time.time() if now is None else now
    if uts < CLOCK_MIN_UTS:
        return {"ok": False, "error": "time before 2016-02-19 rejected"}
    if abs(uts - now) < CLOCK_MIN_DIFF_S:
        return {"ok": True, "changed": False, "note": "difference below 1 day - clock left unchanged"}
    if not _have("timedatectl"):
        return {"ok": False, "error": "timedatectl not installed"}
    if time_status().get("ntp"):
        return {"ok": False, "error": "NTP active - switch NTP off first or use time_sync_now"}
    stamp = _time.strftime("%Y-%m-%d %H:%M:%S UTC", _time.gmtime(uts))
    rc, so, se = _run(["timedatectl", "set-time", stamp])
    _time_cache_clear()
    return {"ok": rc == 0, "changed": rc == 0, "time": stamp, "output": (so or se).strip()[:300]}


def time_sync_now():
    if not _have("systemctl"):
        return {"ok": False, "error": "systemctl not available"}
    rc, so, se = _run(["systemctl", "restart", "systemd-timesyncd"], timeout=30)
    _time_cache_clear()
    return {"ok": rc == 0, "output": (so or se).strip()[:300]}


def reboot(delay_s=1.0):
    if not _have("systemctl"):
        return {"ok": False, "error": "systemctl not available"}

    def later():
        _time.sleep(delay_s)
        _run(["systemctl", "reboot"], timeout=30)
    _threading.Thread(target=later, daemon=True, name="reboot").start()
    return {"ok": True, "rebooting": True}
