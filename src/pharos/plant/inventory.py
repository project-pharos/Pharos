"""Which modules the plant has and how they are wired: inverter inputs, strings, modules."""
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field

from . import labels

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,14}")
NAME = re.compile(r"[^<>\"&\r\n]{0,64}")


@dataclass
class Module:
    label: str
    serial: str
    kind: str = ""


@dataclass
class String:
    name: str
    modules: list = field(default_factory=list)


@dataclass
class Input:
    """One input of the inverter (MPP tracker) with the strings connected to it."""
    name: str
    strings: list = field(default_factory=list)


@dataclass
class Plant:
    name: str = ""
    inputs: list = field(default_factory=list)
    prefix: str = ""                   # first six digits shared by all serial numbers

    def modules(self):
        return [module for group in self.inputs for string in group.strings for module in string.modules]

    def by_serial(self):
        return {module.serial: module for module in self.modules()}

    def placement(self):
        """label -> (input number, string number, position), all counted from 1."""
        return {module.label: (i + 1, j + 1, k + 1) for i, group in enumerate(self.inputs)
                for j, string in enumerate(group.strings) for k, module in enumerate(string.modules)}

    def to_dict(self):
        return {"name": self.name, "prefix": self.prefix, "inputs": [
            {"name": group.name, "strings": [
                {"name": string.name, "modules": [
                    {"label": m.label, "serial": m.serial, "kind": m.kind} for m in string.modules]}
                for string in group.strings]} for group in self.inputs]}

    @classmethod
    def from_dict(cls, data):
        return cls(name=data.get("name", ""), prefix=data.get("prefix", ""), inputs=[
            Input(group.get("name", ""), [
                String(string.get("name", ""), [Module(m["label"], m["serial"], m.get("kind", ""))
                                                 for m in string.get("modules", [])])
                for string in group.get("strings", [])]) for group in data.get("inputs", [])])


def common_prefix(serials):
    """The prefix when all given serial numbers share one, else None."""
    prefixes = {serial[:6] for serial in serials}
    return prefixes.pop() if len(prefixes) == 1 else None


def from_form(form, prefix=""):
    """Check what the user entered.  Returns ``(plant, problems)``; with problems nothing must be saved.

    A module is given by its serial number or its sticker code.  The first complete serial number
    fixes the prefix of the plant, which sticker codes need.
    """
    problems = []
    name = str(form.get("name") or "").strip() or "Plant"
    if not NAME.fullmatch(name):
        problems.append({"field": "name", "error": "invalid name"})
    typed = [str(m.get("id") or m.get("serial") or "") for g in form.get("mppts") or [] for s in g.get("strings") or []
             for m in s.get("modules") or []]
    complete = [s for s in map(labels.clean_serial, typed) if s]
    prefix = (prefix or (complete[0][:6] if complete else "")).upper()
    plant = Plant(name=name, prefix=prefix)
    seen_labels, seen_serials = set(), set()
    for gi, group in enumerate(form.get("mppts") or []):
        entry = Input(str(group.get("comments") or group.get("name") or "Input %d" % (gi + 1)).strip())
        if not NAME.fullmatch(entry.name):
            problems.append({"field": "mppt", "error": "invalid name", "label": entry.name})
        for si, string in enumerate(group.get("strings") or []):
            row = String(str(string.get("comments") or string.get("name") or "String %d" % (si + 1)).strip())
            if not NAME.fullmatch(row.name):
                problems.append({"field": "string", "error": "invalid name", "label": row.name})
            for module in string.get("modules") or []:
                label = str(module.get("label") or "").strip()
                where = {"mppt": gi, "string": si, "label": label}
                if not LABEL.fullmatch(label):
                    problems.append(dict(where, field="label", error="invalid label"))
                elif label in seen_labels:
                    problems.append(dict(where, field="label", error="duplicate label"))
                seen_labels.add(label)
                serial = ""
                try:
                    serial, _code = labels.identify(module.get("id") or module.get("serial") or "", prefix)
                except labels.NotAModule as reason:
                    problems.append(dict(where, field="id", error=str(reason)))
                if serial in seen_serials:
                    problems.append(dict(where, field="id", error="duplicate module"))
                if serial:
                    seen_serials.add(serial)
                row.modules.append(Module(label, serial, str(module.get("type") or module.get("kind") or "")))
            entry.strings.append(row)
        plant.inputs.append(entry)
    return plant, problems


def to_form(plant):
    """The shape the web interface works with."""
    return {"name": plant.name, "prefix": plant.prefix, "mppts": [
        {"comments": group.name, "strings": [
            {"comments": string.name, "modules": [
                {"label": m.label, "id": m.serial, "type": m.kind, "barcode": labels.code_of(m.serial)}
                for m in string.modules]} for string in group.strings]} for group in plant.inputs]}


def form_from_controller_file(text):
    """Read the plant file of a previous controller (XML) into the form shape, for review before saving."""
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as reason:
        raise ValueError("not a plant file: %s" % reason)
    array = root if root.tag == "Array" else root.find("Array")
    if array is None:
        raise ValueError("not a plant file: no array found")
    return {"name": array.get("Name", ""), "mppts": [
        {"comments": group.get("Comments", ""), "strings": [
            {"comments": string.get("Comments", ""), "modules": [
                {"label": m.get("Label", ""), "id": m.get("ID", ""), "type": m.get("Type", "")}
                for m in string.findall("Module")]} for string in group.findall("String")]}
        for group in array.findall("Subarray")]}
