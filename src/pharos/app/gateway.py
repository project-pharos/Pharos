"""The plant runs on its gateway: the serial line, the thread that keeps asking, and what is stored."""
import contextlib
import threading
import time

from ..air import stick
from ..air.coordinator import Listener, Module
from ..air.identity import Identity
from ..air.interference import InterferenceMonitor
from ..wired import reader
from ..wired.session import Session
from .radio import STATE_FILE

PAUSE_SECONDS = 0.15           # between two questions when the gateway had nothing new
RETRY_SECONDS = 5.0
MISSES_BEFORE_RECONNECT = 5


def open_line(settings):
    """The line the settings describe: ``{"host", "port"}`` or ``{"device", "baud"}``."""
    if settings.get("host"):
        return reader.TcpLine(settings["host"], int(settings.get("port") or 2255))
    return reader.SerialLine(settings["device"], int(settings.get("baud") or 38400))


class GatewayRadio:
    """Takes the place of :class:`pharos.app.radio.Radio` when the gateway keeps running the network."""

    kind = "gateway"

    def __init__(self, store, on_samples, on_text, settings, *, opener=open_line, pause=PAUSE_SECONDS,
                 retry=RETRY_SECONDS, wall=time.time):
        self.store, self.settings = store, dict(settings)
        self.lock = threading.RLock()
        self.error = None
        self._opener, self._pause, self._retry = opener, pause, retry
        self._stop = threading.Event()
        self.interference = InterferenceMonitor()  # stays empty: a gateway does not report what else is on the air
        saved = store.read(STATE_FILE) or {}
        modules = {int(short_id): Module(entry["serial"], bool(entry.get("found", True)))
                   for short_id, entry in (saved.get("modules") or {}).items()}
        self.session = self.coordinator = Session(
            Listener(samples=on_samples, text=on_text, changed=self.save), modules=modules,
            identity=Identity.from_dict(saved["identity"]) if saved.get("identity") else None,
            power_on=saved.get("power_on", True), wall=wall)

    @contextlib.contextmanager
    def hold(self):
        with self.lock:
            yield self.session

    def save(self):
        session = self.session
        self.store.write(STATE_FILE, {
            "via": dict(self.settings, kind="gateway"),
            "identity": session.identity.to_dict() if session.identity else None,
            "modules": {str(short_id): {"serial": module.serial, "found": module.found}
                        for short_id, module in sorted(session.modules.items())},
            "power_on": session.power_on}, private=True)

    @property
    def connected(self):
        return self.session.active

    def start(self):
        threading.Thread(target=self._run, name="gateway", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            line = None
            try:
                line = self._opener(self.settings)
                self._work(line)
            except (reader.NoAnswer, OSError, ValueError, ImportError) as reason:
                self.error = str(reason) or type(reason).__name__
            finally:
                with self.lock:
                    self.session.detach()
                if line is not None and hasattr(line, "close"):
                    try:
                        line.close()
                    except OSError:
                        pass
            self._stop.wait(self._retry)

    def _work(self, line):
        wanted = self.settings.get("address")
        addresses = [int(str(wanted), 16)] if wanted else reader.ADDRESSES
        gateways = reader.read_all(line, addresses)
        if not gateways:
            raise reader.NoAnswer("no gateway answers on this line")
        talk = reader.Conversation(line, timeout=0.6, attempts=1)
        with self.lock:
            self.session.attach(talk, gateways[0])
        self.error, misses = None, 0
        while not self._stop.is_set():
            try:
                with self.lock:
                    arrived = self.session.step()
                misses = 0
            except reader.NoAnswer as reason:
                misses, arrived = misses + 1, 0
                if misses >= MISSES_BEFORE_RECONNECT:
                    raise reader.NoAnswer("the gateway stopped answering (%s)" % reason)
            if not arrived:
                self._stop.wait(self._pause)

    def wait_scan(self):
        return None                                # listening on other channels needs the stick

    def flash(self, progress):
        raise stick.StickError("the plant runs on its gateway; no stick is in use")

    def status(self):
        """For the web interface, in the shape of the stick's status."""
        with self.lock:
            session = self.session
            return {"state": "gateway", "connected": session.active, "error": None if session.active else self.error,
                    "version": session.version, "line": {k: v for k, v in self.settings.items() if k != "kind"},
                    "gateway": {"address": "%04X" % session.address if session.address else None,
                                "serial": session.own_serial, "version": session.version},
                    "coordinator": session.info(), "scan": {"state": "idle"}, "compatible": [], "bundled": None}
