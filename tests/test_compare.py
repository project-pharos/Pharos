"""The fault finder: modules that deliver less than the others of their roof section, day after day."""
import datetime
import math
import time

from pharos.app import api
from pharos.app.service import Service
from pharos.plant import compare
from pharos.plant.history import HistoryDB
from pharos.plant.inventory import Input, Module, Plant, String
from pharos.plant.store import Store

NOW = time.mktime((2026, 6, 30, 12, 0, 0, 0, 0, -1))
TODAY = datetime.date(2026, 6, 30)


def plant(*strings):
    return Plant(inputs=[Input("MPPT 1", [String(name, [Module(label, "04X" + label) for label in labels])
                                          for name, labels in strings])])


def sun(hour):
    return 200.0 * math.sin(math.pi * (hour - 8) / 8) if 8 <= hour < 16 else None


def fill(db, labels, watts, days=20):
    """watts(label, days_back, hour) -> W or None for every minute from 08:00 to 16:00 of the last days."""
    rows = []
    for back in range(1, days + 1):
        day = TODAY - datetime.timedelta(days=back)
        start = time.mktime((day.year, day.month, day.day, 8, 0, 0, 0, 0, -1))
        for minute in range(8 * 60):
            hour = 8 + minute / 60.0
            for label in labels:
                value = watts(label, back, hour)
                if value is not None:
                    rows.append((label, int(start) + minute * 60, value, None, None, None, None, None))
    with db.lock:
        db.conn.executemany("INSERT INTO minute VALUES (?,?,?,?,?,?,?,?)", rows)
        db.conn.commit()


def history(tmp_path):
    return HistoryDB(str(tmp_path / "history.sqlite"), clock=lambda: NOW)


SIX = ["A1", "A2", "A3", "A4", "A5", "A6"]


def test_dirt_and_shade_are_found_and_told_apart_while_gaps_and_dull_days_are_not(tmp_path):
    db = history(tmp_path)

    def watts(label, back, hour):
        base = sun(hour) * (0.01 if back in (4, 5, 6) else 1.0)   # three dark days in the middle
        if label == "A3" and back <= 10:                           # dirty for ten days: less all day long
            return base * 0.85
        if label == "A5" and back <= 8 and 9 <= hour < 11:         # a new chimney shades it in the morning
            return base * 0.4
        if label == "A2" and 12 <= hour < 14:                      # silent at noon every day: no finding
            return None
        return base

    fill(db, SIX, watts)
    result = compare.Comparison(db, clock=lambda: NOW).run(plant(("String 1", SIX)), {})
    found = {finding["label"]: finding for finding in result["findings"]}
    assert sorted(found) == ["A3", "A5"]
    dirty, shaded = found["A3"], found["A5"]
    assert dirty["pattern"] == "all_day" and abs(dirty["run_share"] - 0.85) < 0.01
    assert dirty["since"] == "2026-06-20" and dirty["since_days"] == 10 and dirty["run_days"] == 7
    assert shaded["pattern"] == "hours" and shaded["low_hours"] == [9, 10] and shaded["since"] == "2026-06-22"
    assert result["findings"][0]["label"] == "A5"                  # the weakest comes first
    a2 = result["modules"]["A2"]
    assert a2["verdict"] == "ok" and abs(a2["share"] - 1.0) < 0.01
    assert [share for _date, share in result["modules"]["A1"]["daily"][-6:-3]] == [None, None, None]
    assert result["dates"][-1] == "2026-06-29" and len(result["dates"]) == compare.WINDOW_DAYS


def test_a_cleaned_module_is_no_longer_reported(tmp_path):
    db = history(tmp_path)
    fill(db, SIX, lambda label, back, hour: sun(hour) * (0.8 if label == "A4" and back > 2 else 1.0))
    result = compare.Comparison(db, clock=lambda: NOW).run(plant(("String 1", SIX)), {})
    assert result["findings"] == [] and result["modules"]["A4"]["verdict"] == "ok"


def test_only_modules_facing_the_same_way_are_compared(tmp_path):
    db = history(tmp_path)
    fill(db, SIX, lambda label, back, hour: sun(hour) * (0.5 if label in ("A4", "A5", "A6") else 1.0))
    comparison = compare.Comparison(db, clock=lambda: NOW)
    whole = comparison.run(plant(("String 1", SIX)), {})
    assert {finding["label"] for finding in whole["findings"]} == {"A4", "A5", "A6"}
    split = comparison.run(plant(("String 1", SIX)), {"0.0": [3]})         # east and west half
    assert split["findings"] == []
    assert [(section["part"], section["labels"]) for section in split["sections"]] == [(1, SIX[:3]), (2, SIX[3:])]


def test_a_section_of_two_cannot_be_judged(tmp_path):
    db = history(tmp_path)
    fill(db, ["B1", "B2"], lambda label, back, hour: sun(hour) * (0.5 if label == "B2" else 1.0))
    result = compare.Comparison(db, clock=lambda: NOW).run(plant(("String 2", ["B1", "B2"])), {})
    assert result["findings"] == [] and {m["verdict"] for m in result["modules"].values()} == {"alone"}


def test_too_few_days_give_no_verdict_yet(tmp_path):
    db = history(tmp_path)
    fill(db, SIX, lambda label, back, hour: sun(hour) * (0.5 if label == "A1" else 1.0), days=3)
    result = compare.Comparison(db, clock=lambda: NOW).run(plant(("String 1", SIX)), {})
    assert result["findings"] == [] and result["modules"]["A1"]["verdict"] == "unknown"
    assert result["modules"]["A1"]["days"] == 3


def test_without_a_plant_the_letters_of_the_labels_make_the_strings(tmp_path):
    db = history(tmp_path)
    labels = ["A1", "A2", "A10", "B1", "B2", "B3"]
    fill(db, labels, lambda label, back, hour: sun(hour) * (0.7 if label == "B3" else 1.0))
    result = compare.Comparison(db, clock=lambda: NOW).run(Plant(), {})
    assert [section["labels"] for section in result["sections"]] == [["A1", "A2", "A10"], ["B1", "B2", "B3"]]
    assert [finding["label"] for finding in result["findings"]] == ["B3"]


def test_finished_days_are_read_once(tmp_path, monkeypatch):
    db = history(tmp_path)
    fill(db, SIX, lambda label, back, hour: sun(hour), days=5)
    read = []
    minutes = db.minutes
    monkeypatch.setattr(db, "minutes", lambda date: read.append(date) or minutes(date))
    comparison = compare.Comparison(db, clock=lambda: NOW)
    comparison.run(plant(("String 1", SIX)), {})
    comparison.run(plant(("String 1", SIX)), {})
    assert len(read) == compare.WINDOW_DAYS
    comparison.run(plant(("String 1", SIX)), {"0.0": [3]})          # other sections: read anew
    assert len(read) == 2 * compare.WINDOW_DAYS


def test_the_service_answers_on_the_api(tmp_path):
    store = Store(str(tmp_path))
    store.write("plant.json", plant(("String 1", SIX)).to_dict())
    service = Service(store, clock=lambda: NOW)
    fill(service.history, SIX, lambda label, back, hour: sun(hour) * (0.8 if label == "A6" else 1.0))
    answer = api.GET["/api/compare"](service, {})
    assert [finding["label"] for finding in answer["findings"]] == ["A6"]
    assert answer["findings"][0]["string"] == "String 1" and answer["findings"][0]["key"] == "0.0"
    service.history.close()
