"""Runs a coordinator on a real radio stick: owns the serial port and the threads around it."""
import json
import os
import sys
import threading
import time
import traceback

from . import link
from .coordinator import RESUME_SECONDS

SCAN_ORDER = (22,) + tuple(c for c in range(11, 27) if c != 22)
SCAN_DWELL = 4.6               # a little more than one block, so one beacon burst falls into it
STALL_SECONDS = 45.0           # no confirmed beacon for this long while sending: restart the stick
REOPEN_SECONDS = 2.0


class Driver:
    def __init__(self, coordinator, port, *, opener, boot_seconds=0.0, log_path=None, log_limit=300 * 1024 * 1024,
                 stall_seconds=STALL_SECONDS, locate=None):
        self.coordinator = coordinator
        self.port = port
        self.lock = threading.RLock()          # hold it for every call into the coordinator
        self.error = None
        self.last_loss = None                  # (wall time, reason) of the last time the port went away
        self.fault = None                      # last error inside the coordinator, with where it happened
        self.scan_state = {"state": "idle"}
        self._opener = opener
        self._locate = locate                  # tells where the stick is now, if its port name changed
        self._closed_because = None
        self._boot_seconds = boot_seconds
        self._stall_seconds = stall_seconds
        self._serial = None
        self._opened_at = None
        self._stop = threading.Event()
        self._released = threading.Event()     # port handed to someone else (flashing)
        self._write_lock = threading.Lock()
        self._log_path, self._log_limit, self._log = log_path, log_limit, None
        coordinator._write = self.write
        coordinator.outbox._write = self.write
        if log_path:
            coordinator.listener.heard = self._record

    @property
    def connected(self):
        return self._serial is not None

    def write(self, data):
        with self._write_lock:
            if self._serial is not None:
                try:
                    self._serial.write(data)
                except Exception:              # noqa: BLE001 - the reader notices the loss
                    pass

    def start(self):
        threading.Thread(target=self._read_loop, name="radio-read", daemon=True).start()
        if self._stall_seconds > 0:
            threading.Thread(target=self._watch_loop, name="radio-watch", daemon=True).start()

    def stop(self):
        self._stop.set()
        self._close()

    def release(self, on, timeout=5.0):
        """Give the port away (True) or take it back (False).  Returns True once the port is free."""
        if not on:
            self._released.clear()
            return True
        self._released.set()
        end = time.monotonic() + timeout
        while self._serial is not None and time.monotonic() < end:
            time.sleep(0.05)
        return self._serial is None

    def _close(self):
        serial, self._serial = self._serial, None
        self._opened_at = None
        if serial is not None:
            try:
                serial.close()
            except Exception:                  # noqa: BLE001
                pass

    def _read_loop(self):
        while not self._stop.is_set():
            if self._released.is_set():
                self._stop.wait(0.5)
                continue
            try:
                if self._locate is not None and not os.path.exists(self.port):
                    self.port = self._locate() or self.port     # replugged sticks can come back under a new name
                self._closed_because = None
                self._serial = self._opener(self.port)
                if self._boot_seconds:         # some sticks restart when the port opens
                    self._stop.wait(self._boot_seconds)
                    self._serial.reset_input_buffer()
                self._opened_at = time.monotonic()
                self.error = None
                with self.lock:
                    self.coordinator.port_opened()
                splitter = link.Splitter()
                while not self._stop.is_set() and not self._released.is_set():
                    port = self._serial
                    if port is None:           # closed from another thread
                        raise OSError(self._closed_because or "port closed")
                    chunk = port.read(port.in_waiting or 1)
                    records = splitter.feed(chunk) if chunk else ()
                    with self.lock:
                        try:
                            for kind, payload in records:
                                self.coordinator.feed(kind, payload)
                            if not records:
                                self.coordinator.tick()
                        except Exception:      # noqa: BLE001 - our own mistake, not the stick's: say so, go on
                            self._report_fault()
                self._close()
            except Exception as exc:           # noqa: BLE001 - unplugged or hung: start over
                if self._stop.is_set():
                    break
                self.error = self._closed_because or "%s: %s" % (type(exc).__name__, exc)
                self.last_loss = (time.time(), self.error)
                print("radio stick: port lost (%s)" % self.error, file=sys.stderr, flush=True)
                self._close()
                with self.lock:
                    self.coordinator.port_lost()
                self._stop.wait(REOPEN_SECONDS)

    def _report_fault(self):
        text = traceback.format_exc()
        self.fault = text.strip().splitlines()[-1] + " @ " + (traceback.extract_tb(sys.exc_info()[2])[-1].name)
        self.coordinator.stats["faults"] += 1
        if self.coordinator.stats["faults"] <= 20:
            print("radio: internal error\n" + text, file=sys.stderr, flush=True)

    def _watch_loop(self):
        """A stick can keep answering on USB while its radio is stuck; then beacons stop being confirmed."""
        count, since, last_reset = None, 0.0, 0.0
        while not self._stop.wait(5.0):
            now, opened = time.monotonic(), self._opened_at
            settled = opened is not None and now - opened >= max(self._stall_seconds, RESUME_SECONDS + 5)
            if not (settled and self.coordinator.active and not self._released.is_set()):
                count = None
                continue
            sent = self.coordinator.stats["sent_beacon"]
            if count is None or sent > count:
                count, since = sent, now
            elif now - since >= self._stall_seconds and now - last_reset >= max(self._stall_seconds, 60):
                self.coordinator.stats["stick_restarts"] += 1
                count, last_reset = None, now
                self._closed_because = "no beacon confirmed for %d s" % self._stall_seconds
                self._close()                  # the reader reopens the port, which restarts the stick

    def scan(self, channels=SCAN_ORDER, dwell=SCAN_DWELL):
        """Listen on every channel for beacons.  Blocks; returns the networks heard, strongest first."""
        home = self.coordinator.channel
        self.scan_state = {"state": "running", "channel": None, "started": time.time()}
        with self.lock:
            self.coordinator.networks.clear()
        try:
            for channel in channels:
                if self._stop.is_set() or self.coordinator.active:
                    break
                self.scan_state["channel"] = channel
                with self.lock:
                    self.coordinator.retune(channel)
                self._stop.wait(dwell)
        finally:
            with self.lock:
                identity = self.coordinator.identity         # may have been set while the scan was running
                self.coordinator.retune(identity.channel if identity else home)
                found = [dict(info, pan="%04X" % pan) for pan, info in self.coordinator.networks.items()]
        found.sort(key=lambda network: -network["rssi"])
        self.scan_state = {"state": "done", "networks": found, "finished": time.time()}
        return found

    def _record(self, record):
        """Optional log of every received frame (contains addresses of the plant: local file, owner only)."""
        try:
            if self._log is None:
                self._log = os.fdopen(os.open(self._log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a")
            if self._log.tell() < self._log_limit:
                self._log.write(json.dumps({"t": round(time.time(), 4), "rssi": record.rssi, "ok": int(record.intact),
                                            "ch": record.channel, "slot": record.slot, "us": record.micros,
                                            "frame": record.frame.hex()}) + "\n")
                self._log.flush()
        except (OSError, ValueError):
            self.coordinator.listener.heard = lambda record: None
