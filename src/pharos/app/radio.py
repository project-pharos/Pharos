"""Finds the radio stick, runs the coordinator on it and keeps the network state on disk."""
import contextlib
import os
import threading
import time

from ..air import netstick, stick
from ..air.coordinator import DEFAULT_ADMISSION, Coordinator, Listener, Module
from ..air.driver import Driver
from ..air.identity import Identity
from ..air.interference import InterferenceMonitor

STATE_FILE = "network.json"
RETRY_SECONDS = 5.0
FIXED_NAME = "/dev/pharos-radio"


def load_coordinator(store, listener, **options):
    saved = store.read(STATE_FILE) or {}
    identity = Identity.from_dict(saved["identity"]) if saved.get("identity") else None
    modules = {int(short_id): Module(entry["serial"], bool(entry.get("found", True)))
               for short_id, entry in (saved.get("modules") or {}).items()}
    return Coordinator(lambda data: None, identity=identity, modules=modules, epoch=int(saved.get("epoch", 0)),
                       power_on=saved.get("power_on", True), wanted=bool(saved.get("sending")),
                       admission=tuple(saved.get("admission") or DEFAULT_ADMISSION),
                       always_open=saved.get("always_open", True), listener=listener, **options)


def save_coordinator(store, coordinator):
    store.write(STATE_FILE, {
        "identity": coordinator.identity.to_dict() if coordinator.identity else None,
        "modules": {str(short_id): {"serial": module.serial, "found": module.found}
                    for short_id, module in sorted(coordinator.modules.items())},
        "epoch": coordinator.epoch, "power_on": coordinator.power_on, "sending": coordinator.wanted,
        "admission": list(coordinator.admission), "always_open": coordinator.always_open}, private=True)


