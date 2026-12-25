"""Start Pharos: ``python -m pharos`` or the ``pharos`` service."""
import argparse
import os
import signal
import sys
import threading

from .. import __version__
from ..air.netstick import Remote
from ..plant.store import Store
from ..system import network, update
from . import api
from .gateway import GatewayRadio
from .radio import Radio
from .service import STICK_FILE, Service

DEFAULT_CONFIG = "/etc/pharos/pharos.toml"
DEFAULTS = {"api": {"host": "0.0.0.0", "port": 8788}, "data": {"dir": None},
            "radio": {"port": "auto", "sending": "allowed", "power_dbm": 8, "log": ""}}


def load_config(path):
    """Read the settings file; anything missing keeps its default."""
    config = {section: dict(values) for section, values in DEFAULTS.items()}
    if path and os.path.exists(path):
        try:
            import tomllib
        except ImportError:                        # Python < 3.11
            import tomli as tomllib
        with open(path, "rb") as handle:
            for section, values in tomllib.load(handle).items():
                if section in config and isinstance(values, dict):
                    config[section].update(values)
    return config


def build(config, demo=False):
    store = Store(config["data"]["dir"])
    network.STATE_DIR = store.directory
    if not os.environ.get("PHAROS_UPDATE_DIR"):
        update.use_directory(os.path.join(store.directory, "update"))
    if demo:
        return Service(store, None, demo=True)
    service = [None]

    def stick():
        away = store.read(STICK_FILE) or {}                        # a stick on the network, set by the assistant
        remote = Remote(away["host"], away.get("code")) if away.get("host") else None
        return Radio(store, lambda *args: service[0].on_samples(*args), lambda *args: service[0].on_text(*args),
                     lambda *args: service[0].on_stranger(*args), port=config["radio"]["port"],
                     may_send=str(config["radio"]["sending"]).lower() in ("allowed", "on", "true", "1"),
                     power_dbm=int(config["radio"]["power_dbm"]), log_path=config["radio"].get("log") or None,
                     remote=remote)

    def gateway(settings):
        return GatewayRadio(store, lambda *args: service[0].on_samples(*args),
                            lambda *args: service[0].on_text(*args), settings)

    via = (store.read("network.json") or {}).get("via") or {}      # set by the setup assistant
    service[0] = Service(store, gateway(via) if via.get("kind") == "gateway" else stick(),
                         backends={"stick": stick, "gateway": gateway})
    return service[0]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pharos", description="Local control for module-level PV optimizers.")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "import-v1", "version"])
    parser.add_argument("source", nargs="?", help="import-v1: data directory of a Pharos 1.x installation")
    parser.add_argument("-c", "--config", default=os.environ.get("PHAROS_CONFIG") or DEFAULT_CONFIG)
    parser.add_argument("--data", help="data directory (default /var/lib/pharos)")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--demo", action="store_true", help="made-up values, no radio stick")
    args = parser.parse_args(argv)
    if args.command == "version":
        print(__version__)
        return 0
    config = load_config(args.config)
    if args.data:
        config["data"]["dir"] = args.data
    if args.command == "import-v1":
        from . import migrate
        for line in migrate.run(args.source or migrate.DEFAULT_SOURCE, Store(config["data"]["dir"])):
            print(line)
        return 0
    service = build(config, demo=args.demo)
    host, port = args.host or config["api"]["host"], args.port or int(config["api"]["port"])
    server = api.serve(service, host, port)
    service.start()
    how = "demo" if args.demo else {"radio": "radio stick", "gateway": "gateway"}[service.via]
    print("pharos %s: %s on http://%s:%d, data in %s" % (__version__, how, host, port, service.store.directory),
          flush=True)
    done = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: done.set())
    done.wait()
    server.shutdown()
    service.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
