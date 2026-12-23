"""Settings, actions and tables of the "Settings" page.

The page is built from a description file (``webui/registry/settings.json``): which settings exist,
how they are labelled and which request changes them.  This module holds the other half: reading the
current values and applying changes.  Nearly everything here concerns the computer Pharos runs on.
"""
import ipaddress
import json
import os
import re
import secrets
import time

from .. import __version__
from ..system import network, update
from .service import Refused, need_confirm

_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
_TIME = ("timezone", "ntp")


def load(webui_dir):
    try:
        with open(os.path.join(webui_dir, "registry", "settings.json"), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"schema": 1, "languages": ["de", "en"], "groups": [], "settings": [], "actions": [], "views": []}


def values(registry, service):
    clock, net = None, None
    out = {}
    for setting in registry.get("settings", []):
        target = setting.get("target")
        if target in _TIME:
            clock = clock or network.time_status()
            out[setting["id"]] = clock.get("timezone") if target == "timezone" else ("1" if clock.get("ntp") else "0")
        elif target == "signal_loss":
            out[setting["id"]] = service.loss.mode
        else:
            net = net if net is not None else network.settings_values()
            value = net.get(target)
            out[setting["id"]] = None if value in (None, "") else value
    return out


def _host_ok(text):
    if not _HOST.fullmatch(text) or any(not part or len(part) > 63 for part in text.split(".")):
        return False
    if re.fullmatch(r"[0-9.]+", text):
        try:
            ipaddress.IPv4Address(text)
        except ValueError:
            return False
    return True


def check(setting, value):
    """Returns ``(ok, cleaned value or reason)``."""
    text = "" if value is None else str(value).strip()
    if text == "" and setting.get("clearable"):
        return True, ""
    kind = setting.get("type", "string")
    if kind == "enum":
        allowed = [str(choice.get("value")) for choice in setting.get("choices", [])]
        return (True, text) if text in allowed else (False, "not one of " + ", ".join(allowed))
    if kind == "bool01":
        return (True, text) if text in ("0", "1") else (False, "0 or 1 expected")
    if kind == "host":
        return (True, text) if _host_ok(text) else (False, "invalid host")
    if "\r" in text or "\n" in text or len(text) > setting.get("maxlen", 255):
        return False, "invalid text"
    return True, text


def apply(registry, wanted, confirmed=(), service=None):
    """Change settings.  Network changes take effect together and are undone unless confirmed in time."""
    known = {setting["id"]: setting for setting in registry.get("settings", [])}
    errors, cleaned, unconfirmed = {}, [], []
    for name, value in wanted.items():
        setting = known.get(name)
        if setting is None:
            errors[name] = "unknown setting"
        elif setting.get("risk") == "danger" and name not in confirmed:
            unconfirmed.append(name)
        else:
            ok, result = check(setting, value)
            if ok:
                cleaned.append((setting, result))
            else:
                errors[name] = result
    if errors or unconfirmed:
        return {"ok": False, "errors": errors, "applied": [], "restart": [], "needs_confirm": unconfirmed}
    applied, restart = [], set()
    for setting, value in cleaned:
        target = setting.get("target")
        try:
            if target in network.NET_TARGETS:
                network.stage_network(target, value)
            elif target == "signal_loss":
                service.set_loss_mode(value)
            elif target == "hostname":
                network.set_hostname(value)
            elif target == "ssh":
                network.set_ssh(value == "1")
            elif target == "ntp_servers":
                network.set_ntp_servers(value)
            elif target in _TIME:
                done = network.set_timezone(value) if target == "timezone" else network.set_ntp(value == "1")
                if not done.get("ok"):
                    raise RuntimeError(done.get("error") or done.get("output") or "failed")
            else:
                raise RuntimeError("no such target")
            applied.append(setting["id"])
            restart.update(setting.get("apply", {}).get("restart", []))
        except Exception as reason:                # noqa: BLE001
            errors[setting["id"]] = str(reason)
    out = {"ok": not errors, "errors": errors, "applied": applied, "restart": sorted(restart), "needs_confirm": []}
    try:
        pending = network.commit_settings()
        if pending:
            out["pending"] = pending
    except Exception as reason:                    # noqa: BLE001
        problems = reason.args[0] if reason.args and isinstance(reason.args[0], dict) else None
        for setting, _value in cleaned:
            if setting.get("target") in network.NET_TARGETS and setting["id"] in applied and \
                    (problems is None or setting["target"] in problems):
                errors[setting["id"]] = str(reason) if problems is None else str(problems[setting["target"]])
                applied.remove(setting["id"])
        out["ok"] = not errors
    return out


