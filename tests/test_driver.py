"""The thread that owns the serial port, on a fake port."""
import collections
import time

from pharos.air import driver as driver_module
from pharos.air.driver import Driver

TEXT = bytes([0xA5, 0x5B, 5]) + b"hello"


class Stub:
    """As much of a coordinator as the driver touches."""

    def __init__(self, fail=False):
        self.stats = collections.Counter()
        self.active = False
        self.outbox = type("Outbox", (), {})()
        self.listener = type("Listener", (), {"heard": None})()
        self.events, self.fail = [], fail

    def port_opened(self):
        self.events.append("opened")

    def port_lost(self):
        self.events.append("lost")

    def feed(self, kind, payload):
        if self.fail:
            raise RuntimeError("a mistake of our own")
        self.events.append(("record", kind, bytes(payload)))

    def tick(self):
        pass


class Port:
    def __init__(self, data=b"", then=None):
        self.data, self.then, self.closed = bytearray(data), then, False

    @property
    def in_waiting(self):
        return len(self.data)

    def read(self, count):
        if self.closed:
            raise OSError("closed")
        if not self.data:
            if self.then is not None:
                raise self.then
            time.sleep(0.01)
            return b""
        out = bytes(self.data[:count])
        del self.data[:count]
        return out

    def write(self, data):
        pass

    def close(self):
        self.closed = True


def run(coordinator, ports, path, until, **options):
    opened, queue = [], list(ports)

    def opener(name):
        opened.append(name)
        return queue.pop(0) if queue else Port()

    made = Driver(coordinator, path, opener=opener, stall_seconds=0, **options)
    made.start()
    end = time.monotonic() + 5
    while not until(made, opened) and time.monotonic() < end:
        time.sleep(0.01)
    made.stop()
    return made, opened


def test_records_reach_the_coordinator(tmp_path):
    here = tmp_path / "port"
    here.write_text("")
    stub = Stub()
    run(stub, [Port(TEXT)], str(here), lambda d, o: len(stub.events) >= 2)
    assert stub.events[:2] == ["opened", ("record", 0x5B, b"hello")]


def test_a_lost_port_is_reported_and_opened_again(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(driver_module, "REOPEN_SECONDS", 0.01)
    here = tmp_path / "port"
    here.write_text("")
    stub = Stub()
    made, opened = run(stub, [Port(TEXT, then=OSError("unplugged"))], str(here), lambda d, o: len(o) >= 2)
    assert stub.events[:3] == ["opened", ("record", 0x5B, b"hello"), "lost"]
    assert made.last_loss[1] == "OSError: unplugged" and len(opened) == 2
    assert "port lost" in capsys.readouterr().err


def test_a_stick_that_returns_under_another_name_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr(driver_module, "REOPEN_SECONDS", 0.01)
    old, new = tmp_path / "old", tmp_path / "new"
    new.write_text("")                                     # the old name never exists again
    made, opened = run(Stub(), [Port()], str(old), lambda d, o: len(o) >= 1, locate=lambda: str(new))
    assert opened == [str(new)] and made.port == str(new)


def test_a_mistake_in_the_coordinator_is_not_taken_for_a_lost_stick(tmp_path, capsys):
    here = tmp_path / "port"
    here.write_text("")
    stub = Stub(fail=True)
    made, opened = run(stub, [Port(TEXT)], str(here), lambda d, o: stub.stats["faults"] >= 1)
    assert stub.stats["faults"] == 1 and "lost" not in stub.events and len(opened) == 1
    assert "a mistake of our own" in made.fault and "internal error" in capsys.readouterr().err


def test_stopping_is_not_reported_as_a_loss(tmp_path, capsys):
    here = tmp_path / "port"
    here.write_text("")
    stub = Stub()
    made, _opened = run(stub, [Port(TEXT)], str(here), lambda d, o: len(stub.events) >= 2)
    time.sleep(0.1)
    assert made.last_loss is None and "lost" not in stub.events
    assert "port lost" not in capsys.readouterr().err
