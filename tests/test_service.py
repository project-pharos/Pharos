"""The service from first start to running plant, on an in-memory stick."""
import contextlib
import os
import stat
import types

import pytest

from bench import Bench
from pharos.app import service as service_module
from pharos.app.radio import Radio
from pharos.app.service import Refused, Service
from pharos.plant.store import Store
from pharos.wire import mac, measure, packets, tree
from test_wired import KEY, FakeGateway

SERIAL = "AABBCC40000000%02X"
PAN = 0x4D4D


class Plant:
    """Service + radio + in-memory stick, with helpers that play the modules."""

    def __init__(self, directory):
        self.store = Store(str(directory))
        self.bench = Bench()
        self.wall = [1_800_000_000.0]
        self.service = None
        self.radio = Radio(self.store, lambda *a: self.service.on_samples(*a), lambda *a: self.service.on_text(*a),
                           lambda *a: self.service.on_stranger(*a), finder=lambda **kw: {"state": "none"},
                           coordinator_options={"now": self.bench.now, "wall": lambda: self.wall[0]})
        self.c = self.radio.coordinator
        self.c._write = self.c.outbox._write = self.bench.write
        self.bench.host = self.c
        self.service = Service(self.store, self.radio, clock=lambda: self.wall[0])
        self.c.port_opened()
        self.seconds(2)

    def seconds(self, amount):
        for _ in range(int(amount)):
            self.bench.seconds(1)
            self.wall[0] += 1
            self.service.tick()

    def sent(self, key, since=0):
        return [mac.parse(frame, key, with_check=False) for slot, frame in self.bench.sent if slot >= since]

    def join(self, number, pan, key):
        request = packets.JoinRequest(SERIAL % number, tree.ROOT, number)
        self.bench.hear(mac.build(request.pack(), seq=1, dst_pan=pan, key=key, counter=1,
                                  dst=mac.Route(tree.ROOT, 0, tree.ROOT, number)))

    def report(self, number, address, second, pan, key, counter):
        entry = bytes([second]) + (0x20).to_bytes(2, "big") + bytes([255, 0]) + \
            (0x2D0 << 28 | 0x190 << 12 | 0x100).to_bytes(5, "big")
        body = bytes([measure.FORM_SERIES, 0x09, 0x00, 0xF0, 0x40]) + entry + bytes([0xFF] + [0] * 9) * 5 + b"\x00"
        self.bench.hear(mac.build(packets.Data(packets.OP_REPORT, body, sender=address).pack(), seq=2, dst_pan=0,
                                  src_pan=pan, key=key, counter=counter,
                                  dst=mac.Route(tree.ROOT, address, tree.ROOT, number)))


def form(numbers, prefix_labels="A"):
    return {"name": "Home", "mppts": [{"comments": "Input 1", "strings": [{"comments": "String A", "modules": [
        {"label": "%s%d" % (prefix_labels, i + 1), "id": SERIAL % n} for i, n in enumerate(numbers)]}]}]}


