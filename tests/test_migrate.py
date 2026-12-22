"""Import of a Pharos 1.x data directory."""
import json
import os
import sqlite3

from pharos.app import migrate
from pharos.app.radio import load_coordinator
from pharos.air.coordinator import Listener
from pharos.plant import inventory
from pharos.plant.history import HistoryDB
from pharos.plant.store import Store
from test_wired import CONFIG, KEY

SERIAL = "AABBCC40000000%02X"


def old_installation(root):
    conf, var = root / "conf", root / "var"
    conf.mkdir(parents=True)
    var.mkdir()
    (conf / "plant.xml").write_text(
        '<?xml version="1.0"?>\n<Data>\n\t<Array Name="Home" Gateways="1">\n\t\t<Subarray Comments="Input 1">\n'
        '\t\t\t<String Comments="String A">\n' + "".join(
            '\t\t\t\t<Module Type="X" Data="D" Label="A%d" ID="%s" />\n' % (n, SERIAL % n) for n in (1, 2, 3)) +
        "\t\t\t</String>\n\t\t</Subarray>\n\t</Array>\n</Data>\n")
    (conf / "pharos_radio.json").write_text(json.dumps({
        "gw_cfg": CONFIG.hex(), "table": {"10": SERIAL % 1, "11": SERIAL % 2, "12": SERIAL % 3}, "run": 135,
        "pv": 1, "tx_active": True, "beacon_slt": [20, 20], "always_open": True}))
    (conf / "pharos_ui.json").write_text(json.dumps({"sections": {"0.0": [2]}}))
    (var / "modules.versioncache").write_text("# serial number | version | calibration\n" + "".join(
        "%s|Module 1.0 (41)|cal\n" % (SERIAL % n) for n in (1, 2, 3)))
    (var / "pharos_energy.json").write_text(json.dumps({"date": "2026-12-22", "today_wh": 3615.0}))
    old = HistoryDB(str(var / "pharos_history.db"), clock=lambda: 1_797_000_000)
    old.feed({"A1": {"pin": 120.0, "vin": 36.0, "ts": 1_797_000_000}}, 1_797_000_000)
    old.close()
    return root


def test_everything_arrives_and_the_old_directory_stays(tmp_path):
    source = old_installation(tmp_path / "ffs")
    before = sorted(p.name for p in source.rglob("*"))
    store = Store(str(tmp_path / "new"))
    log = list(migrate.run(str(source), store))
    assert len(log) == 5 and "3 modules" in log[0] and "with key" in log[0] and "3 modules" in log[1], log
    plant = inventory.Plant.from_dict(store.read("plant.json"))
    assert (plant.name, plant.prefix, [m.label for m in plant.modules()]) == ("Home", "AABBCC", ["A1", "A2", "A3"])
    coordinator = load_coordinator(store, Listener())
    identity = coordinator.identity
    assert (identity.channel, identity.pan, identity.key, identity.fanout[:4]) == (22, 0x4D4D, KEY, (12, 2, 2, 1))
    assert {sid: m.serial for sid, m in coordinator.modules.items()} == {10: SERIAL % 1, 11: SERIAL % 2, 12: SERIAL % 3}
    assert (coordinator.epoch, coordinator.wanted, coordinator.power_on, coordinator.admission) == \
        (135, True, True, (20, 20))
    assert os.stat(store.path("network.json")).st_mode & 0o777 == 0o600
    assert store.read("versions.json")[SERIAL % 2] == "Module 1.0 (41)"
    assert store.read("energy.json")["today_wh"] == 3615.0 and store.read("settings.json") == {"sections": {"0.0": [2]}}
    with sqlite3.connect(store.path("history.sqlite")) as db:
        assert db.execute("SELECT label, pin FROM minute").fetchall() == [("A1", 120.0)]
    assert sorted(p.name for p in source.rglob("*")) == before
    assert "skipped" in list(migrate.run(str(source), store))[0]                # never twice by accident
    assert "nothing to import" in list(migrate.run(str(tmp_path / "missing"), Store(str(tmp_path / "x"))))[0]