class Radio:
    def __init__(self, store, on_samples, on_text, on_stranger, *, port="auto", may_send=True, power_dbm=8,
                 log_path=None, finder=stick.find, opener=None, remote=None, coordinator_options=None):
        self.store = store
        self.lock = threading.RLock()
        self.port_setting = port
        self.power_dbm = power_dbm
        self.found = {"state": "none"}             # what the last look for a stick returned
        self.error = None
        self.driver = None
        self.interference = InterferenceMonitor()
        self._log_path = log_path
        self.remote = remote                       # pharos.air.netstick.Remote for a stick on the network
        self._finder, self._opener = (remote.find, remote.open) if remote else (finder, opener)
        self._stop = threading.Event()
        self._busy = threading.Lock()              # held while the stick is being flashed
        listener = Listener(samples=on_samples, text=on_text, stranger=on_stranger, changed=self.save,
                            heard=lambda record: self.interference.add(record.rssi, record.intact, len(record.frame)))
        self.coordinator = load_coordinator(store, listener, may_send=may_send, max_dbm=power_dbm,
                                            **(coordinator_options or {}))

    @contextlib.contextmanager
    def hold(self):
        """Exclusive access to the coordinator."""
        with (self.driver.lock if self.driver is not None else self.lock):
            yield self.coordinator

    def save(self):
        save_coordinator(self.store, self.coordinator)

    @property
    def connected(self):
        return self.driver is not None and self.driver.connected

    def start(self):
        threading.Thread(target=self._attach, name="radio-find", daemon=True).start()

    def stop(self):
        self._stop.set()
        if self.driver is not None:
            self.driver.stop()

    def _attach(self):
        """Wait for a stick that runs the Pharos firmware, then drive it."""
        while not self._stop.is_set() and self.driver is None:
            if self._busy.acquire(blocking=False):
                try:
                    self._look()
                finally:
                    self._busy.release()
            if self.driver is None:
                self._stop.wait(RETRY_SECONDS)

    def _look(self):
        try:
            found = self._finder(probe_serial=True)
        except Exception as reason:                # noqa: BLE001
            self.error = str(reason)
            return
        self.found = found
        port = self.port_setting
        if self.remote is not None:
            port = self.remote.tty
        elif port in (None, "", "auto"):
            port = FIXED_NAME if os.path.exists(FIXED_NAME) else found.get("tty")
        if found.get("state") != "pharos" or not port or not (self.remote or os.path.exists(port)):
            self.error = found.get("error") or "no radio stick with Pharos firmware (state: %s)" % found.get("state")
            return
        board = stick.board(found.get("board"))
        self.coordinator.max_dbm = max(-40, min(int(board.get("tx_dbm_max", 8)), int(self.power_dbm)))
        if found.get("serial") and len(found["serial"]) == 16:
            self.coordinator.own_serial = found["serial"].upper()
        opener = self._opener or (lambda name: stick.open_serial(name, board["baud"], board.get("open_lines")))
        self.driver = Driver(self.coordinator, port, opener=opener, locate=self._where,
                             boot_seconds=board.get("boot_after_open_s", 0.0), log_path=self._log_path)
        if self._log_path:                         # the driver took the hook for its log; keep the monitor fed
            log = self.coordinator.listener.heard
            self.coordinator.listener.heard = lambda record: (
                self.interference.add(record.rssi, record.intact, len(record.frame)), log(record))
        self.error = None
        self.driver.start()

    def _where(self):
        """The port of the stick right now, without opening it."""
        if self.remote is not None:
            return self.remote.tty
        if self.port_setting not in (None, "", "auto"):
            return self.port_setting
        if os.path.exists(FIXED_NAME):
            return FIXED_NAME
        try:
            return self._finder(probe_serial=False).get("tty")
        except Exception:                          # noqa: BLE001
            return None

    def flash(self, progress):
        """Write the bundled firmware to the stick.  The port is released for the duration."""
        if not self._busy.acquire(blocking=False):
            raise stick.StickError("the stick is busy")
        released = False
        try:
            if self.driver is not None:
                released = self.driver.release(True)
                if not released:
                    raise stick.StickError("the serial port is busy")
            return self.remote.flash(progress) if self.remote else stick.flash(progress=progress)
        finally:
            if released:
                self.driver.release(False)
            self._busy.release()

    def _last_look(self, probe_serial=True):
        """The stick on the network takes one connection at a time, so only the thread that drives it connects."""
        info = self.remote.find(probe_serial=False)
        if probe_serial and info["state"] != "none":
            info.update({"state": "connecting"} if self.found["state"] == "none" else
                        {k: self.found[k] for k in ("state", "version", "error") if k in self.found})
        return info

    def status(self):
        """Stick and coordinator for the web interface."""
        try:
            info = stick.status(with_version=self.driver is None, finder=self._last_look if self.remote else stick.find)
        except Exception as reason:                # noqa: BLE001
            info = {"state": "error", "error": str(reason)}
        with self.hold() as coordinator:
            info["coordinator"] = coordinator.info()
            if coordinator.stick_text:
                info["version"] = coordinator.stick_text
                if self.connected:
                    info["state"] = "pharos"
        info["connected"] = self.connected
        wanted = (info.get("bundled") or {}).get("version")
        info["update"] = bool(info["state"] == "pharos" and wanted and info.get("version") and
                              wanted not in info["version"].split())
        if info.get("link"):
            fits = netstick.bundled(info.get("board"))
            info["link"] = dict(info["link"], bundled=fits and fits["version"])
            info["update"] = info["update"] or bool(fits and fits["version"] != info["link"]["version"])
        info["error"] = info.get("error") or self.error or (self.driver.error if self.driver else None)
        info["last_loss"] = self.driver.last_loss if self.driver else None
        info["fault"] = self.driver.fault if self.driver else None
        info["power_dbm"] = self.coordinator.max_dbm
        info["interference"] = self.interference.summary()
        info["scan"] = self.driver.scan_state if self.driver else {"state": "idle"}
        return info

    def wait_scan(self):
        if self.driver is None:
            return None
        threading.Thread(target=self.driver.scan, name="radio-scan", daemon=True).start()
        return True

    def sleep(self, seconds):
        time.sleep(seconds)
