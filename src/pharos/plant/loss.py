"""Keeps the modules' reaction to a lost network the way the user chose it.

``auto``  Pharos only reads: every module keeps the setting it has.
``on``    every module shall switch off by itself when the network disappears.
``off``   every module shall stay on.

The modules save the setting themselves, so it is written only where it differs, a few times at most.
Not being reported as saved is no reason to begin writing: all modules of a real plant said so of a
setting they had kept over several nights.  It only counts after a change made here.
"""
import threading
import time

from ..wire import loss

MODES = ("auto", "on", "off")
ASK_AGAIN, ASK_AGAIN_MAX = 10.0, 600.0     # seconds without an answer until the next question, doubling
WRITE_AGAIN = 120.0                        # seconds until a setting that did not take is written again, doubling
WRITES = 4                                 # so often; the memory of a module wears out with writing
CHECK_AGAIN = 86400.0                      # a module that is as it should be is asked again after a day


class _Plan:
    def __init__(self):
        self.due, self.asked, self.writes, self.written = 0.0, 0, 0, 0.0
        self.answered = False              # since the last question or change


class LossSetting:
    def __init__(self, known=None, mode="auto", now=time.monotonic):
        self.known = {serial: dict(entry) for serial, entry in (known or {}).items()}
        self.mode = mode if mode in MODES else "auto"
        self._now, self._plans, self._lock = now, {}, threading.Lock()

    def choose(self, mode):
        if mode not in MODES:
            raise ValueError("mode must be one of " + ", ".join(MODES))
        with self._lock:
            self.mode = mode
            self._plans.clear()

    def forget(self, serials):
        with self._lock:
            for serial in serials:
                self.known.pop(serial, None)
                self._plans.pop(serial, None)

    def _wanted(self):
        return None if self.mode == "auto" else self.mode == "on"

    def _differs(self, serial):
        return self._wanted() is not None and self.known[serial]["shuts_down"] != self._wanted()

    def _done(self, serial):
        if self._wanted() is None:
            return True
        plan = self._plans.get(serial)
        return not self._differs(serial) and (self.known[serial]["stored"] or plan is None or not plan.writes)

    def next(self, serials):
        """The next module among those that are awake with something to send to it: ``(serial, text)`` or None."""
        with self._lock:
            now = self._now()
            for serial in serials:
                plan = self._plans.setdefault(serial, _Plan())
                if now < plan.due:
                    continue
                if plan.answered and not self._done(serial) and plan.writes < WRITES:
                    plan.answered, plan.asked = False, 0
                    plan.writes, plan.written, plan.due = plan.writes + 1, now, now + ASK_AGAIN
                    return serial, loss.command(self._wanted())
                if plan.answered and self._differs(serial):
                    plan.writes = 0        # given up yesterday
                plan.answered = False
                plan.due = now + min(ASK_AGAIN * 2 ** plan.asked, ASK_AGAIN_MAX)
                plan.asked = min(plan.asked + 1, 8)
                return serial, loss.QUERY
        return None

    def heard(self, serial, setting, wall):
        """A module told its setting.  Returns True if that is news worth saving."""
        with self._lock:
            before, now = self.known.get(serial), self._now()
            self.known[serial] = {"shuts_down": setting.shuts_down, "stored": setting.stored, "seen": wall}
            plan = self._plans.setdefault(serial, _Plan())
            plan.answered, plan.asked = True, 0
            if self._done(serial) or plan.writes >= WRITES:
                plan.due = now + CHECK_AGAIN
            elif plan.writes:
                plan.due = plan.written + WRITE_AGAIN * 2 ** (plan.writes - 1)
            else:
                plan.due = now
            return before is None or (before["shuts_down"], before["stored"]) != (setting.shuts_down, setting.stored)

    def state(self, serial):
        """What is known about a module, for display."""
        with self._lock:
            entry = self.known.get(serial)
            if entry is None:
                return {"setting": "unknown", "progress": "waiting", "seen": None}
            plan = self._plans.get(serial) or _Plan()
            if self._done(serial):
                progress = "done"
            elif plan.answered and plan.writes >= WRITES:
                progress = "refused" if self._differs(serial) else "not_saved"
            else:
                progress = "waiting"
            return {"setting": "on" if entry["shuts_down"] else "off", "progress": progress, "seen": entry["seen"]}