def test_existing_plant_is_taken_over_from_its_gateway(tmp_path):
    plant = Plant(tmp_path)
    service = plant.service
    assert service.setup()["identity"] == {"known": False} and service.state()["module_count"] == 0
    gateway = FakeGateway(table={n: (SERIAL % n, True) for n in (3, 4, 5)})
    with pytest.raises(Refused):
        service.adopt_gateway({"confirm": True})                               # nothing read yet
    read = service.read_gateway({}, line_factory=lambda: gateway)
    assert read["gateways"][0]["modules"] == 3 and read["gateways"][0]["key_set"] and "key" not in read["gateways"][0]
    with pytest.raises(Refused) as refusal:
        service.adopt_gateway({})
    assert refusal.value.body["needs_confirm"]
    assert service.adopt_gateway({"confirm": True})["modules"] == 3
    identity = service.identity()
    assert (identity["channel"], identity["pan"], identity["key_set"], identity["key"]) == (22, "4D4D", True, None)
    assert service.reveal_key({"confirm": True})["key"] == KEY.hex().upper()
    assert plant.bench.channel == 22                                           # stick retuned to the plant's channel
    saved = service.save_inventory(form((3, 4, 5)))
    assert saved["ok"] and service.inventory()["mppts"][0]["strings"][0]["modules"][0]["label"] == "A1"
    # the network file holds the key: owner only
    mode = stat.S_IMODE(os.stat(plant.store.path("network.json")).st_mode)
    assert mode == 0o600 and plant.store.read("network.json")["modules"]["3"] == {"serial": SERIAL % 3, "found": True}

    with pytest.raises(Refused) as refusal:
        service.set_sending({"on": True})
    assert refusal.value.body["needs_confirm"]
    assert service.set_sending({"on": True, "confirm": True})["state"] == "on"
    plant.seconds(5)
    plant.join(3, PAN, KEY)
    plant.seconds(9)
    plant.report(3, 2, 10, PAN, KEY, 5)
    state = service.state()
    assert state["gateway"]["sending"] and state["modules"]["A1"]["vin"] == 36.0
    assert state["modules"]["A1"]["pin"] is None and state["total_power_w"] == 0   # version unknown: no current yet
    plant.seconds(12)                                                          # the service asks for the version
    asked = [packets.Data.unpack(f.body) for f in plant.sent(KEY) if packets.kind_of(f.body) == packets.DATA]
    assert [d.body for d in asked] == [b"^00Version\r\x00"]
    plant.bench.hear(mac.build(packets.Data(packets.OP_TEXT_REPLY, b"Module Version X1 (41)\r\x00", sender=2).pack(),
                               seq=3, dst_pan=0, src_pan=PAN, key=KEY, counter=6,
                               dst=mac.Route(tree.ROOT, 2, tree.ROOT, 3)))
    plant.report(3, 2, 12, PAN, KEY, 7)
    state = service.state()
    assert state["modules"]["A1"]["pin"] == pytest.approx(36.0 * 1.28) and state["module_count"] == 1
    assert state["total_power_w"] == pytest.approx(46.1) and plant.store.read("versions.json")
    assert service.topology()["parents"] == {"A1": "@" + plant.c.own_serial, "A2": "", "A3": ""}
    node = service.nodes()["nodes"]["A1"]
    assert (node["short_id"], node["address"], node["depth"], node["version"]) == (3, 2, 1, "Module Version X1 (41)")

    with pytest.raises(Refused):
        service.set_power({"on": False})
    assert service.set_power({"on": False, "confirm": True})["ok"]
    plant.seconds(9)
    assert service.state()["pv_on"] is False and plant.c.power_confirmed is False
    assert gateway.requests and all(opcode != 0x0B00 for _a, opcode, _b in gateway.requests)

    # a restart finds everything again
    again = Plant(tmp_path)
    assert again.service.identity()["pan"] == "4D4D" and again.c.wanted and not again.c.power_on
    assert again.service.inventory()["exists"] and again.c.modules[3].serial == SERIAL % 3
    again.seconds(11)
    assert again.c.active and again.c.epoch == plant.c.epoch + 1


def test_new_plant_gets_its_own_network_and_finds_its_modules(tmp_path):
    plant = Plant(tmp_path)
    service = plant.service
    with pytest.raises(Refused):
        service.new_identity({"channel": 22})
    created = service.new_identity({"channel": 22, "confirm": True})
    assert created["known"] and created["key_set"] and created["pan"] not in ("0000", "FFFF", "4321")
    key = bytes.fromhex(service.reveal_key({"confirm": True})["key"])
    pan = int(created["pan"], 16)
    assert service.check_id("4-1K")["ok"] is False                             # a sticker code needs the prefix
    assert service.save_inventory(form((1, 2)))["ok"] and service.check_id(SERIAL % 9)["ok"]
    code = service.check_id(SERIAL % 1)["barcode"]
    assert service.check_id(code)["mac"] == SERIAL % 1
    with pytest.raises(Refused):
        service.search_start({"confirm": True})                                # needs sending
    service.set_sending({"on": True, "confirm": True})
    plant.seconds(5)
    assert service.search_start({"confirm": True, "seconds": 120})["running"]
    plant.seconds(9)
    start = plant.bench.slot
    request = packets.SearchRequest(SERIAL % 1, 2, 1, 0, 0x1111)
    plant.bench.hear(mac.build(packets.Data(packets.OP_SEARCH_REQUEST, request.pack(), sender=2, seq=4).pack(), seq=3,
                               dst_pan=0, src_pan=mac.SEARCH_PAN, dst=mac.Route(tree.ROOT, 2, tree.ROOT, 0)))
    stranger = packets.SearchRequest(SERIAL % 77, 13, 1, 0, 0x1111)
    plant.bench.hear(mac.build(packets.Data(packets.OP_SEARCH_REQUEST, stranger.pack(), sender=13, seq=5).pack(),
                               seq=4, dst_pan=0, src_pan=mac.SEARCH_PAN, dst=mac.Route(tree.ROOT, 13, tree.ROOT, 0)))
    plant.seconds(9)
    grants = [packets.SearchGrant.unpack(packets.Data.unpack(f.body).body) for f in plant.sent(None, since=start)
              if f.body and packets.kind_of(f.body) == packets.DATA and
              packets.Data.unpack(f.body).opcode == packets.OP_SEARCH_GRANT]
    assert [(g.serial, g.pan, g.channel, g.key) for g in grants] == [(SERIAL % 1, pan, 22, key)]
    assert [s["serial"] for s in service.setup()["strangers"]] == [SERIAL % 77]
    asking = service.found_modules()["asking"]
    assert [(a["serial"], a["barcode"]) for a in asking] == [(SERIAL % 77, service.check_id(SERIAL % 77)["barcode"])]
    with pytest.raises(Refused):
        service.search_accept({"serials": [SERIAL % 77]})                      # needs a confirmation
    with pytest.raises(Refused):
        service.search_accept({"serials": [SERIAL % 78], "confirm": True})     # never asked
    assert service.search_accept({"serials": [SERIAL % 77], "confirm": True}) == {"ok": True, "admitted": 1}
    assert service.found_modules()["asking"] == [] and plant.c.short_id_of(SERIAL % 77) is not None
    start = plant.bench.slot
    plant.bench.hear(mac.build(packets.Data(packets.OP_SEARCH_REQUEST, stranger.pack(), sender=13, seq=6).pack(),
                               seq=5, dst_pan=0, src_pan=mac.SEARCH_PAN, dst=mac.Route(tree.ROOT, 13, tree.ROOT, 0)))
    plant.seconds(9)
    assert [packets.SearchGrant.unpack(packets.Data.unpack(f.body).body).serial for f in plant.sent(None, since=start)
            if f.body and packets.kind_of(f.body) == packets.DATA and
            packets.Data.unpack(f.body).opcode == packets.OP_SEARCH_GRANT] == [SERIAL % 77]
    plant.seconds(120)
    assert not service.search_status()["running"] and not plant.c.searching     # ends by itself
    assert all(f.protected for f in plant.sent(key, since=plant.bench.slot - 800))


