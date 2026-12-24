"""What the modules do when the network disappears: reading the setting, changing it, and when to leave it alone."""
import json
import os
import types

import pytest

from pharos.app import service as service_module
from pharos.app import settings
from pharos.app.service import Service
from pharos.plant import loss as keeper
from pharos.plant.store import Store
from pharos.wire import loss, mac, packets, tree
from pharos.wired import session
from test_gateway_mode import form as gateway_form, plant as on_gateway, wait  # noqa: F401 - a fixture
from test_service import KEY, PAN, SERIAL, Plant, form

# recorded on a plant with 22 modules
STAYS_ON = "!Smrt 0000 0000 0000 0000 0000 0000 0000 0000 0000 S 01 0000 0000 0000 00"
STAYS_ON_NOT_SAVED = "!Smrt 0000 0000 0000 0000 0000 0000 0000 0000 0000 N 01 0000 0000 0000 00"
SHUTS_DOWN_NOT_SAVED = "!Smrt 0000 0000 0000 0000 0000 0000 0000 0000 0000 N 00 0000 0000 0000 00"
DAY = 86400


def test_answers_of_real_modules_are_understood():
    assert loss.read(STAYS_ON) == (False, True)
    assert loss.read(STAYS_ON_NOT_SAVED) == (False, False)
    assert loss.read(SHUTS_DOWN_NOT_SAVED) == (True, False)
    assert loss.read(STAYS_ON[:55]) == (False, True) and STAYS_ON[:55].endswith(" S 01")
    # cut off inside the value "01": must not be taken for 0, that is "switches off"
    assert loss.read(STAYS_ON[:54]) is None
    for other in ("", "!Smrt", "Module 1.0 (41)", STAYS_ON.replace("!Smrt", "!Info"), STAYS_ON.replace(" 01 ", " xy ")):
        assert loss.read(other) is None


def test_the_command_touches_nothing_but_this_setting():
    # the previous controller of that plant sent "^00Smrt_........S0001...0000"; the last group is another setting
    assert loss.command(False) == "Smrt_........S0001...."
    assert loss.command(True) == "Smrt_........S0000...."


class Modules:
    """Modules that answer a :class:`LossSetting` without a network in between."""

    def __init__(self, mode="auto", obeys=True, saves=True, awake=("a",), shuts_down=True):
        self.now, self.writes, self.asked, self.awake = 0.0, [], [], list(awake)
        self.obeys, self.saves = obeys, saves
        self.setting = {serial: loss.Setting(shuts_down, True) for serial in awake}
        self.keeper = keeper.LossSetting(mode=mode, now=lambda: self.now)

    def run(self, seconds, step=1):
        for _ in range(int(seconds / step)):
            found = self.keeper.next(self.awake)
            if found:
                serial, text = found
                if text == loss.QUERY:
                    self.asked.append(self.now)
                    self.keeper.heard(serial, self.setting[serial], self.now)
                else:
                    self.writes.append((self.now, serial, text))
                    if self.obeys:
                        self.setting[serial] = loss.Setting(text == loss.command(True), self.saves)
            self.now += step


def test_determined_by_the_system_only_reads():
    modules = Modules("auto", awake=("a", "b"))
    modules.run(3 * DAY, step=60)
    assert not modules.writes and 6 <= len(modules.asked) <= 8     # each module about once a day
    assert modules.keeper.state("a") == {"setting": "on", "progress": "done", "seen": modules.asked[-2]}


@pytest.mark.parametrize("mode", ["on", "off"])
def test_a_module_that_differs_is_changed_once_and_checked(mode):
    modules = Modules(mode, shuts_down=mode == "off")
    assert modules.keeper.state("a")["setting"] == "unknown"
    modules.run(5)
    assert [text for _t, _s, text in modules.writes] == [loss.command(mode == "on")]
    assert modules.keeper.state("a")["progress"] == "waiting"      # written, but not confirmed yet
    modules.run(2 * DAY, step=10)
    assert len(modules.writes) == 1 and modules.keeper.state("a")["progress"] == "done"
    assert modules.keeper.state("a")["setting"] == mode


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.parametrize("mode", ["on", "off"])
def test_a_module_that_is_right_already_is_not_written(mode, saved):
    # all modules of a real plant had kept the setting over several nights and still answered "not saved"
    modules = Modules(mode, shuts_down=mode == "on")
    modules.setting["a"] = loss.Setting(mode == "on", saved)
    modules.run(2 * DAY, step=10)
    assert not modules.writes and len(modules.asked) == 2
    assert modules.keeper.state("a")["progress"] == "done"


