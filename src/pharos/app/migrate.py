"""One-time import of the data of a Pharos 1.x installation.

Reads the old files and writes the new ones; the old directory is left untouched.  Imported are the
plant (names, strings), the network identity with the module table, the module versions, the energy
counter, the chart sections and the history database.
"""
import json
import os
import shutil
import sqlite3
import tempfile

from ..air.coordinator import DEFAULT_ADMISSION
from ..plant import inventory
from ..wired.reader import identity_from_block

DEFAULT_SOURCE = "/var/lib/pharos/ffs"


def _read(path):
    try:
        with open(path, encoding="latin-1") as handle:
            return handle.read()
    except OSError:
        return None


def _json(path):
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


_NAMED = ("pharos_radio.json", "pharos_energy.json", "pharos_ui.json", "pharos_history.db")


def _files(source):
    """What the old directory holds, wherever it lies: the named files, every XML file, the version lists."""
    found = {"*.xml": [], "*.versioncache": []}
    for folder, _folders, names in os.walk(source):
        for name in sorted(names):
            path = os.path.join(folder, name)
            if name in _NAMED:
                found.setdefault(name, path)
            for pattern in ("*.xml", "*.versioncache"):
                if name.endswith(pattern[1:]):
                    found[pattern].append(path)
    return found


def _plant_form(found):
    """The plant description among the XML files: the one that lists the most modules."""
    best, most = None, 0
    for path in found["*.xml"]:
        try:
            form = inventory.form_from_controller_file(_read(path) or "")
        except ValueError:
            continue
        count = sum(len(string["modules"]) for group in form["mppts"] for string in group["strings"])
        if count > most:
            best, most = form, count
    return best


def run(source, store, overwrite=False):
    """Import from ``source`` into ``store``.  Yields one line per step for the log."""
    if not os.path.isdir(source):
        yield "nothing to import: %s does not exist" % source
        return
    if store.exists("plant.json") and not overwrite:
        yield "skipped: %s already holds a plant" % store.directory
        return
    found = _files(source)

    prefix = ""
    stick = _json(found.get("pharos_radio.json"))
    if stick and stick.get("gw_cfg"):
        block = bytes.fromhex(stick["gw_cfg"])
        table = {str(int(short_id)): {"serial": serial.upper(), "found": True}
                 for short_id, serial in (stick.get("table") or {}).items()}
        prefix = inventory.common_prefix([entry["serial"] for entry in table.values()]) or ""
        known = any(block[15:31]) and block[1] & 0x1F in range(11, 27)
        store.write("network.json", {
            "identity": identity_from_block(block).to_dict() if known else None, "modules": table,
            "epoch": int(stick.get("run", 0)), "power_on": stick.get("pv", 1) != 0,
            "sending": bool(stick.get("tx_active")),
            "admission": list(stick.get("beacon_slt") or DEFAULT_ADMISSION),
            "always_open": stick.get("always_open", True)}, private=True)
        yield "network: identity %s, %d modules, sending %s" % (
            "with key" if known else "missing", len(table), "on" if stick.get("tx_active") else "off")
    else:
        yield "network: no stick state found"

    form = _plant_form(found)
    if form:
        plant, problems = inventory.from_form(form, prefix)
        if problems:
            yield "plant: not imported, %d problems (first: %s)" % (len(problems), problems[0])
        else:
            store.write("plant.json", plant.to_dict())
            yield "plant: %r with %d modules" % (plant.name, len(plant.modules()))
    else:
        yield "plant: no inventory found"

    versions = {}
    for path in found.get("*.versioncache", ()):
        for line in (_read(path) or "").splitlines():
            fields = line.split("|")
            if len(fields) >= 2 and len(fields[0].strip()) == 16 and not line.startswith("#"):
                versions[fields[0].strip().upper()] = fields[1].strip()
    if versions:
        store.write("versions.json", versions)
    yield "versions: %d modules" % len(versions)

    energy = _json(found.get("pharos_energy.json"))
    if energy:
        store.write("energy.json", energy)
    sections = (_json(found.get("pharos_ui.json")) or {}).get("sections")
    if sections:
        store.write("settings.json", {"sections": sections})
    yield "energy counter: %s, chart sections: %s" % ("yes" if energy else "no", "yes" if sections else "no")

    old_db = found.get("pharos_history.db")
    if old_db:
        os.makedirs(store.directory, exist_ok=True)
        # work on a copy next to the new data: opening the old file would create files beside it
        with tempfile.TemporaryDirectory(dir=store.directory) as scratch:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(old_db + suffix):
                    shutil.copy2(old_db + suffix, os.path.join(scratch, "history" + suffix))
            origin = sqlite3.connect(os.path.join(scratch, "history"))
            copy = sqlite3.connect(store.path("history.sqlite"))
            try:
                origin.backup(copy)
                rows = copy.execute("SELECT COUNT(*) FROM minute").fetchone()[0]
            finally:
                origin.close()
                copy.close()
        yield "history: %d minute values" % rows
    else:
        yield "history: no database found"