def test_inventory_rules_and_import(tmp_path):
    service = Plant(tmp_path).service
    bad = form((1, 1))
    bad["mppts"][0]["strings"][0]["modules"][1]["label"] = "A1"
    problems = service.save_inventory(bad)["errors"]
    assert {p["error"] for p in problems} == {"duplicate label", "duplicate module"}
    mixed = form((1, 2))
    mixed["mppts"][0]["strings"][0]["modules"][1]["id"] = "0D0E0F4000000002"
    assert not service.save_inventory(mixed)["ok"]
    xml = ('<?xml version="1.0"?><Data><Array Name="Roof" Gateways="1"><Subarray Comments="Input 1">'
           '<String Comments="East"><Module Type="X" Data="" Label="E1" ID="%s" /><Module Type="X" Data="" '
           'Label="E2" ID="%s" /></String></Subarray></Array></Data>' % (SERIAL % 1, SERIAL % 2))
    preview = service.import_inventory(xml)
    assert preview["preview"] and preview["module_count"] == 2 and not service.inventory()["exists"]
    assert service.import_inventory(xml, apply=True)["imported"] and service.inventory()["name"] == "Roof"
    assert service.import_inventory("<nonsense")["ok"] is False
    registered = service.found_modules()["modules"]
    assert [(m["label"], m["found"]) for m in registered] == [("E1", False), ("E2", False)]
    assert service.save_inventory(form((1,)))["ok"]                              # module 2 removed: forgotten
    assert [m["serial"] for m in service.found_modules()["modules"]] == [SERIAL % 1]


def test_demo_mode_shows_values_without_hardware(tmp_path):
    service = Service(Store(str(tmp_path)), None, demo=True)
    service.tick()
    state = service.state()
    assert state["mode"] == "demo" and state["module_count"] == 22 and state["total_power_w"] > 0
    assert service.set_power({"on": False, "confirm": True})["demo"]


def test_a_lost_version_answer_is_asked_for_again_soon(tmp_path, monkeypatch):
    """The power of a module is unknown until its version is, so the first repetitions come quickly."""
    asked, now = [], [1000.0]
    module = types.SimpleNamespace(serial=SERIAL % 3, address=2)
    coordinator = types.SimpleNamespace(active=True, modules={3: module},
                                        ask=lambda short_id, text: asked.append((now[0] - 1000.0, short_id, text)))
    service = Service(Store(str(tmp_path)))
    service.radio = types.SimpleNamespace(hold=lambda: contextlib.nullcontext(coordinator))
    monkeypatch.setattr(service_module, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    for _ in range(600):
        service._ask_versions()
        now[0] += 1
    assert [at for at, *_ in asked] == [0, 10, 30, 70, 150, 270, 390, 510]
    assert {row[1:] for row in asked} == {(3, "Version")}
    service.versions[SERIAL % 3] = "Module 1.0 (41)"
    now[0] += 1000
    service._ask_versions()
    assert len(asked) == 8                                 # known now
    service.history.close()


def test_a_network_created_during_a_scan_keeps_its_channel(tmp_path):
    from pharos.air.driver import Driver
    plant = Plant(tmp_path)
    driver = Driver(plant.c, "nowhere", opener=lambda name: None)

    def set_up(_seconds):                                        # somebody goes on with the assistant meanwhile
        if plant.c.identity is None:
            plant.service.new_identity({"channel": 15, "confirm": True})
        else:
            assert plant.c.switch(True, confirm=True) == (False, "stick_not_ready")
    driver._stop.wait = set_up
    driver.scan(channels=(11, 25, 26))
    assert plant.c.channel == plant.c.identity.channel == 15 and driver.scan_state["state"] == "done"