# --------------------------------------------------------------------------------------- tables
def device_status(service):
    serial = ""
    for path in ("/sys/firmware/devicetree/base/serial-number", "/etc/machine-id"):
        try:
            with open(path, "rb") as handle:
                serial = handle.read().strip(b"\0\n ").decode("ascii", "replace")[:16]
                break
        except OSError:
            continue
    state = service.state()
    stamps = [values.get("ts") for values in state["modules"].values() if values.get("ts")]
    return {"rows": [{
        "serial": serial, "software": "Pharos " + __version__, "config": service.plant.name,
        "gateways": "demo" if service.demo else ("sending" if state["gateway"].get("sending") else
                                                 ("listening" if state["connected"] else "no radio stick")),
        "modules": "%d of %d" % (state["module_count"], state["modules_total"]),
        "last_data": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(max(stamps))) if stamps else ""}]}


def loss_status(service):
    return {"rows": [dict(row, seen=time.strftime("%Y-%m-%d %H:%M", time.localtime(row["seen"])) if row["seen"]
                          else "") for row in service.loss_table()]}


VIEWS = {"system_device_status": device_status, "modules_signal_loss": loss_status,
         "wifi_status": lambda service: network.wifi_status()}


# --------------------------------------------------------------------------------------- actions
_reset_tickets = {}


def _restart(service, body):
    need_confirm(body, "restarting Pharos")
    return service.restart()


def _reboot(service, body):
    need_confirm(body, "restarting the computer")
    return network.reboot()


def _factory_reset(service, body):
    """Delete plant, network identity and measurements.  Needs two confirmations within two minutes."""
    need_confirm(body, "deleting all data")
    now = time.time()
    for ticket in [t for t, expires in _reset_tickets.items() if expires < now]:
        del _reset_tickets[ticket]
    ticket = str(body.get("confirm_token") or "")
    if ticket not in _reset_tickets:
        ticket = secrets.token_hex(8)
        _reset_tickets[ticket] = now + 120
        return {"ok": False, "needs_second_confirm": True, "token": ticket,
                "message": "Inventory, network identity and all measurements will be deleted."}
    del _reset_tickets[ticket]
    out = service.erase()
    if str(body.get("retain_network", "1")) in ("0", "false", "False"):
        out["wifi"] = network.wifi_forget()
    out["restart"] = service.restart()
    return out


def _confirmed(function, what):
    def run(service, body):
        need_confirm(body, what)
        return function()
    return run


ACTIONS = {
    "system_restart": _restart, "pharos_restart": _restart, "system_reboot": _reboot, "system_factory_reset": _factory_reset,
    "system_ssh_restart": _confirmed(network.restart_ssh, "restarting SSH"),
    "time_set_clock": lambda service, body: (need_confirm(body, "setting the clock"),
                                              network.set_clock(body.get("unix_time")))[1],
    "time_sync_now": lambda service, body: network.time_sync_now(),
    "wifi_forget": _confirmed(network.wifi_forget, "removing the Wi-Fi connection"),
    "wifi_scan": lambda service, body: network.wifi_scan(),
    "wifi_connect": lambda service, body: network.wifi_connect(body.get("ssid", ""), body.get("psk") or None),
    "network_connection_test": lambda service, body: network.connection_test(),
    "network_renew": _confirmed(network.network_renew, "reconnecting the network"),
    "set_timezone": lambda service, body: network.set_timezone(body.get("timezone", "")),
    "set_ntp": lambda service, body: network.set_ntp(bool(body.get("enabled", True))),
    "update_check": lambda service, body: update.check(force=True),
    "update_apply": lambda service, body: (need_confirm(body, "installing an update"),
                                            update.apply(body.get("tag") or None))[1],
}


def run_action(name, service, body):
    action = ACTIONS.get(name)
    if action is None:
        return None
    try:
        return action(service, body)
    except ValueError as reason:
        raise Refused(str(reason), 400)
