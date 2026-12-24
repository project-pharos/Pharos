"""A stick on the network, against a stick that exists only here."""
import hashlib
import json
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pharos.air import netstick, stick
from pharos.app.radio import Radio
from pharos.app.service import Refused, Service
from pharos.plant.store import Store

CODE = "ein guter code"
VERSION = b"pharos-radio 0.5.1 test"


def image(version="9.9.9", project=b"pharos_link_esp32"):
    head = b"\xe9" + bytes(31) + netstick.APP_MAGIC + bytes(12) + version.encode().ljust(32, b"\0") + project.ljust(32, b"\0")
    return head + bytes(70000)


class FakeStick:
    def __init__(self):
        self.version, self.code, self.busy, self.requests, self.radio, self.nonces = "0.0.9", CODE, False, [], VERSION, set()
        self.sessions = 0
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._link, daemon=True).start()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _say(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/nonce":
                    me.nonces.add("n%d" % len(me.requests))
                    return self._say(200, {"nonce": "n%d" % len(me.requests)})
                self._say(200, {"device": "pharos-link", "version": me.version, "ethernet": "127.0.0.1", "wifi": "", "rssi": 0})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                nonce, digest = self.headers["X-Nonce"], self.headers["X-Digest"]
                good = nonce in me.nonces and digest == hashlib.sha256(body).hexdigest() and \
                    self.headers["X-Answer"] == netstick.answer(me.code, "%s\n%s\n%s" % (nonce, self.path, digest))
                me.nonces.discard(nonce)
                if not good:
                    return self._say(403, {"ok": False, "error": "wrong_code"})
                me.requests.append((self.path, body))
                if self.path == "/api/update":
                    me.version = netstick.check_image(body)
                self._say(200, {"ok": True})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _link(self):
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        self.sessions += 1
        with client, client.makefile("rwb", buffering=0) as line:
            try:
                if self.busy or not self.code:
                    return line.write(b"PHAROS-LINK 1 %s\n" % (b"BUSY" if self.busy else b"SETUP"))
                line.write(b"PHAROS-LINK 1 abc123 %s\n" % self.version.encode())
                if line.readline().decode().strip() != netstick.answer(self.code, "abc123"):
                    return line.write(b"NO\n")
                line.write(b"OK\n")
                while True:
                    data = client.recv(100)
                    if not data:
                        return None
                    if b"V\n" in data and self.radio:
                        line.write(b"\xa5\x5b" + struct.pack("B", len(self.radio)) + self.radio)
            except OSError:
                return None

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self._listener.close()


@pytest.fixture
def fake():
    made = FakeStick()
    yield made
    made.close()


def remote(fake, code=CODE):
    return netstick.Remote("127.0.0.1:%d" % fake.port, code, http_port=fake.http, sleep=lambda _: None)


def test_the_stick_is_found_with_the_right_code_only(fake):
    found = remote(fake).find()
    assert found["state"] == "pharos" and found["version"] == VERSION.decode() and found["link"]["version"] == "0.0.9"
    assert remote(fake, "ein anderer code").find()["state"] == "error"
    fake.radio = b""
    fake.busy = True
    assert "anderes Programm" in remote(fake).find()["error"]
    fake.busy, fake.code = False, ""
    assert "Zugangscode" in remote(fake).find()["error"]


def test_an_address_without_a_stick():
    with socket.create_server(("127.0.0.1", 0)) as nothing:
        port = nothing.getsockname()[1]
    found = netstick.Remote("127.0.0.1", CODE, http_port=port).find()
    assert found["state"] == "none" and "nicht erreichbar" in found["error"]


@pytest.mark.parametrize("bad", ["", "a b", "http://x", "x:0", "x:99999", "-x", "x/y", "a@b"])
def test_addresses_are_checked(bad):
    with pytest.raises(ValueError):
        netstick.split_host(bad)


def test_the_port_behaves_like_a_serial_one(fake):
    with remote(fake).open() as port:
        port.timeout = 0.05
        assert port.read(5) == b"" and port.in_waiting == 0
        port.write(b"V\n")
        end = time.monotonic() + 2
        while not port.in_waiting and time.monotonic() < end:
            time.sleep(0.01)
        assert port.read(2) == b"\xa5\x5b" and port.in_waiting == len(VERSION) + 1
        port.reset_input_buffer()
        assert port.in_waiting == 0


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    folder = tmp_path / "firmware" / "pharos-link-esp32"
    folder.mkdir(parents=True)
    data = image("0.2.0")
    (folder / "link.bin").write_bytes(data)
    (folder / "manifest.json").write_text(json.dumps({"file": "link.bin", "version": "0.2.0",
                                                      "sha256": hashlib.sha256(data).hexdigest()}))
    monkeypatch.setattr(stick, "FW_ROOT", str(tmp_path / "firmware"))
    return folder


@pytest.mark.parametrize("running", ["0.1.0", "0.3.0"])
def test_the_stick_gets_exactly_the_version_that_belongs_to_pharos(fake, shipped, running):
    fake.version = running
    assert remote(fake).update_link() is True and fake.version == "0.2.0"
    assert remote(fake).update_link() is False and len(fake.requests) == 1


def test_an_update_needs_the_code_and_an_undamaged_file(fake, shipped):
    with pytest.raises(stick.StickError, match="Zugangscode"):
        remote(fake, "ein anderer code").update_link()
    (shipped / "link.bin").write_bytes(image("0.2.0")[:-1] + b"x")
    with pytest.raises(stick.StickError, match="Pruefsumme"):
        remote(fake).update_link()
    assert not fake.requests
    with pytest.raises(stick.StickError, match="keine Netzwerk-Firmware"):
        netstick.check_image(image(project=b"something_else"))


def test_each_kind_of_dongle_gets_its_own_link_firmware():
    ours, other = image(), image(project=b"pharos_link_esp32s3")
    assert netstick.check_image(ours) == netstick.check_image(other, "sonoff_dongle_mp10") == "9.9.9"
    for data, board in ((other, "sonoff_dongle_m"), (ours, "sonoff_dongle_mp10")):
        with pytest.raises(stick.StickError, match="keine Netzwerk-Firmware"):
            netstick.check_image(data, board)
    assert netstick.bundled("sonoff_dongle_mp10")["chip"] == "ESP32-S3" and netstick.bundled()["chip"] == "ESP32"


def test_looking_at_the_status_does_not_disturb_the_connection(fake, tmp_path):
    """The stick takes one connection at a time: a second one made the interface report another program."""
    radio = Radio(Store(str(tmp_path)), *[lambda *a: None] * 3, remote=remote(fake))
    status = radio.status()                                      # not looked yet
    assert (status["state"], status["connected"], fake.sessions) == ("connecting", False, 0) and status["link"]
    fake.busy = True                                             # now it really is another program
    radio._look()
    assert radio.status()["state"] == "error" and "anderes Programm" in radio.status()["error"] and fake.sessions == 1
    fake.busy = False
    radio.start()
    end = time.monotonic() + 5
    while not radio.connected and time.monotonic() < end:
        assert "anderes Programm" not in str(radio.status()["error"]) or radio.found["state"] == "error"
        time.sleep(0.02)
    assert radio.status()["state"] == "pharos" and fake.sessions == 3      # one look, one connection
    radio.stop()


def test_the_assistant_switches_between_usb_and_network(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(netstick, "HTTP_PORT", fake.http)
    monkeypatch.setattr(netstick.Remote.__init__, "__defaults__", (fake.http, time.sleep))
    store, made = Store(str(tmp_path)), []

    def make():
        away = store.read("stick.json") or {}
        made.append(Radio(store, *[lambda *a: None] * 3, finder=lambda probe_serial=True: {"state": "none"},
                          remote=netstick.Remote(away["host"], away["code"]) if away.get("host") else None))
        return made[-1]
    service = Service(store, make(), backends={"stick": make})
    address = "127.0.0.1:%d" % fake.port
    with pytest.raises(Refused, match="Zugangscode"):
        service.choose_stick({"host": address, "code": "falscher code"})
    assert service.radio is made[0]
    service.choose_stick({"host": address, "code": CODE})
    end = time.monotonic() + 5
    while not service.radio.connected and time.monotonic() < end:
        time.sleep(0.02)
    status = service.radio.status()
    assert status["connected"] and status["network"] and status["link"]["version"] == "0.0.9" and CODE not in json.dumps(status)
    assert os.stat(store.path("stick.json")).st_mode & 0o77 == 0
    service.choose_stick({"host": address})                      # the code is kept
    assert store.read("stick.json")["code"] == CODE
    service.choose_stick({"host": ""})
    assert service.radio.remote is None and not store.read("stick.json")
    service.radio.stop()
