"""Minute values of every module in an SQLite database, for day curves and energy."""
import os
import sqlite3
import threading
import time

from .live import FRESH_SECONDS as FRESH_S

FIELDS = ("pin", "vin", "vout", "iin", "temp", "rssi")
DEFAULT_RETENTION_DAYS = 730

SCHEMA = """
CREATE TABLE IF NOT EXISTS minute (label TEXT NOT NULL, ts INTEGER NOT NULL, pin REAL, vin REAL, vout REAL,
    iin REAL, temp REAL, rssi REAL, PRIMARY KEY (label, ts)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS minute_ts ON minute (ts);
CREATE TABLE IF NOT EXISTS plant (ts INTEGER PRIMARY KEY, total_w REAL, modules INTEGER);
CREATE TABLE IF NOT EXISTS daily (date TEXT NOT NULL, label TEXT NOT NULL, wh REAL NOT NULL,
    PRIMARY KEY (date, label)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def _day(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class HistoryDB:
    def __init__(self, path, retention_days=DEFAULT_RETENTION_DAYS, clock=time.time):
        self.path = path
        self.retention_days = int(retention_days)
        self.clock = clock
        self.lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            self.conn.execute("INSERT OR IGNORE INTO meta VALUES ('created', ?)", (str(int(clock())),))
            self.conn.commit()
        with self.lock:
            self.created = int(self.conn.execute("SELECT value FROM meta WHERE key='created'").fetchone()[0])
            self._life = {l: float(wh) for l, wh in
                          self.conn.execute("SELECT label, SUM(wh) FROM daily GROUP BY label")}
            first = self.conn.execute("SELECT MIN(date) FROM daily").fetchone()[0]
        self.first_date = first
        self._minute = None
        self._acc = {}
        self._tot = [0.0, 0, 0]
        self._last_clean = 0.0
        self.errors = 0
        self.error = None

    def feed(self, modules, ts):
        mk = int(ts // 60) * 60
        if self._minute is not None and mk != self._minute:
            self.flush()
        self._minute = mk
        tot, n = 0.0, 0
        for label, m in modules.items():
            mts = m.get("ts", m.get("last_seen"))
            if not isinstance(mts, (int, float)) or ts - mts > FRESH_S or m.get("pin") is None:
                continue
            a = self._acc.setdefault(label, {})
            for f in FIELDS:
                v = m.get(f)
                if isinstance(v, (int, float)):
                    s = a.setdefault(f, [0.0, 0])
                    s[0] += float(v)
                    s[1] += 1
            tot += float(m["pin"])
            n += 1
        if n:
            self._tot[0] += tot
            self._tot[1] += 1
            self._tot[2] = max(self._tot[2], n)

    def flush(self):
        mk, acc, tot = self._minute, self._acc, self._tot
        self._acc, self._tot = {}, [0.0, 0, 0]
        if mk is None or not acc:
            return 0
        day = _day(mk)
        rows, daily = [], []
        for label, a in acc.items():
            avg = {f: (s[0] / s[1]) for f, s in a.items() if s[1]}
            rows.append((label, mk) + tuple(round(avg[f], 3) if f in avg else None for f in FIELDS))
            if "pin" in avg:
                daily.append((day, label, max(0.0, avg["pin"]) / 60.0))
        plant = tot[0] / tot[1] if tot[1] else None
        try:
            with self.lock:
                c = self.conn
                c.executemany("INSERT OR REPLACE INTO minute VALUES (?,?,?,?,?,?,?,?)", rows)
                if plant is not None:
                    c.execute("INSERT OR REPLACE INTO plant VALUES (?,?,?)", (mk, round(plant, 2), tot[2]))
                    daily.append((day, "_total", max(0.0, plant) / 60.0))
                c.executemany("INSERT INTO daily VALUES (?,?,?) ON CONFLICT(date, label) DO UPDATE SET "
                              "wh = wh + excluded.wh", daily)
                c.commit()
                for _d, label, wh in daily:
                    self._life[label] = self._life.get(label, 0.0) + wh
                if self.first_date is None:
                    self.first_date = day
        except sqlite3.Error as e:
            self.errors += 1
            self.error = str(e)
            return 0
        now = self.clock()
        if now - self._last_clean > 86400:
            self._last_clean = now
            self.cleanup(now)
        return len(rows)

    def cleanup(self, now=None):
        if self.retention_days <= 0:
            return
        lim = int((now or self.clock()) - self.retention_days * 86400)
        try:
            with self.lock:
                self.conn.execute("DELETE FROM minute WHERE ts < ?", (lim,))
                self.conn.execute("DELETE FROM plant WHERE ts < ?", (lim,))
                self.conn.commit()
        except sqlite3.Error as e:
            self.errors += 1
            self.error = str(e)

    def close(self):
        self.flush()
        with self.lock:
            self.conn.close()

    def recent(self, seconds=86400, now=None):
        lim = int((now or self.clock()) - seconds)
        with self.lock:
            plant = self.conn.execute("SELECT ts, total_w FROM plant WHERE ts >= ? ORDER BY ts", (lim,)).fetchall()
            rows = self.conn.execute("SELECT label, ts, pin FROM minute WHERE ts >= ? AND pin IS NOT NULL "
                                     "ORDER BY ts", (lim,)).fetchall()
        mods = {}
        for label, ts, pin in rows:
            mods.setdefault(label, []).append((float(ts), pin))
        return [(float(t), w) for t, w in plant], mods

    def dates(self):
        with self.lock:
            return [r[0] for r in self.conn.execute("SELECT DISTINCT date FROM daily ORDER BY date")]

    def minutes(self, date):
        """Minute values (label, ts, pin) of one local day."""
        t0 = int(time.mktime(time.strptime(date, "%Y-%m-%d")))
        with self.lock:
            rows = self.conn.execute("SELECT label, ts, pin FROM minute WHERE ts >= ? AND ts < ? AND pin IS NOT NULL",
                                     (t0 - 2 * 3600, t0 + 26 * 3600)).fetchall()
        return [r for r in rows if _day(r[1]) == date]

    def labels(self, since_date):
        """Modules with minute values since the start of this local day."""
        t0 = int(time.mktime(time.strptime(since_date, "%Y-%m-%d")))
        with self.lock:
            return [r[0] for r in self.conn.execute("SELECT DISTINCT label FROM minute WHERE ts >= ?", (t0,))]

    def day(self, date, bin_s=300):
        rows = self.minutes(date)
        with self.lock:
            daily = dict(self.conn.execute("SELECT label, wh FROM daily WHERE date = ?", (date,)).fetchall())
        if not rows:
            return None
        bins = sorted({int(ts // bin_s) * bin_s for _l, ts, _p in rows})
        idx = {b: i for i, b in enumerate(bins)}
        acc = {}
        for label, ts, pin in rows:
            a = acc.setdefault(label, ([0.0] * len(bins), [0] * len(bins)))
            i = idx[int(ts // bin_s) * bin_s]
            a[0][i] += pin
            a[1][i] += 1
        modules = {l: [round(s[i] / n[i], 1) if n[i] else None for i in range(len(bins))] for l, (s, n) in acc.items()}
        energy = {l: round(daily.get(l, 0.0), 1) for l in modules}
        return {"date": date, "bin_s": bin_s, "t": bins, "modules": modules, "energy_wh": energy, "source": "db",
                "total_wh": round(daily.get("_total", 0.0), 1)}

    def energy(self, date=None):
        date = date or _day(self.clock())
        with self.lock:
            life = dict(self._life)
            today = dict(self.conn.execute("SELECT label, wh FROM daily WHERE date = ?", (date,)).fetchall())
        return {"total": life, "today": today, "counter_id": str(self.created), "since": self.first_date}

    def status(self):
        with self.lock:
            n = self.conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM minute").fetchone()
            days = self.conn.execute("SELECT COUNT(DISTINCT date) FROM daily").fetchone()[0]
        try:
            size = os.path.getsize(self.path) + (os.path.getsize(self.path + "-wal")
                                                 if os.path.exists(self.path + "-wal") else 0)
        except OSError:
            size = None
        return {"path": self.path, "size": size, "minute_rows": n[0], "oldest": n[1], "newest": n[2], "days": days,
                "retention_days": self.retention_days, "errors": self.errors, "error": self.error}


_DB = None


def set_db(db):
    global _DB
    _DB = db


def get_db():
    return _DB
