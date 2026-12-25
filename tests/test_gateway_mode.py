"""The third way: the plant stays on its gateway and Pharos reads and switches through it."""
import time

import pytest

from pharos.app.gateway import GatewayRadio
from pharos.app.radio import Radio
from pharos.app.service import Refused, Service
from pharos.plant.store import Store
from pharos.wired import session
from test_session import SERIAL, record
from test_wired import KEY, FakeGateway


def wait(condition, seconds=4.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def plant(tmp_path):
    store = Store(str(tmp_path))
    gateway = FakeGateway(table={2 + i: (SERIAL % (2 + i), True) for i in range(3)})
    service = [None]

    def stick():
        return Radio(store, lambda *a: service[0].on_samples(*a), lambda *a: service[0].on_text(*a),
                     lambda *a: service[0].on_stranger(*a), finder=lambda **kw: {"state": "none"})

    def through_gateway(settings):
        return GatewayRadio(store, lambda *a: service[0].on_samples(*a), lambda *a: service[0].on_text(*a), settings,
                            opener=lambda settings: gateway, pause=0.01, retry=0.05)

    service[0] = Service(store, stick(), backends={"stick": stick, "gateway": through_gateway})
    yield service[0], gateway, store
    service[0].stop()


def form(labels):
    return {"name": "Home", "mppts": [{"comments": "Input 1", "strings": [{"comments": "String A", "modules": [
        {"label": label, "id": SERIAL % number} for label, number in labels]}]}]}


def test_plant_stays_on_its_gateway(plant):
    service, gateway, store = plant
    assert service.via == "radio"
    with pytest.raises(Refused):
        service.use_gateway({"confirm": True})                     # nothing read yet
    assert service.read_gateway({}, line_factory=lambda: gateway)["gateways"][0]["modules"] == 3
    with pytest.raises(Refused) as refusal:
        service.use_gateway({})
    assert refusal.value.body["needs_confirm"]
    assert service.use_gateway({"confirm": True}) == {"ok": True, "via": "gateway", "modules": 3}
    assert service.via == "gateway" and store.read("network.json")["via"]["kind"] == "gateway"
    assert wait(lambda: service.state()["connected"]) and service.state()["mode"] == "gateway"
    assert service.setup()["via"] == "gateway" and service.setup()["stick"]["state"] == "gateway"

    assert service.save_inventory(form([("A1", 2), ("A2", 3), ("A3", 4)]))["ok"]
    gateway.entries.append(session.Entry(session.KIND_MEASUREMENT, 3, 13, 0,
                                         record(vin=720, vout=400, iin=256, position=gateway.position)))
    assert wait(lambda: "A2" in service.state()["modules"])
    values = service.state()["modules"]["A2"]
    assert values["vin"] == 36.0 and values["pin"] is None         # the current scale needs the version first
    service.tick()                                                 # asks one module for its version
    assert wait(lambda: service.versions.get(SERIAL % 3) == "Module 1.0 (41)")
    gateway.entries.append(session.Entry(session.KIND_MEASUREMENT, 3, 13, 1,
                                         record(vin=720, vout=400, iin=256, position=gateway.position + 400)))
    assert wait(lambda: service.state()["modules"]["A2"]["pin"] == pytest.approx(36.0 * 1.28))
    assert service.nodes()["nodes"]["A2"]["address"] == 13 and service.topology()["parents"]["A2"].startswith("@")

    assert gateway.power == []                                     # reading never switches
    assert service.radio_summary()["pv_on"] is None                # and a gateway does not tell how it stands
    with pytest.raises(Refused):
        service.set_power({"on": False})
    assert service.set_power({"on": False, "confirm": True})["ok"]
    assert wait(lambda: gateway.power == [0]) and service.state()["pv_on"] is False
    assert wait(lambda: service.radio_summary()["pv_on"] is False)          # confirmed off must not read as "on"
    assert service.set_power({"on": True, "confirm": True}) == {"ok": True, "on": True, "confirmed": False}
    assert wait(lambda: gateway.power == [0, 1]) and wait(lambda: service.radio_summary()["pv_on"] is True)

    for refused in (lambda: service.set_sending({"on": True, "confirm": True}),
                    lambda: service.search_start({"confirm": True}),
                    lambda: service.new_identity({"confirm": True, "channel": 20}),
                    lambda: service.gateway_passive({"passive": True, "confirm": True})):
        with pytest.raises(Refused) as refusal:
            refused()
        assert refusal.value.body["error"] == "gateway_mode"


def test_gateway_mode_survives_a_restart_and_can_be_handed_to_the_stick(plant):
    service, gateway, store = plant
    service.read_gateway({}, line_factory=lambda: gateway)
    service.use_gateway({"confirm": True})
    assert wait(lambda: service.state()["connected"])
    saved = store.read("network.json")
    assert saved["via"] == {"device": "test", "address": "1201", "kind": "gateway"} and len(saved["modules"]) == 3
    assert saved["identity"]["key"] == KEY.hex().upper()

    assert service.read_gateway({})["gateways"][0]["joined"] == 3         # answered from the running session
    assert service.adopt_gateway({"confirm": True})["modules"] == 3
    assert service.via == "radio" and "via" not in store.read("network.json")

    with pytest.raises(Refused) as refusal:                                # the one change to a gateway: confirmed
        service.gateway_passive({"passive": True}, line_factory=lambda: gateway)
    assert refusal.value.body["needs_confirm"] and gateway.word == 22
    assert service.gateway_passive({"passive": True, "confirm": True}, line_factory=lambda: gateway) == \
        {"ok": True, "passive": True, "channel": 22, "kept": True}
    assert gateway.kept == 0x8016                                          # and stays silent after a power cut
    assert service.gateway_passive({"passive": False, "confirm": True}, line_factory=lambda: gateway)["passive"] is False
    assert gateway.kept == 22
    with service.radio.hold() as coordinator:
        assert coordinator.identity.key == KEY and sorted(coordinator.modules) == [2, 3, 4]
        assert not coordinator.active                                      # sending is a step of its own
