"""HTTP interface: serves the web interface and answers its requests with JSON.

Requests that switch or change something are POST and need ``"confirm": true`` in the body; without
it they are answered with 409 and ``needs_confirm``.
"""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from .. import __version__
from ..air import interference, stick
from ..system import network, update
from . import public, settings
from .service import Refused, need_confirm

CONTENT_TYPES = {"html": "text/html; charset=utf-8", "js": "application/javascript", "css": "text/css",
                 "json": "application/json", "png": "image/png", "svg": "image/svg+xml", "ico": "image/x-icon"}


def default_webui():
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = (os.environ.get("PHAROS_WEBUI"), os.path.join(os.path.dirname(package), "webui"),
                  os.path.join(os.path.dirname(os.path.dirname(package)), "webui"))
    return next((c for c in candidates if c and os.path.isdir(c)), candidates[1])


def _radio(service):
    if service.radio is None:
        raise Refused("no_radio")
    return service.radio


def _flash(service, body):
    need_confirm(body, "writing the stick firmware")
    steps = []
    try:
        return dict(_radio(service).flash(steps.append), steps=steps)
    except stick.StickError as reason:
        raise Refused(str(reason), steps=steps)


def _scan(service, body):
    if not _radio(service).wait_scan():
        raise Refused("stick_not_ready")
    return {"ok": True}


def _wifi_overlap(service):
    channel = service.radio.coordinator.channel if service.radio else 22
    try:
        wifi = interference.wifi_scan_cached(int(channel))
    except Exception as reason:                    # noqa: BLE001
        wifi = {"ok": False, "error": str(reason)}
    return {"channel": channel, "wifi": wifi,
            "interference": service.radio.interference.summary() if service.radio else None}


def _power(on):
    return lambda service, body: service.set_power(dict(body, on=on) if on is not None else body)


GET = {
    "/api/health": lambda s, q: {"ok": True, "version": __version__},
    "/api/state": lambda s, q: s.state(),
    "/api/status": lambda s, q: s.state(),
    "/api/modules": lambda s, q: s.state()["modules"],
    "/api/inventory": lambda s, q: s.inventory(),
    "/api/history": lambda s, q: s.history_points(),
    "/api/modules/history": lambda s, q: s.module_history(q.get("label", "")),
    "/api/day": lambda s, q: s.day(q.get("date") or __import__("time").strftime("%Y-%m-%d"), q.get("bin") or 300),
    "/api/day/dates": lambda s, q: s.days(),
    "/api/day/sections": lambda s, q: {"sections": s.sections()},
    "/api/compare": lambda s, q: s.compare(),
    "/api/mesh/topology": lambda s, q: s.topology(),
    "/api/mesh/nodes": lambda s, q: s.nodes(),
    "/api/mesh/status": lambda s, q: s.radio_summary(),
    "/api/radio/stick": lambda s, q: _radio(s).status(),
    "/api/radio/wifi": lambda s, q: _wifi_overlap(s),
    "/api/setup": lambda s, q: s.setup(),
    "/api/setup/identity": lambda s, q: _radio(s) and s.identity(),
    "/api/setup/modules": lambda s, q: s.found_modules(),
    "/api/setup/search": lambda s, q: s.search_status(),
    "/api/v1/plant": lambda s, q: public.plant(s, q.get("lang", "de")),
    "/api/system/network": lambda s, q: network.network_status(),
    "/api/system/network/pending": lambda s, q: network.network_pending(),
    "/api/system/time": lambda s, q: network.time_status(),
    "/api/update": lambda s, q: update.overview(),
}

