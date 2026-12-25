"""Which modules have delivered less than their neighbours for days: a hint at dirt, snow, shade or a defect.

Neighbours are the modules of one roof section: a string, split where the user set a divider in the day
view, because only modules that face the same way can be compared.  For every day each module is set
against the median of its section at the same minutes, and only over the minutes it reported itself, so
a module that was silent for an hour does not look weak.  A finding needs several days in a row: one
dull or snowy day says nothing.
"""
import datetime
import re
import statistics
import threading
import time

WINDOW_DAYS = 28         # days looked at, up to yesterday
RECENT_DAYS = 7          # the share shown for a module: median of its last this many usable days
MIN_DAYS = 4             # usable days in a row a finding needs
WEAK = 0.90              # a module at or below this share of its section's median is weak ...
CLEAR = 0.95             # ... and is taken as recovered on a day at or above this share
MIN_NEIGHBOURS = 3       # modules with a value a section needs at a minute: two cannot outvote each other
MIN_WH = 15.0            # a day is usable when the section's median module made this much in the compared minutes
MIN_COVER = 0.6          # ... and the module reported in this share of the minutes its section was compared
HOUR_SHARE = 0.05        # hours that carry less than this share of the energy are not judged on their own
UNTOUCHED = 0.97         # an hour at or above this share was not affected


def _natural(label):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(label))]


def sections(plant, cuts, labels=()):
    """The roof sections: [{"key", "part", "string", "labels"}], like the day view draws them.

    `cuts` maps "input.string" (counted from 0) to the positions after which a new section starts.  Without
    a plant, modules are grouped by the letters their labels begin with, as the web interface does then."""
    strings = []
    if plant is not None and plant.modules():
        for i, group in enumerate(plant.inputs):
            for j, string in enumerate(group.strings):
                strings.append(("%d.%d" % (i, j), string.name, [module.label for module in string.modules]))
    else:
        grouped = {}
        for label in sorted(labels, key=_natural):
            grouped.setdefault((re.match(r"[A-Za-z]*", str(label)).group(0) or "?").upper(), []).append(label)
        strings = [("%d.0" % i, letters, grouped[letters]) for i, letters in enumerate(sorted(grouped))]
    out = []
    for key, name, members in strings:
        where = set(cuts.get(key) or ())
        part, current = 1, []
        for index, label in enumerate(members):
            current.append(label)
            if index + 1 in where and index + 1 < len(members):
                out.append({"key": key, "part": part, "string": name, "labels": current})
                part, current = part + 1, []
        if current:
            out.append({"key": key, "part": part, "string": name, "labels": current})
    return out


def day_figures(rows, groups, hour_of=lambda ts: time.localtime(ts).tm_hour):
    """One day of minute values (label, ts, watts) -> {label: {"own", "median", "minutes", "of", "hours"}}.

    "own" and "median" are watt-minutes summed over the minutes the module reported while its section had
    a median; "of" counts the minutes the section had one; "hours" splits own and median by hour of day."""
    by_minute = {}
    for label, ts, watts in rows:
        if watts is not None:
            by_minute.setdefault(int(ts), {})[label] = max(0.0, float(watts))
    figures = {}
    for group in groups:
        members = group["labels"]
        mine = {label: {"own": 0.0, "median": 0.0, "minutes": 0, "of": 0, "hours": {}} for label in members}
        compared = 0
        for ts, values in by_minute.items():
            present = [values[label] for label in members if label in values]
            if len(present) < MIN_NEIGHBOURS:
                continue
            compared += 1
            middle = statistics.median(present)
            hour = hour_of(ts)
            for label in members:
                if label in values:
                    figure = mine[label]
                    figure["own"] += values[label]
                    figure["median"] += middle
                    figure["minutes"] += 1
                    slot = figure["hours"].setdefault(hour, [0.0, 0.0])
                    slot[0] += values[label]
                    slot[1] += middle
        for label, figure in mine.items():
            figure["of"] = compared
            figures[label] = figure
    return figures


def usable(figure):
    return bool(figure) and figure["of"] > 0 and figure["minutes"] >= MIN_COVER * figure["of"] \
        and figure["median"] / 60.0 >= MIN_WH