def test_a_restart_does_not_begin_writing_again():
    before = Modules("off", saves=False)
    before.run(DAY / 2, step=10)
    assert len(before.writes) == keeper.WRITES
    after = Modules("off", saves=False)
    after.setting = before.setting
    after.keeper = keeper.LossSetting(before.keeper.known, "off", now=lambda: after.now)
    after.run(2 * DAY, step=10)
    assert not after.writes and after.keeper.state("a")["setting"] == "off"


def test_writing_is_given_up_after_a_few_attempts():
    stubborn = Modules("off", obeys=False)
    stubborn.run(DAY / 2, step=5)
    assert len(stubborn.writes) == keeper.WRITES and stubborn.keeper.state("a")["progress"] == "refused"
    gaps = [b[0] - a[0] for a, b in zip(stubborn.writes, stubborn.writes[1:])]
    assert gaps == sorted(gaps) and gaps[0] >= keeper.WRITE_AGAIN
    stubborn.run(DAY, step=5)
    assert len(stubborn.writes) == 2 * keeper.WRITES               # tried again the next day
    # right, but never reported as saved: the memory of the module is not worn out day after day
    forgetful = Modules("off", saves=False)
    forgetful.run(10 * DAY, step=10)
    assert len(forgetful.writes) == keeper.WRITES and forgetful.keeper.state("a")["progress"] == "not_saved"


def test_a_new_choice_starts_over_and_reads_first():
    modules = Modules("off")
    modules.run(600)
    count = len(modules.asked)
    modules.keeper.choose("on")
    modules.run(1)
    assert len(modules.asked) == count + 1 and len(modules.writes) == 1
    modules.run(600)
    assert modules.writes[-1][2] == loss.command(True) and modules.setting["a"].shuts_down
    with pytest.raises(ValueError):
        modules.keeper.choose("maybe")


# ------------------------------------------------------------------------------------- the whole service
def registry():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return settings.load(os.path.join(here, "webui"))


def simulated(directory, monkeypatch):
    """A plant whose service lives in the time of the simulation."""
    plant = Plant(directory)
    monkeypatch.setattr(service_module, "time", types.SimpleNamespace(monotonic=lambda: plant.wall[0]))
    plant.service.loss._now = lambda: plant.wall[0]
    return plant


def running_plant(directory, monkeypatch, numbers=(3,)):
    plant = simulated(directory, monkeypatch)
    plant.service.enter_identity({"channel": 22, "pan": "%04X" % PAN, "key": KEY.hex(), "confirm": True})
    for number in numbers:
        plant.c.register(SERIAL % number, number)                  # the short id the test modules use
    plant.service.save_inventory(form(numbers))
    plant.service.set_sending({"on": True, "confirm": True})
    plant.seconds(5)
    return plant


def asked(plant):
    bodies = [packets.Data.unpack(f.body) for f in plant.sent(KEY) if packets.kind_of(f.body) == packets.DATA]
    return [d.body[3:-2].decode() for d in bodies if d.opcode == packets.OP_TEXT]


def answer(plant, short_id, address, text, counter):
    plant.bench.hear(mac.build(packets.Data(packets.OP_TEXT_REPLY, text.encode() + b"\r\x00", sender=address).pack(),
                               seq=3, dst_pan=0, src_pan=PAN, key=KEY, counter=counter,
                               dst=mac.Route(tree.ROOT, address, tree.ROOT, short_id)))


def choose(service, value, confirmed=True):
    return settings.apply(registry(), {"modules.signal_loss": value}, ["modules.signal_loss"] if confirmed else [],
                          service)


def rows(service):
    return settings.VIEWS["modules_signal_loss"](service)["rows"]


