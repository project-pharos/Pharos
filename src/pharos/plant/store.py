"""Where Pharos keeps its data: one directory with a few small JSON files and the history database.

    plant.json      strings and modules
    network.json    network identity, module table and state of the coordinator (owner only: holds the key)
    stick.json      address and access code of a stick on the network (owner only)
    settings.json   everything the user can set
    versions.json   version text of every module
    energy.json     today's energy counter
    history.sqlite  measurements per minute
"""
import json
import os
import threading

DEFAULT_DIR = "/var/lib/pharos"


class Store:
    def __init__(self, directory=None):
        self.directory = directory or os.environ.get("PHAROS_DATA") or DEFAULT_DIR
        self._lock = threading.Lock()

    def path(self, name):
        return os.path.join(self.directory, name)

    def read(self, name, default=None):
        try:
            with open(self.path(name), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return default

    def write(self, name, data, private=False):
        """Replace a file in one step, so a power cut never leaves half a file."""
        with self._lock:
            os.makedirs(self.directory, exist_ok=True)
            target = self.path(name)
            draft = target + ".new"
            handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(data, out, indent=1, sort_keys=True)
                out.flush()
                os.fsync(out.fileno())
            os.replace(draft, target)

    def exists(self, name):
        return os.path.exists(self.path(name))
