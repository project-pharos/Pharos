"""What the web interface and the public API can ask of Pharos."""
import math
import threading
import time

from ..air import netstick
from ..air.coordinator import Module
from ..air.identity import Identity
from ..plant import inventory, labels
from ..plant.compare import Comparison
from ..plant.history import HistoryDB
from ..plant.live import Live, is_fresh
from ..plant.loss import LossSetting
from ..wire import loss, measure, tree
from ..wired import reader
from .gateway import open_line

VERSION_GAP = 1.5              # seconds between two commands to modules
VERSION_RETRY = 10.0           # ask a module again after this long without an answer, then after twice as long ...
VERSION_RETRY_MAX = 120.0      # ... and so on up to this
AWAKE_SECONDS = 300.0          # a module heard within this time is awake and can take a command
SEARCH_DEFAULT, SEARCH_MAX = 900, 3600
STRANGERS_KEPT = 200
STICK_FILE = "stick.json"      # address and access code of a stick on the network; missing for a stick on USB


class Refused(Exception):
    """A request that cannot be carried out as given."""

    def __init__(self, error, status=409, **extra):
        super().__init__(error)
        self.status = status
        self.body = dict(extra, ok=False, error=error)


def need_confirm(body, what):
    if body.get("confirm") is not True:
        raise Refused(what + " must be confirmed", needs_confirm=True)