POST = {
    "/api/inventory": lambda s, b: s.save_inventory(b),
    "/api/inventory/check_id": lambda s, b: s.check_id(b.get("value", "")),
    "/api/inventory/import": lambda s, b: s.import_inventory(b.get("xml", ""), apply=b.get("apply") is True),
    "/api/action/pv": _power(None),
    "/api/action/power.pv_on": _power(True),
    "/api/action/power.pv_off": _power(False),
    "/api/radio/tx": lambda s, b: s.set_sending(b),
    "/api/radio/scan": _scan,
    "/api/radio/flash": _flash,
    "/api/radio/connection": lambda s, b: _radio(s) and s.choose_stick(b),
    "/api/setup/gateway/read": lambda s, b: _radio(s) and s.read_gateway(b),
    "/api/setup/gateway/adopt": lambda s, b: _radio(s) and s.adopt_gateway(b),
    "/api/setup/gateway/use": lambda s, b: _radio(s) and s.use_gateway(b),
    "/api/setup/gateway/passive": lambda s, b: _radio(s) and s.gateway_passive(b),
    "/api/setup/identity/new": lambda s, b: _radio(s) and s.new_identity(b),
    "/api/setup/identity/enter": lambda s, b: _radio(s) and s.enter_identity(b),
    "/api/setup/identity/reveal": lambda s, b: _radio(s) and s.reveal_key(b),
    "/api/setup/search/start": lambda s, b: _radio(s) and s.search_start(b),
    "/api/setup/search/accept": lambda s, b: _radio(s) and s.search_accept(b),
    "/api/setup/search/stop": lambda s, b: s.search_stop(),
    "/api/setup/modules/forget": lambda s, b: _radio(s) and s.forget_module(b),
    "/api/day/sections": lambda s, b: s.save_sections(b.get("key"), b.get("splits")),
    "/api/system/network/keep": lambda s, b: network.keep_network(b.get("token")),
    "/api/system/network/revert": lambda s, b: network.revert_network(b.get("token")),
    "/api/update/config": lambda s, b: update.save_config(b),
}


def make_handler(service, webui_dir):
    registry = settings.load(webui_dir)
    webui_dir = os.path.abspath(webui_dir)

    class Handler(BaseHTTPRequestHandler):
        server_version = "Pharos/" + __version__

        def log_message(self, *args):
            pass

        def _send(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, status=200):
            self._send(status, json.dumps(data).encode("utf-8"))

        def _answer(self, work):
            try:
                result = work()
            except Refused as refusal:
                return self._json(refusal.body, refusal.status)
            except Exception as reason:            # noqa: BLE001 - report, never hide
                return self._json({"ok": False, "error": str(reason)}, 500)
            if result is None:
                return self._json({"error": "not found", "path": self.path.split("?")[0]}, 404)
            status = 400 if isinstance(result, dict) and result.get("ok") is False and result.get("errors") else 200
            return self._json(result, status)

        def do_GET(self):                           # noqa: N802
            path, _, query = self.path.partition("?")
            params = {key: values[0] for key, values in parse_qs(query).items()}
            if path in GET:
                return self._answer(lambda: GET[path](service, params))
            if path == "/api/settings/registry":
                return self._json(registry)
            if path == "/api/settings/values":
                return self._answer(lambda: settings.values(registry, service))
            if path == "/api/settings/meta":
                return self._json({})
            if path.startswith("/api/view/"):
                view = settings.VIEWS.get(path[len("/api/view/"):])
                return self._answer(lambda: view(service) if view else None)
            if path.startswith("/api/"):
                return self._json({"error": "not found", "path": path}, 404)
            return self._file(path)

        def do_POST(self):                          # noqa: N802
            path = self.path.split("?")[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}") if length else {}
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json({"ok": False, "error": "the body must be a JSON object"}, 400)
            if path in POST:
                return self._answer(lambda: POST[path](service, body))
            if path == "/api/settings":
                return self._answer(lambda: settings.apply(registry, body.get("values") or {},
                                                           body.get("confirm") or [], service))
            if path.startswith("/api/action/"):
                return self._answer(lambda: settings.run_action(path[len("/api/action/"):], service, body))
            return self._json({"error": "not found", "path": path}, 404)

        def _file(self, path):
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            full = os.path.normpath(os.path.join(webui_dir, name))
            if not full.startswith(webui_dir + os.sep) or not os.path.isfile(full):
                return self._json({"error": "not found", "path": path}, 404)
            with open(full, "rb") as handle:
                self._send(200, handle.read(), CONTENT_TYPES.get(full.rsplit(".", 1)[-1], "application/octet-stream"))

    return Handler


def serve(service, host, port, webui_dir=None):
    """Start answering in a background thread and return the server."""
    server = ThreadingHTTPServer((host, port), make_handler(service, webui_dir or default_webui()))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
    return server