def test_the_setting_reaches_the_module_over_the_air(tmp_path, monkeypatch):
    plant = running_plant(tmp_path, monkeypatch)
    service, short_id = plant.service, plant.c.short_id_of(SERIAL % 3)
    assert settings.values(registry(), service)["modules.signal_loss"] == "auto"
    plant.join(3, PAN, KEY)
    plant.seconds(9)
    address = plant.c.modules[short_id].address
    plant.report(short_id, address, 10, PAN, KEY, 5)
    answer(plant, short_id, address, "Module Version X1 (41)", 6)
    plant.seconds(12)
    assert asked(plant)[-1] == loss.QUERY
    answer(plant, short_id, address, SHUTS_DOWN_NOT_SAVED, 7)
    plant.seconds(30)
    assert not [text for text in asked(plant) if text.startswith("Smrt_")]            # nobody chose anything yet
    assert rows(service)[0]["setting"] == "on" and rows(service)[0]["progress"] == "done"

    refused = choose(service, "off", confirmed=False)
    assert refused["needs_confirm"] == ["modules.signal_loss"] and service.loss.mode == "auto"
    assert choose(service, "sometimes")["errors"] and service.loss.mode == "auto"
    assert choose(service, "off")["ok"] and plant.store.read("settings.json")["signal_loss"] == "off"
    plant.seconds(12)
    answer(plant, short_id, address, SHUTS_DOWN_NOT_SAVED, 8)                          # read first, then written
    plant.seconds(12)
    assert "Smrt_........S0001...." in asked(plant) and rows(service)[0]["progress"] == "waiting"
    answer(plant, short_id, address, STAYS_ON, 9)
    assert rows(service)[0] == {"module": "A1", "setting": "off", "progress": "done", "seen": rows(service)[0]["seen"]}
    count = len(asked(plant))
    plant.seconds(60)
    assert len(asked(plant)) == count                                                 # done: left alone

    again = simulated(tmp_path, monkeypatch)                                    # a restart remembers both
    assert again.service.loss.mode == "off" and rows(again.service)[0]["setting"] == "off"
    again.service.save_inventory(form((4,)))
    assert SERIAL % 3 not in again.service.loss.known


def test_sleeping_and_foreign_modules_are_left_alone(tmp_path, monkeypatch):
    plant = running_plant(tmp_path, monkeypatch)
    service, short_id = plant.service, plant.c.short_id_of(SERIAL % 3)
    choose(service, "off")
    service.versions.update({SERIAL % 3: "Module 1.0 (41)", SERIAL % 9: "Module 1.0 (41)"})
    module = plant.c.modules[short_id]
    module.address, module.heard = 2, plant.wall[0] - 3600                             # fell asleep an hour ago
    stranger = plant.c.modules[plant.c.register(SERIAL % 9)]                           # not in the inventory
    stranger.address, stranger.heard = 3, plant.wall[0]
    plant.seconds(40)
    assert asked(plant) == []
    module.heard = plant.wall[0]
    plant.seconds(12)
    assert asked(plant)[0] == loss.QUERY


def test_the_setting_reaches_the_module_through_a_gateway(on_gateway):    # noqa: F811
    service, gateway, _store = on_gateway
    service.read_gateway({}, line_factory=lambda: gateway)
    service.use_gateway({"confirm": True})
    assert wait(lambda: service.state()["connected"])
    module = service.radio.session.modules[3]
    service.save_inventory(gateway_form([("A1", 3)]))
    service.versions[module.serial] = "Module 1.0 (41)"
    module.address, module.heard = 13, service.clock()

    def says(line):
        gateway.entries.append(session.Entry(session.OP_TEXT_REPLY, 3, 13, 1, line.encode() + b"\r"))

    choose(service, "off")
    service.tick()
    assert wait(lambda: (3, b"^00Smrt\r") in gateway.commands)
    says(SHUTS_DOWN_NOT_SAVED)
    assert wait(lambda: rows(service)[0]["setting"] == "on")
    service._asked_at = 0.0                                        # do not wait for the pause between two commands
    service.tick()
    assert wait(lambda: (3, b"^00Smrt_........S0001....\r") in gateway.commands)
    says(STAYS_ON)
    assert wait(lambda: rows(service)[0]["progress"] == "done") and rows(service)[0]["setting"] == "off"


def test_the_page_can_show_every_state(tmp_path):
    view = next(v for v in registry()["views"] if v["id"] == "modules.signal_loss_status")
    words = {column["key"]: column.get("values") for column in view["columns"]}
    assert set(words["setting"]) == {"on", "off", "unknown"}
    assert set(words["progress"]) == {"done", "waiting", "not_saved", "refused"}
    setting = next(s for s in registry()["settings"] if s["id"] == "modules.signal_loss")
    assert [c["value"] for c in setting["choices"]] == list(keeper.MODES) and setting["risk"] == "danger"
    demo = Service(Store(str(tmp_path)), None, demo=True)
    demo.tick()
    assert choose(demo, "off")["ok"]
    demo.tick()
    assert {row["setting"] for row in rows(demo)} == {"off"} and json.dumps(rows(demo))
