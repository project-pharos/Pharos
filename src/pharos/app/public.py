"""The stable public interface (``/api/v1``) for other programs, e.g. home automation.

Field names and meanings here do not change within one ``api_version``.
"""
import time

from .. import __version__
from ..plant.live import is_fresh

API_VERSION = 1
PRODUCING_FROM_WATTS = 1.0

STATES = {"producing": ("liefert", "producing"), "idle": ("an, keine Leistung", "on, no power"),
          "off": ("abgeschaltet", "switched off"), "no_data": ("keine Daten", "no data")}

STATUS_ON = 0x40               # status bit: the module passes power; the lowest four bits say why not
REASONS = {
    1: ("overcurrent", "Überstrom-Abschaltung", "overcurrent shutdown"),
    3: ("forced_off", "per Befehl ausgeschaltet", "switched off by command"),
    4: ("undervoltage", "Eingangsspannung zu niedrig (zu wenig Licht)", "input voltage too low (not enough light)"),
    5: ("aux_low", "Hilfsspannung zu niedrig", "auxiliary supply too low"),
    8: ("rapid_shutdown", "Schnellabschaltung: PV-Aus oder kein Gateway-Signal",
        "rapid shutdown: PV off or no gateway signal"),
    0xB: ("protection", "Schutzabschaltung", "protective shutdown"),
    0xC: ("protection", "Schutzabschaltung", "protective shutdown"),
    0xE: ("reverse_current", "Rückstrom", "reverse current"),
}


def _number(value, digits=None):
    if not isinstance(value, (int, float)):
        return None
    return round(float(value), digits) if digits is not None else value


def module_state(values, now, lang="de"):
    english = lang == "en"
    stamp = (values or {}).get("ts")
    if not isinstance(stamp, (int, float)):
        return {"state": "no_data", "reason": None, "reason_code": None, "last_seen": None, "age_s": None,
                "text": "no data yet" if english else "noch keine Daten"}
    out = {"last_seen": int(stamp), "age_s": max(0, int(now - stamp)), "reason": None, "reason_code": None}
    if not is_fresh(values, now):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
        out.update(state="no_data", text=("no data since " if english else "keine Daten seit ") + when)
        return out
    status = values.get("status")
    if isinstance(status, int) and not status & STATUS_ON:
        code = status & 0x0F
        key, german, plain = REASONS.get(code, ("other", "Code %d" % code, "code %d" % code))
        out.update(state="off", reason=key, reason_code=code,
                   text="%s: %s" % (STATES["off"][english], plain if english else german))
        return out
    state = "producing" if (values.get("pin") or 0) >= PRODUCING_FROM_WATTS else "idle"
    out.update(state=state, text=STATES[state][english])
    return out


def plant(service, lang="de"):
    lang = "en" if lang == "en" else "de"
    now = service.clock()
    state = service.state()
    live = state["modules"]
    try:
        energy = service.history.energy(time.strftime("%Y-%m-%d", time.localtime(now)))
    except Exception:              # noqa: BLE001
        energy = None
    placement = service.plant.placement()
    serials = {module.label: module.serial for module in service.plant.modules()}
    rows, power = [], 0.0
    for label in list(placement) + sorted(l for l in live if l not in placement):
        values = live.get(label)
        described = module_state(values, now, lang)
        reporting = described["state"] != "no_data"
        watts = _number((values or {}).get("pin"), 1) if reporting else None
        power += watts or 0.0
        group, string, position = placement.get(label, (None, None, None))
        pick = lambda key, digits=None: _number((values or {}).get(key), digits) if reporting else None
        rows.append({
            "label": label, "id": serials.get(label), "mppt": group, "string": string, "position": position,
            "state": described["state"], "reason": described["reason"], "reason_code": described["reason_code"],
            "text": described["text"], "last_seen": described["last_seen"], "age_s": described["age_s"],
            "power_w": watts, "vin_v": pick("vin", 2), "iin_a": pick("iin", 3), "vout_v": pick("vout", 1),
            "temperature_c": pick("temp", 1), "rssi": pick("rssi"),
            "energy_today_wh": round(energy["today"].get(label, 0.0), 1) if energy else None,
            "energy_total_wh": round(energy["total"].get(label, 0.0), 1) if energy else None,
            "raw": {"status": _number((values or {}).get("status")), "flags": _number((values or {}).get("flags"))}})
    count = {key: sum(1 for row in rows if row["state"] == key) for key in STATES}
    sending = state["gateway"].get("sending")
    return {
        "api_version": API_VERSION, "pharos_version": __version__, "ts": int(now),
        "plant": {
            "power_w": round(power, 1), "modules_total": len(rows),
            "modules_reporting": len(rows) - count["no_data"], "modules_producing": count["producing"],
            "modules_off": count["off"],
            "pv_on": state["pv_on"] if (sending or service.demo) else None,
            "energy_today_wh": round(energy["today"].get("_total", 0.0), 1) if energy else None,
            "energy_total_wh": round(energy["total"].get("_total", 0.0), 1) if energy else None,
            "energy_counter_id": energy["counter_id"] if energy else None,
            "energy_counter_since": energy["since"] if energy else None},
        "modules": rows}