def _share(figure):
    return figure["own"] / figure["median"] if figure["median"] > 0 else None


def _pattern(days):
    """Over the weak days: does the module lose all day, or in some hours only (shade)?"""
    hours = {}
    for figure in days:
        for hour, (own, middle) in figure["hours"].items():
            slot = hours.setdefault(hour, [0.0, 0.0])
            slot[0] += own
            slot[1] += middle
    total = sum(middle for _own, middle in hours.values())
    judged = {hour: own / middle for hour, (own, middle) in hours.items() if total and middle >= HOUR_SHARE * total}
    low = sorted(hour for hour, share in judged.items() if share <= WEAK)
    fine = [hour for hour, share in judged.items() if share >= UNTOUCHED]
    profile = [[hour, round(judged[hour], 3)] for hour in sorted(judged)]
    return ("hours" if low and fine else "all_day"), low, profile


class Comparison:
    """Keeps the figures of finished days, so that asking again costs one day of reading at most."""

    def __init__(self, history, clock=time.time):
        self.history, self.clock = history, clock
        self._days = {}                                    # (date, sections) -> figures of that day
        self._lock = threading.Lock()

    def run(self, plant, cuts):
        with self._lock:
            return self._run(plant, cuts)

    def _run(self, plant, cuts):
        today = datetime.date.fromtimestamp(self.clock())
        dates = [(today - datetime.timedelta(days=back)).isoformat() for back in range(WINDOW_DAYS, 0, -1)]
        labels = self.history.labels(dates[0]) if not (plant and plant.modules()) else ()
        groups = sections(plant, cuts, labels)
        signature = repr([(group["key"], group["labels"]) for group in groups])
        figures = {}
        for date in dates:
            key = (date, signature)
            if key not in self._days:
                self._days[key] = day_figures(self.history.minutes(date), groups)
            figures[date] = self._days[key]
        for key in [key for key in self._days if key[0] < dates[0] or key[1] != signature]:
            del self._days[key]
        modules, findings = {}, []
        for group in groups:
            alone = len(group["labels"]) < MIN_NEIGHBOURS
            for label in group["labels"]:
                daily = [(date, figures[date].get(label)) for date in dates]
                good = [(date, figure, _share(figure)) for date, figure in daily if usable(figure)]
                entry = {"key": group["key"], "part": group["part"], "string": group["string"],
                         "days": len(good), "daily": [[date, round(_share(figure), 3) if usable(figure) else None]
                                                      for date, figure in daily]}
                recent = [share for _date, _figure, share in good[-RECENT_DAYS:]]
                entry["share"] = round(statistics.median(recent), 3) if recent else None
                entry["last"] = good[-1][0] if good else None
                run = []
                for date, figure, share in reversed(good):
                    if share >= CLEAR:
                        break
                    run.insert(0, (date, figure, share))
                if alone:
                    entry["verdict"] = "alone"
                elif len(good) < MIN_DAYS:
                    entry["verdict"] = "unknown"
                elif len(run) >= MIN_DAYS and statistics.median(share for _d, _f, share in run) <= WEAK:
                    since = run[0][0]
                    pattern, low, profile = _pattern([figure for _date, figure, _share_ in run])
                    entry.update(verdict="weak", since=since, run_share=round(statistics.median(
                        share for _d, _f, share in run), 3), run_days=len(run), pattern=pattern, low_hours=low,
                        hours=profile, since_days=(today - datetime.date.fromisoformat(since)).days)
                    findings.append(dict({name: value for name, value in entry.items() if name != "daily"},
                                         label=label))
                else:
                    entry["verdict"] = "ok"
                modules[label] = entry
        findings.sort(key=lambda finding: (finding["run_share"], _natural(finding["label"])))
        return {"dates": dates, "sections": groups, "modules": modules, "findings": findings,
                "rules": {"window_days": WINDOW_DAYS, "recent_days": RECENT_DAYS, "min_days": MIN_DAYS,
                          "weak": WEAK, "clear": CLEAR, "min_neighbours": MIN_NEIGHBOURS}}
