"""A stick that hangs on the network instead of a USB port (either Sonoff Dongle Max with the Pharos link firmware).

The ESP32 of the stick carries the bytes of the radio chip over one TCP connection and offers a few HTTP
requests for its state and its updates.  Both ask for proof of the access code, which itself never crosses
the network here.  Frames for the modules are encrypted before they get here; the stick does not know the key.
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import time

from . import stick

LINK_PORT, HTTP_PORT = 6638, 80
BOARD = "sonoff_dongle_m"                          # until the stick has said which one it is
APP_MAGIC = b"\x32\x54\xcd\xab"
NOBODY = {"SETUP": "Der Stick hat noch keinen Zugangscode: zuerst seine eigene Seite im Browser oeffnen",
          "BUSY": "Mit dem Stick ist schon ein anderes Programm verbunden"}


def answer(code, text):
    return hmac.new(code.encode("utf-8"), text.encode("utf-8"), hashlib.sha256).hexdigest()


def split_host(text):
    """``name`` or ``name:port`` -> (name, port); raises ValueError."""
    match = re.fullmatch(r"([A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)(?::(\d{1,5}))?", str(text or "").strip())
    if not match or not 0 < int(match[2] or LINK_PORT) < 65536:
        raise ValueError("invalid host")
    return match[1], int(match[2] or LINK_PORT)


class NetPort:
    """The part of a pyserial port that Pharos uses, over TCP."""

    def __init__(self, host, port, code, timeout=0.2, connect_timeout=5.0):
        self.port, self.timeout, self.baudrate = "tcp://%s:%d" % (host, port), timeout, 115200
        self._data = bytearray()
        self._socket = socket.create_connection((host, port), timeout=connect_timeout)
        try:
            self._socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for name, value in (("TCP_KEEPIDLE", 5), ("TCP_KEEPINTVL", 2), ("TCP_KEEPCNT", 3)):
                if hasattr(socket, name):
                    self._socket.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
            self._log_in(code)
        except BaseException:
            self._socket.close()
            raise

    def _line(self):
        while b"\n" not in self._data:
            chunk = self._socket.recv(128)
            if not chunk or len(self._data) > 200:
                raise OSError("Der Stick hat die Verbindung beendet")
            self._data += chunk
        line, _, rest = bytes(self._data).partition(b"\n")
        self._data = bytearray(rest)
        return line.decode("ascii", "replace").split()

    def _log_in(self, code):
        hello = self._line()
        if hello[:2] != ["PHAROS-LINK", "1"] or len(hello) < 3:
            raise OSError("Unter dieser Adresse antwortet kein Pharos-Stick")
        if hello[2] in NOBODY:
            raise OSError(NOBODY[hello[2]])
        self._socket.sendall(answer(code, hello[2]).encode("ascii") + b"\n")
        if self._line() != ["OK"]:
            raise PermissionError("Der Zugangscode des Sticks stimmt nicht")

    def _take(self, wait):
        self._socket.settimeout(wait)
        try:
            chunk = self._socket.recv(4096)
        except (BlockingIOError, socket.timeout):
            return
        if not chunk:
            raise OSError("Der Stick hat die Verbindung beendet")
        self._data += chunk

    @property
    def in_waiting(self):
        if not self._data:
            self._take(0)
        return len(self._data)

    def read(self, size=1):
        end = time.monotonic() + (self.timeout or 0)
        while len(self._data) < size:
            left = end - time.monotonic()
            if left <= 0:
                break
            self._take(left)
        out = bytes(self._data[:size])
        del self._data[:size]
        return out

    def write(self, data):
        self._socket.settimeout(5.0)
        self._socket.sendall(data)
        return len(data)

    def flush(self):
        pass

    def reset_input_buffer(self):
        self._data.clear()
        while self.in_waiting:
            self._data.clear()

    def close(self):
        self._socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _board(name):
    """The board a stick names, if Pharos has a link firmware for it."""
    return name if stick.BOARDS.get(name, {}).get("link") else BOARD


def bundled(board=BOARD):
    """The version of the link firmware for this stick that belongs to this Pharos."""
    folder = os.path.join(stick.FW_ROOT, "pharos-link-" + stick.BOARDS[_board(board)]["link"])
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
        return dict(manifest, path=os.path.join(folder, manifest["file"]))
    except (OSError, ValueError, KeyError):
        return None


def check_image(data, board=BOARD):
    """Refuse everything that is not an image of the link firmware for this stick.  Returns its version."""
    if len(data) < 65536 or data[0] != 0xE9 or data[32:36] != APP_MAGIC or \
            data[80:112].split(b"\0")[0] != b"pharos_link_" + stick.BOARDS[_board(board)]["link"].encode():
        raise stick.StickError("Die Datei ist keine Netzwerk-Firmware fuer diesen Stick")
    return data[48:80].split(b"\0")[0].decode("ascii", "replace")


class Remote:
    """The stick at one address: stands in for looking at the USB ports."""

    def __init__(self, host, code, http_port=HTTP_PORT, sleep=time.sleep):
        self.host, self.port = split_host(host)
        self.code, self._http_port, self._sleep = str(code or ""), http_port, sleep
        self.tty = "tcp://%s:%d" % (self.host, self.port)

    # -------------------------------------------------------------------------- the radio chip
    def open(self, _name=None):
        return NetPort(self.host, self.port, self.code)

    def find(self, probe_serial=True):
        """Like :func:`pharos.air.stick.find`."""
        info = {"state": "none", "network": True, "host": self.host, "tty": self.tty, "board": BOARD,
                "board_name": stick.board(BOARD)["name"], "flash_without_button": True}
        try:
            info["link"] = self.state()
            info["board"] = _board(info["link"].get("board"))
            info["board_name"] = stick.board(info["board"])["name"]
        except (OSError, ValueError, http.client.HTTPException) as reason:
            return dict(info, error="Der Stick unter %s ist nicht erreichbar (%s)" % (self.host, reason))
        if not probe_serial:
            return dict(info, state="serial")
        try:
            with self.open() as port:
                version = stick.ask_version(port)
        except OSError as reason:
            return dict(info, state="error", error=str(reason))
        if version and version.startswith("pharos-radio"):
            return dict(info, state="pharos", version=version)
        return dict(info, state="foreign")

    # -------------------------------------------------------------------------- the stick itself
    def _ask(self, method, path, body=None, headers=None, timeout=5.0):
        connection = http.client.HTTPConnection(self.host, self._http_port, timeout=timeout)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read(8192).decode("utf-8"))
        finally:
            connection.close()

    def state(self):
        status, body = self._ask("GET", "/api/status", timeout=3.0)
        if status != 200 or not isinstance(body, dict) or body.get("device") != "pharos-link":
            raise ValueError("dort antwortet kein Pharos-Stick")
        return body

    def post(self, path, body=b"", timeout=10.0):
        """A request that changes something, signed with the access code."""
        nonce = str(self._ask("GET", "/api/nonce")[1].get("nonce"))
        digest = hashlib.sha256(body).hexdigest()
        try:
            status, reply = self._ask("POST", path, body, {
                "X-Nonce": nonce, "X-Digest": digest, "X-Answer": answer(self.code, "\n".join((nonce, path, digest))),
                "Content-Type": "application/octet-stream"}, timeout)
        except ConnectionError as reason:              # it hangs up in the middle of a body it does not want
            raise stick.StickError("Der Stick hat die Uebertragung abgebrochen (%s)" % reason) from reason
        if status != 200:
            raise stick.StickError("Der Zugangscode des Sticks stimmt nicht" if reply.get("error") == "wrong_code" else
                                   "Der Stick hat abgelehnt: %s" % reply.get("error"))
        return reply

    def start_radio(self, bootloader=False):
        """Start the radio chip again, into its own program or its bootloader."""
        self.post("/api/radio/bootloader" if bootloader else "/api/radio/restart")

    def update_link(self, say=lambda *_: None, patience=60.0):
        """Bring the link firmware to the version bundled with this Pharos, up or down.  True if it was written."""
        now = self.state()
        board = _board(now.get("board"))
        manifest = bundled(board)
        if manifest is None or now["version"] == manifest["version"]:
            return False
        with open(manifest["path"], "rb") as handle:
            data = handle.read()
        if hashlib.sha256(data).hexdigest() != manifest["sha256"] or check_image(data, board) != manifest["version"]:
            raise stick.StickError("Pruefsumme der mitgelieferten Netzwerk-Firmware stimmt nicht")
        say("link")
        self.post("/api/update", data, timeout=90.0)
        end = time.monotonic() + patience
        while time.monotonic() < end:
            self._sleep(2.0)
            try:
                now = self.state()
            except (OSError, ValueError, http.client.HTTPException):
                continue
            if now["version"] == manifest["version"]:
                return True
        raise stick.StickError("Der Stick laeuft nach dem Update nicht mit der neuen Version")

    def flash(self, progress=None):
        """Both programs of the stick: the one for the network first, it carries the other."""
        say = progress or (lambda *_: None)
        try:
            linked = self.update_link(say)
            found = self.find()
        except (OSError, ValueError, http.client.HTTPException) as reason:
            raise stick.StickError(str(reason))
        if found["state"] in ("none", "error"):
            raise stick.StickError(found.get("error") or "Der Stick antwortet nicht")
        return dict(stick.flash_serial(found, progress=progress, opener=self.open, starter=self.start_radio),
                    link_updated=linked)