class Service:
    def __init__(self, store, radio=None, *, demo=False, clock=time.time, backends=None):
        self.store, self.radio, self.demo, self.clock = store, radio, demo, clock
        self._backends = backends or {}                            # "stick" and "gateway": how to make each
        self._gateway_line = None                                  # how the gateway read last was reached
        self.lock = threading.RLock()
        self.plant = inventory.Plant.from_dict(store.read("plant.json") or {})
        self.versions = store.read("versions.json") or {}          # serial -> version text
        self.settings = store.read("settings.json") or {}
        self.loss = LossSetting(store.read("signal_loss.json"), self.settings.get("signal_loss"))
        self.history = HistoryDB(store.path("history.sqlite"), clock=clock)
        self.comparison = Comparison(self.history, clock=clock)
        self.live = Live(store.read("energy.json"), save=lambda state: store.write("energy.json", state),
                         recorder=self.history, clock=clock)
        try:
            self.live.restore(*self.history.recent(86400))
        except Exception:                                          # noqa: BLE001 - charts start empty then
            pass
        self.unassigned = {}                                       # serial -> latest values of modules without a label
        self.strangers = []                                        # modules that asked to join and are not registered
        self.search = None                                         # {"until", "strangers", "started"}
        self.gateways = []                                         # result of the last read of an old gateway
        self.started = clock()
        self._labels = {}
        self._asked = {}                                           # short id -> when to ask for its version again, tries
        self._asked_at = 0.0
        self._stop = threading.Event()
        self._index()

    # ----------------------------------------------------------------------------------- running
    def start(self):
        if self.radio is not None:
            self.radio.start()
        threading.Thread(target=self._loop, name="service", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self.radio is not None:
            self.radio.stop()
        self.history.close()

    def _loop(self):
        while not self._stop.wait(1.0):
            try:
                self.tick()
            except Exception:                                      # noqa: BLE001 - keep the service alive
                pass

    def tick(self):
        now = self.clock()
        if self.demo:
            self._demo_values(now)
        self.live.tick(now)
        if self.radio is None:
            return
        if self.search and now >= self.search["until"]:
            self.search_stop()
        self._ask_versions()
        self._ask_loss_setting()

    def _index(self):
        self._labels = {module.serial: module.label for module in self.plant.modules()}

    # ----------------------------------------------------------------------------------- from the radio
    def on_samples(self, short_id, module, samples, record):
        if module is None:
            return
        newest = max(samples, key=lambda sample: sample.when)
        generation = measure.generation_of(self.versions.get(module.serial, ""))
        reading = newest.reading(generation)
        values = {"vin": round(reading["vin"], 2), "vout": round(reading["vout"], 1), "pwm": reading["duty"],
                  "temp": None if reading["temperature"] is None else round(reading["temperature"], 1),
                  "rssi": reading["link"], "status": reading["status"], "flags": reading["state"],
                  "short_id": short_id, "ts": self.clock(), "heard_dbm": record.rssi,
                  "iin": None, "pin": None}
        if generation is not None:                                 # without the version the current scale is unknown
            values["iin"], values["pin"] = round(reading["iin"], 3), round(reading["pin"], 2)
        label = self._labels.get(module.serial)
        if label is not None:
            self.live.update(label, values)
        else:
            self.unassigned[module.serial] = values

    def on_text(self, short_id, text):
        text = text.strip()
        with self.radio.hold() as coordinator:
            module = coordinator.modules.get(short_id)
        if module is None:
            return
        setting = loss.read(text)
        if setting is not None:
            if self.loss.heard(module.serial, setting, self.clock()):
                self.store.write("signal_loss.json", self.loss.known)
            return
        if measure.generation_of(text) is None:
            return
        if self.versions.get(module.serial) != text:
            self.versions[module.serial] = text
            self.store.write("versions.json", self.versions)

    def on_stranger(self, serial, short_id, pan):
        self.strangers = [s for s in self.strangers if s["serial"] != serial][-STRANGERS_KEPT + 1:]
        self.strangers.append({"serial": serial, "seen": self.clock(), "network": "%04X" % (pan or 0)})

    def _ask_versions(self):
        """Ask one module at a time for its version; the scale of its current reading depends on it."""
        now = time.monotonic()
        if now - self._asked_at < VERSION_GAP:
            return
        with self.radio.hold() as coordinator:
            if not coordinator.active:
                return
            for short_id, module in coordinator.modules.items():
                if module.address is None or module.serial in self.versions:
                    continue
                due, tries = self._asked.get(short_id, (now, 0))
                if now < due:
                    continue
                self._asked_at = now
                self._asked[short_id] = now + min(VERSION_RETRY * 2 ** tries, VERSION_RETRY_MAX), min(tries + 1, 8)
                coordinator.ask(short_id, "Version")
                return

    def _ask_loss_setting(self):
        """Read, and if the user chose so change, what the modules of the plant do without a network."""
        now, wall = time.monotonic(), self.clock()
        if self.search or now - self._asked_at < VERSION_GAP:
            return
        with self.radio.hold() as coordinator:
            if not coordinator.active:
                return
            awake = {module.serial: short_id for short_id, module in coordinator.modules.items()
                     if module.serial in self._labels and module.serial in self.versions and
                     module.address is not None and module.heard is not None and wall - module.heard <= AWAKE_SECONDS}
            found = self.loss.next(awake)
            if found is not None:
                self._asked_at = now
                coordinator.ask(awake[found[0]], found[1])

    # ----------------------------------------------------------------------------------- reading
    def state(self):
        now = self.clock()
        with self.live.lock:
            modules = {label: dict(values) for label, values in self.live.modules.items()}
        reporting = sum(1 for values in modules.values() if is_fresh(values, now))
        out = {"mode": "demo" if self.demo else self.via, "connected": self.demo, "last_poll": now,
               "modules": modules, "module_count": reporting, "modules_total": len(self._labels),
               "total_power_w": round(self.live.power(now), 1), "energy": self.live.counters(),
               "gateway": {}, "pv_on": True}
        if self.radio is not None:
            with self.radio.hold() as coordinator:
                info = coordinator.info()
            out["connected"] = self.radio.connected
            out["pv_on"] = info["power_on"]
            out["gateway"] = {"mac": coordinator.own_serial, "version": info["stick"], "channel": info["channel"],
                              "sending": info["active"], "armed": info["armed"], "configured": info["configured"],
                              "error": None if self.radio.connected else self.radio.error}
        return out

    def radio_summary(self):
        """State of the network in a few values, for the main view."""
        if self.radio is None:
            return {"pv_on": True if self.demo else None, "sending": False, "demo": self.demo}
        with self.radio.hold() as coordinator:
            info = coordinator.info()
        confirmed = info["power_confirmed"] if info["active"] else None
        return {"pv_on": confirmed if isinstance(confirmed, bool) else None, "pv_wanted": info["power_on"],
                "sending": info["active"], "armed": info["armed"], "searching": info["searching"],
                "seated": len(info["seated"]), "counters": info["stats"]}

    def history_points(self):
        with self.live.lock:
            return {"energy": self.live.counters(), "history": self.live.history[-720:]}

    def module_history(self, label):
        with self.live.lock:
            points = list(self.live.module_history.get(label, []))
        return {"label": label, "points": [[t, w] for t, w in points[-720:]]}

    def topology(self):
        """Who reaches the coordinator through whom: label -> parent label, "@coordinator" or ""."""
        if self.radio is None:
            return {"gateway_mac": "", "parents": {}}
        with self.radio.hold() as coordinator:
            own, identity = coordinator.own_serial, coordinator.identity
            placed = {module.address: module.serial for module in coordinator.modules.values() if module.address}
        parents = {}
        for address, serial in placed.items():
            label = self._labels.get(serial)
            if label is None or identity is None:
                continue
            above = tree.parent(identity.fanout, address)
            if above == tree.ROOT:
                parents[label] = "@" + own
            else:
                parents[label] = self._labels.get(placed.get(above), "")
        for label in self._labels.values():
            parents.setdefault(label, "")
        return {"gateway_mac": own, "parents": parents}

    def nodes(self):
        """Radio details of every module, by label; modules without a label by serial number."""
        if self.radio is None:
            return {"nodes": {}}
        now = self.clock()
        with self.radio.hold() as coordinator:
            identity = coordinator.identity
            rows = [(short_id, module.serial, module.found, module.address, module.heard, module.rssi)
                    for short_id, module in coordinator.modules.items()]
        nodes = {}
        for short_id, serial, found, address, heard, rssi in rows:
            depth = None
            if address and identity:
                depth, at = 0, address
                while at not in (None, tree.ROOT):
                    at, depth = tree.parent(identity.fanout, at), depth + 1
            nodes[self._labels.get(serial, serial)] = {
                "serial": serial, "short_id": short_id, "found": found, "address": address, "depth": depth,
                "heard_dbm": rssi, "age_s": None if heard is None else round(now - heard, 1),
                "version": self.versions.get(serial), "assigned": serial in self._labels}
        return {"nodes": nodes}

    def day(self, date, bin_seconds=300):
        """Power of every module over one day, from the history database."""
        import re
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(date or "")):
            raise Refused("date must look like 2026-12-31", 400)
        try:
            found = self.history.day(date, max(60, min(3600, int(bin_seconds))))
        except ValueError:
            raise Refused("date must look like 2026-12-31", 400)
        found = found or {"date": date, "bin_s": bin_seconds, "t": [], "modules": {}, "energy_wh": {}}
        return dict(found, sections=self.sections())

    def days(self):
        return {"dates": self.history.dates(), "db": self.history.status()}

    def compare(self):
        """Modules that have delivered less than the others of their roof section for days."""
        return self.comparison.run(self.plant, self.sections())

    def sections(self):
        """Where the user split a string into roof sections: "input.string" -> positions."""
        saved = self.settings.get("sections") or {}
        return {str(key): sorted(int(x) for x in cuts) for key, cuts in saved.items() if isinstance(cuts, list)}

    def save_sections(self, key, cuts):
        import re
        key = str(key or "")
        try:
            cuts = sorted({int(x) for x in (cuts or []) if 0 < int(x) < 1000})
        except (TypeError, ValueError):
            raise Refused("positions must be numbers", 400)
        if not re.fullmatch(r"\d+\.\d+", key):
            raise Refused("key must be input.string, e.g. 1.2", 400)
        sections = dict(self.settings.get("sections") or {})
        if cuts:
            sections[key] = cuts
        else:
            sections.pop(key, None)
        self.settings["sections"] = sections
        self.store.write("settings.json", self.settings)
        return {"ok": True, "key": key, "splits": cuts}

    # ----------------------------------------------------------------------------------- inventory
    def inventory(self):
        form = inventory.to_form(self.plant)
        form["exists"] = bool(self._labels)
        return form

    def check_id(self, value):
        try:
            serial, code = labels.identify(value, self.plant.prefix or self._known_prefix())
        except labels.NotAModule as reason:
            return {"ok": False, "mac": None, "barcode": None, "error": str(reason)}
        return {"ok": True, "mac": serial, "barcode": code, "error": None}

    def _known_prefix(self):
        if self.radio is None:
            return ""
        with self.radio.hold() as coordinator:
            return inventory.common_prefix([m.serial for m in coordinator.modules.values()]) or ""

    def save_inventory(self, form):
        plant, problems = inventory.from_form(form, self.plant.prefix or self._known_prefix())
        if problems:
            return {"ok": False, "errors": problems}
        before = set(self._labels)
        with self.lock:
            self.plant = plant
            self._index()
            self.store.write("plant.json", plant.to_dict())
        self.live.forget(set(self._labels.values()))
        self.loss.forget(before - set(self._labels))
        for serial in self._labels:
            self.unassigned.pop(serial, None)
        if self.radio is not None:
            with self.radio.hold() as coordinator:
                for serial in before - set(self._labels):
                    coordinator.forget(serial)
                for serial in self._labels:
                    coordinator.register(serial, found=False)
        return {"ok": True, "saved": True, "module_count": len(self._labels)}

    def import_inventory(self, text, apply=False):
        try:
            form = inventory.form_from_controller_file(str(text or ""))
        except ValueError as reason:
            return {"ok": False, "errors": [{"field": "xml", "error": str(reason)}]}
        plant, problems = inventory.from_form(form, self.plant.prefix or self._known_prefix())
        if problems:
            return {"ok": False, "errors": problems, "inventory": form}
        if not apply:
            return {"ok": True, "preview": True, "inventory": inventory.to_form(plant),
                    "module_count": len(plant.modules())}
        return dict(self.save_inventory(form), imported=True)

    # ----------------------------------------------------------------------------------- switching
    def set_power(self, body):
        on = body.get("on")
        if not isinstance(on, bool):
            raise Refused("on must be true or false", 400)
        need_confirm(body, "switching the modules")
        if self.radio is None:
            return {"ok": True, "demo": True, "on": on}
        with self.radio.hold() as coordinator:
            if not coordinator.active:
                raise Refused("not_sending")
            coordinator.set_power(on)
            return {"ok": True, "on": on, "confirmed": coordinator.power_confirmed is on}

    def set_loss_mode(self, mode):
        """Choose what the modules do when the network disappears.  The caller has asked for confirmation."""
        self.loss.choose(mode)
        self.settings["signal_loss"] = mode
        self.store.write("settings.json", self.settings)

    def loss_table(self):
        return [dict(self.loss.state(serial), module=label) for serial, label in self._labels.items()]

    def set_sending(self, body):
        if self.radio is None:
            raise Refused("no_radio")
        self._stick_only()
        if body.get("on") is not True:
            need_confirm(body, "switching sending off")
        with self.radio.hold() as coordinator:
            done, reason = coordinator.switch(body.get("on") is True, confirm=body.get("confirm") is True,
                                              takeover=body.get("takeover") is True)
            if not done:
                raise Refused(reason, needs_confirm=reason == "needs_confirm")
            return {"ok": True, "state": reason, "coordinator": coordinator.info()}

    # ----------------------------------------------------------------------------------- setting up
    def setup(self):
        """Where the installation stands, for the setup assistant."""
        out = {"demo": self.demo, "via": None if self.radio is None else self.via,
               "inventory": {"modules": len(self._labels)},
               "search": self.search_status(), "strangers": list(self.strangers),
               "gateways": [self._gateway_summary(g) for g in self.gateways]}
        if self.radio is not None:
            out["stick"] = self.radio.status()
            out["identity"] = self.identity()
            with self.radio.hold() as coordinator:
                modules = list(coordinator.modules.values())
            out["modules"] = {"registered": len(modules), "found": sum(1 for m in modules if m.found),
                              "placed": sum(1 for m in modules if m.address is not None),
                              "unassigned": sum(1 for m in modules if m.serial not in self._labels)}
        return out

    def identity(self):
        with self.radio.hold() as coordinator:
            identity = coordinator.identity
        if identity is None:
            return {"known": False}
        described = identity.to_dict()
        described.update(known=True, key=None, key_set=identity.key is not None)
        return described

    def reveal_key(self, body):
        need_confirm(body, "showing the network key")
        with self.radio.hold() as coordinator:
            identity = coordinator.identity
        if identity is None or identity.key is None:
            raise Refused("no_network")
        return {"ok": True, "key": identity.key.hex().upper()}

    def _use(self, identity):
        self._stick_only()
        with self.radio.hold() as coordinator:
            if coordinator.active:
                raise Refused("switch sending off before changing the network")
            coordinator.set_identity(identity)
        self.radio.save()

    def new_identity(self, body):
        """A network of our own, for a plant that never had a gateway or shall start over."""
        need_confirm(body, "creating a network identity")
        try:
            identity = Identity.fresh(int(body.get("channel") or 22))
        except (TypeError, ValueError) as reason:
            raise Refused(str(reason), 400)
        self._use(identity)
        return dict(self.identity(), ok=True)

    def enter_identity(self, body):
        need_confirm(body, "entering a network identity")
        try:
            identity = Identity(channel=int(body.get("channel")), pan=int(str(body.get("pan")), 16),
                                key=bytes.fromhex(str(body.get("key") or "")))
        except (TypeError, ValueError) as reason:
            raise Refused(str(reason), 400)
        self._use(identity)
        return dict(self.identity(), ok=True)

    def read_gateway(self, body, line_factory=None):
        """Read identity and module list from the gateway the plant used so far.  Changes nothing on it."""
        if self.via == "gateway":                                  # the line is in use; the session knows it all
            with self.radio.hold() as session:
                if not session.active:
                    raise Refused("the gateway does not answer")
                self.gateways = [reader.Gateway(session.address, session.own_serial, session.version,
                                                session.identity, [(short_id, module.serial, module.found) for
                                                                   short_id, module in sorted(session.modules.items())])]
            return {"ok": True, "gateways": [self._gateway_summary(g) for g in self.gateways]}
        host, device = str(body.get("host") or "").strip(), str(body.get("device") or "").strip()
        try:
            if line_factory is not None:
                line, self._gateway_line = line_factory(), {"device": "test"}
            elif host:
                self._gateway_line = {"host": host, "port": int(body.get("port") or 2255)}
                line = reader.TcpLine(host, self._gateway_line["port"])
            elif device:
                self._gateway_line = {"device": device, "baud": int(body.get("baud") or 38400)}
                line = reader.SerialLine(device, self._gateway_line["baud"])
            else:
                raise Refused("device or host is needed", 400)
        except (OSError, ValueError, ImportError) as reason:
            raise Refused("cannot open the line: %s" % reason)
        try:
            self.gateways = reader.read_all(line)
        except reader.NoAnswer as reason:
            raise Refused(str(reason))
        finally:
            if hasattr(line, "close"):
                line.close()
        if not self.gateways:
            raise Refused("no gateway answered on this line")
        return {"ok": True, "gateways": [self._gateway_summary(g) for g in self.gateways]}

    @staticmethod
    def _gateway_summary(gateway):
        identity = gateway.identity
        return {"address": "%04X" % gateway.address, "serial": gateway.serial, "version": gateway.version,
                "channel": identity.channel, "pan": "%04X" % identity.pan, "key_set": identity.key is not None,
                "modules": len(gateway.modules), "joined": sum(1 for m in gateway.modules if m[2]),
                "list": [{"short_id": short_id, "serial": serial, "joined": joined,
                          "barcode": labels.code_of(serial)} for short_id, serial, joined in gateway.modules]}

    def adopt_gateway(self, body):
        """Continue the network of the gateway read before: same identity, same modules, same short ids."""
        need_confirm(body, "taking over the network of the gateway")
        wanted = str(body.get("address") or "").upper()
        gateway = next((g for g in self.gateways if "%04X" % g.address == wanted), None) if wanted else \
            (self.gateways[0] if len(self.gateways) == 1 else None)
        if gateway is None:
            raise Refused("read the gateway first" if not self.gateways else "choose a gateway")
        if self.via == "gateway":                                  # from now on the stick shall run the network
            self._switch_to(self._make("stick"))
        self._use(gateway.identity)
        with self.radio.hold() as coordinator:
            coordinator.modules.clear()
            for short_id, serial, joined in gateway.modules:
                coordinator.register(serial, short_id, found=joined)
        self.radio.save()
        prefix = inventory.common_prefix([serial for _short_id, serial, _joined in gateway.modules])
        if prefix and not self.plant.prefix:
            self.plant.prefix = prefix
            self.store.write("plant.json", self.plant.to_dict())
        return {"ok": True, "modules": len(gateway.modules), "identity": self.identity()}

    def use_gateway(self, body):
        """Keep the plant on the gateway read before: Pharos fetches the values from it and switches through it."""
        need_confirm(body, "running the plant through its gateway")
        wanted = str(body.get("address") or "").upper()
        gateway = next((g for g in self.gateways if "%04X" % g.address == wanted), None) if wanted else \
            (self.gateways[0] if len(self.gateways) == 1 else None)
        if gateway is None or self._gateway_line is None:
            raise Refused("read the gateway first" if not self.gateways else "choose a gateway")
        if self.via == "gateway":
            return {"ok": True, "via": "gateway", "modules": len(gateway.modules)}
        if self.radio is not None:
            with self.radio.hold() as coordinator:
                if coordinator.active or coordinator.armed:
                    raise Refused("switch sending off first: only one device may run the network")
        settings = dict(self._gateway_line, address="%04X" % gateway.address)
        radio = self._make("gateway", settings)
        with radio.hold() as session:                              # show the modules before the first answer
            session.identity = gateway.identity
            session.modules = {short_id: Module(serial, joined) for short_id, serial, joined in gateway.modules}
        self._switch_to(radio)
        radio.save()
        prefix = inventory.common_prefix([serial for _short_id, serial, _joined in gateway.modules])
        if prefix and not self.plant.prefix:
            self.plant.prefix = prefix
            self.store.write("plant.json", self.plant.to_dict())
        return {"ok": True, "via": "gateway", "modules": len(gateway.modules)}

    def gateway_passive(self, body, line_factory=None):
        """Tell the gateway read before to stop running the network (``passive`` true) or to run it again.

        With the stick waiting to take over, this hands the plant over without unplugging the gateway.
        """
        passive = body.get("passive")
        if not isinstance(passive, bool):
            raise Refused("passive must be true or false", 400)
        need_confirm(body, "changing what the gateway does")
        self._stick_only()                                         # a plant on its gateway would lose its network
        wanted = str(body.get("address") or "").upper()
        gateway = next((g for g in self.gateways if "%04X" % g.address == wanted), None) if wanted else \
            (self.gateways[0] if len(self.gateways) == 1 else None)
        if gateway is None or self._gateway_line is None:
            raise Refused("read the gateway first" if not self.gateways else "choose a gateway")
        try:
            line = line_factory() if line_factory is not None else open_line(self._gateway_line)
        except (OSError, ValueError, ImportError) as reason:
            raise Refused("cannot open the line: %s" % reason)
        try:
            talk = reader.Conversation(line)
            channel, now = reader.set_passive(talk, gateway.address, passive)
            kept = reader.keep_settings(talk, gateway.address)     # survives a power cut, or says it does not
        except reader.NoAnswer as reason:
            raise Refused(str(reason))
        finally:
            if hasattr(line, "close"):
                line.close()
        return {"ok": True, "passive": now, "channel": channel, "kept": kept}

    def found_modules(self):
        """Registered modules for the assistant, with what is known about each."""
        nodes = self.nodes()["nodes"]
        rows = []
        for key, node in nodes.items():
            values = self.live.modules.get(key) if node["assigned"] else self.unassigned.get(node["serial"])
            rows.append(dict(node, label=key if node["assigned"] else "", barcode=labels.code_of(node["serial"]),
                             vin=(values or {}).get("vin"), pin=(values or {}).get("pin")))
        known = {row["serial"] for row in rows}
        return {"modules": sorted(rows, key=lambda row: row["short_id"]), "asking": [
            {"serial": s["serial"], "barcode": labels.code_of(s["serial"]), "seconds": int(self.clock() - s["seen"])}
            for s in sorted(self.strangers, key=lambda s: s["serial"]) if s["serial"] not in known]}

    def forget_module(self, body):
        need_confirm(body, "removing a module")
        serial = labels.clean_serial(body.get("serial"))
        if serial is None or serial in self._labels:
            raise Refused("only modules without a label can be removed here", 400)
        with self.radio.hold() as coordinator:
            removed = coordinator.forget(serial)
        self.unassigned.pop(serial, None)
        return {"ok": removed is not None}

    def search_start(self, body):
        """Open the network so that modules without one can join.  Runs for a limited time."""
        need_confirm(body, "starting a module search")
        self._stick_only()
        seconds = max(60, min(SEARCH_MAX, int(body.get("seconds") or SEARCH_DEFAULT)))
        strangers = body.get("everything_in_range") is True
        with self.radio.hold() as coordinator:
            if not coordinator.active:
                raise Refused("not_sending")
            coordinator.begin_search(strangers=strangers, only_new=body.get("only_new") is True)
        self.search = {"started": self.clock(), "until": self.clock() + seconds, "strangers": strangers}
        return dict(self.search_status(), ok=True)

    def search_accept(self, body):
        """Admit modules that asked for a network.  They get their place when they ask the next time."""
        need_confirm(body, "admitting modules")
        self._stick_only()
        serials = body.get("serials")
        wanted = {labels.clean_serial(serial) for serial in serials} if isinstance(serials, list) else set()
        if not wanted or not wanted <= {row["serial"] for row in self.strangers}:
            raise Refused("only modules that asked for a network can be admitted", 400)
        with self.radio.hold() as coordinator:
            admitted = {serial for serial in sorted(wanted) if coordinator.register(serial, found=False) is not None}
        self.strangers = [row for row in self.strangers if row["serial"] not in admitted]
        return {"ok": admitted == wanted, "admitted": len(admitted)}

    def search_stop(self):
        self.search = None
        if self.radio is not None:
            with self.radio.hold() as coordinator:
                coordinator.end_search()
        return dict(self.search_status(), ok=True)

    def search_status(self):
        if not self.search:
            return {"running": False}
        return {"running": True, "everything_in_range": self.search["strangers"],
                "seconds_left": max(0, int(self.search["until"] - self.clock())),
                "seconds_run": int(self.clock() - self.search["started"])}

    # ----------------------------------------------------------------------------------- stick or gateway
    @property
    def via(self):
        """What runs the radio network: "radio" (the stick) or "gateway"."""
        return "gateway" if getattr(self.radio, "kind", "") == "gateway" else "radio"

    def _stick_only(self):
        if self.via == "gateway":
            raise Refused("gateway_mode")

    def choose_stick(self, body):
        """Use the stick at ``host`` on the network, or the one on USB when ``host`` is empty."""
        self._stick_only()
        host, code = str(body.get("host") or "").strip(), str(body.get("code") or "")
        saved = self.store.read(STICK_FILE) or {}
        if host and not code and host == saved.get("host"):
            code = saved.get("code") or ""                         # unchanged: the interface never gets to see it
        with self.radio.hold() as coordinator:
            if coordinator.active or coordinator.armed:
                raise Refused("switch sending off first: only one device may run the network")
        if host:
            try:
                remote = netstick.Remote(host, code)
            except ValueError:
                raise Refused("invalid host", 400)
            old = self.radio.driver                                # the stick takes one connection at a time
            if old is not None:
                old.release(True)
            try:
                found = remote.find()
            finally:
                if old is not None:
                    old.release(False)
            if found["state"] in ("none", "error"):
                raise Refused(found.get("error") or "the stick does not answer")
            self.store.write(STICK_FILE, {"host": host, "code": code}, private=True)
        elif saved:
            self.store.write(STICK_FILE, {}, private=True)
        self._switch_to(self._make("stick"))
        return {"ok": True, "host": host or None}

    def _make(self, kind, *arguments):
        if kind not in self._backends:
            raise Refused("this installation cannot switch to %s" % kind)
        return self._backends[kind](*arguments)

    def _switch_to(self, radio):
        old, self.radio = self.radio, radio
        if old is not None:
            old.stop()
            old.coordinator.listener.changed = lambda: None        # nothing of the old one is saved any more
        radio.start()

    # ----------------------------------------------------------------------------------- housekeeping
    RESTART_CODE = 75                                              # systemd starts the service again on this code

    def restart(self):
        """End the process shortly; the service manager starts it again."""
        def leave():
            time.sleep(0.5)
            self.stop()
            import os
            os._exit(self.RESTART_CODE)
        threading.Thread(target=leave, name="restart", daemon=True).start()
        return {"ok": True, "restarting": True}

    def erase(self):
        """Forget the plant, its network and its measurements."""
        import os
        if self.radio is not None:
            with self.radio.hold() as coordinator:
                coordinator.switch(False)
        self.history.close()
        removed = []
        for name in ("plant.json", "network.json", "versions.json", "energy.json", "settings.json",
                     "signal_loss.json", "history.sqlite", "history.sqlite-wal", "history.sqlite-shm"):
            try:
                os.remove(self.store.path(name))
                removed.append(name)
            except OSError:
                pass
        return {"ok": True, "removed": removed}

    # ----------------------------------------------------------------------------------- demo
    def _demo_values(self, now):
        """Made-up values, so the interface can be looked at without hardware."""
        if not self._labels:
            self.plant = demo_plant()
            self._index()
        sun = max(0.0, math.sin((now % 86400) / 86400.0 * math.pi))
        for i, (serial, label) in enumerate(self._labels.items()):
            self.loss.heard(serial, loss.Setting(self.loss.mode != "off", True), now)
            vin = 34.0 + 3.0 * math.sin(now / 60.0 + i)
            iin = max(0.0, 8.0 * (0.25 + 0.75 * sun) + 0.4 * math.sin(now / 17.0 + i * 1.7))
            self.live.update(label, {"vin": round(vin, 2), "vout": round(vin - 0.4, 1), "iin": round(iin, 3),
                                     "pin": round(vin * iin, 2), "pwm": 255, "temp": round(24 + 6 * sun + i % 3, 1),
                                     "rssi": 120 + (i * 13) % 100, "status": 0x64, "flags": 0, "short_id": 2 + i,
                                     "ts": now, "heard_dbm": -60 - i})


def demo_plant():
    serial = "AABBCC40000001%02X"
    rows = [inventory.String("String %s" % name, [inventory.Module("%s%d" % (name, n + 1), serial % (row * 16 + n))
                                                    for n in range(11)]) for row, name in enumerate("AB")]
    return inventory.Plant("Demo", [inventory.Input("Input 1", rows)], "AABBCC")
