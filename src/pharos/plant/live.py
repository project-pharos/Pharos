"""Current values of the modules and the energy counted from them."""
import threading
import time

FRESH_SECONDS = 180.0          # a module counts as reporting this long after its last report
SAMPLE_SECONDS = 30.0          # spacing of the points kept for the charts
MAX_GAP_SECONDS = 300.0        # longer gaps are not filled in when counting energy
POINTS = 2880                  # one day of chart points


def is_fresh(values, now):
    stamp = values.get("ts")
    return isinstance(stamp, (int, float)) and now - stamp <= FRESH_SECONDS


class Live:
    def __init__(self, counter_state=None, save=None, recorder=None, clock=time.time):
        self.lock = threading.Lock()
        self.modules = {}              # label -> latest values
        self.history = []              # (time, total watts)
        self.module_history = {}       # label -> [(time, watts)]
        self.energy_wh = 0.0           # since this start
        self.today_wh = float((counter_state or {}).get("today_wh") or 0.0)
        self.today = (counter_state or {}).get("date")
        self.recorder = recorder       # object with feed(modules, time), e.g. the history database
        self._save, self._clock = save, clock
        self._counted_at = self._sampled_at = None
        self._saved_at = 0.0

    def update(self, label, values):
        with self.lock:
            self.modules[label] = values

    def forget(self, keep):
        """Drop the values of modules that are no longer part of the plant."""
        with self.lock:
            for label in [l for l in self.modules if l not in keep]:
                del self.modules[label]
                self.module_history.pop(label, None)

    def power(self, now=None):
        now = self._clock() if now is None else now
        with self.lock:
            return sum(v.get("pin") or 0.0 for v in self.modules.values() if is_fresh(v, now))

    def tick(self, now=None):
        """Call about once a second: counts energy and keeps the chart points."""
        now = self._clock() if now is None else now
        with self.lock:
            modules = {label: dict(values) for label, values in self.modules.items()}
        total = sum(v.get("pin") or 0.0 for v in modules.values() if is_fresh(v, now))
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if day != self.today:
            self.today, self.today_wh = day, 0.0
        if self._counted_at is not None and 0 <= now - self._counted_at <= MAX_GAP_SECONDS:
            gained = total * (now - self._counted_at) / 3600.0
            self.energy_wh += gained
            self.today_wh += gained
        self._counted_at = now
        if self._sampled_at is None or now - self._sampled_at >= SAMPLE_SECONDS:
            self._sampled_at = now
            with self.lock:
                self.history.append((now, round(total, 1)))
                del self.history[:-POINTS]
                for label, values in modules.items():
                    if values.get("pin") is not None and is_fresh(values, now):
                        points = self.module_history.setdefault(label, [])
                        points.append((now, round(values["pin"], 2)))
                        del points[:-POINTS]
        if self._save and now - self._saved_at >= 60.0:
            self._saved_at = now
            self._save({"date": self.today, "today_wh": round(self.today_wh, 3)})
        if self.recorder is not None:
            try:
                self.recorder.feed(modules, now)
            except Exception:          # noqa: BLE001 - a database problem must never stop the plant
                pass
        return total

    def restore(self, plant_points, module_points):
        """Chart points from the history database after a restart."""
        with self.lock:
            self.history = list(plant_points)[-POINTS:]
            self.module_history = {label: list(points)[-POINTS:] for label, points in module_points.items()}

    def counters(self):
        return {"total_w": self.history[-1][1] if self.history else 0.0, "energy_wh": round(self.energy_wh, 2),
                "energy_kwh": round(self.energy_wh / 1000.0, 3), "today_wh": round(self.today_wh, 2),
                "today_kwh": round(self.today_wh / 1000.0, 3), "date": self.today, "points": len(self.history)}
