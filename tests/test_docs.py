"""The documentation points at files that exist, and the firmware images come with their notices."""
import hashlib
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {".git", "dist", "node_modules", ".pytest_cache", "__pycache__", ".claude"}

# PolyForm Noncommercial License 1.0.0 as published by the PolyForm Project
POLYFORM_NONCOMMERCIAL = "c0ea4a896d2c8c394b29f9427589996db826cd501c512279ff0ed3ef48fabbe5"


def documents():
    for folder, names, files in os.walk(ROOT):
        names[:] = [name for name in names if name not in SKIP]
        for name in files:
            if name.endswith(".md"):
                yield os.path.join(folder, name)


def test_relative_links_resolve():
    dead = []
    for path in documents():
        text = open(path, encoding="utf-8").read()
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
            if re.match(r"[a-z]+:", target):
                continue
            if not os.path.exists(os.path.normpath(os.path.join(os.path.dirname(path), target))):
                dead.append((os.path.relpath(path, ROOT), target))
    assert not dead, dead


def test_every_shipped_firmware_image_has_its_notices():
    notices = open(os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"), encoding="utf-8").read()
    listed = set(re.findall(r"\]\((LICENSES/[^)]+)\)", notices))
    assert listed and listed == {"LICENSES/" + name for name in os.listdir(os.path.join(ROOT, "LICENSES"))}
    firmware = os.path.join(ROOT, "firmware")
    for folder in sorted(os.listdir(firmware)):
        manifest = os.path.join(firmware, folder, "manifest.json")
        if os.path.exists(manifest):
            image = json.load(open(manifest, encoding="utf-8"))["file"]
            assert os.path.exists(os.path.join(firmware, folder, image))
            assert "firmware/%s/%s" % (folder, image) in notices, image
    assert "cp -a \"$here/LICENSES\"" in open(os.path.join(ROOT, "packaging", "deb", "build_deb.sh"), encoding="utf-8").read()


def test_the_licence_text_is_complete():
    text = open(os.path.join(ROOT, "LICENSE"), encoding="utf-8").read()
    own, standard = text.split("\n---\n\n")
    assert own.startswith("Required Notice: Copyright") and "# Additional permission: your own plant" in own
    # the standard text may only carry its name while it is unchanged
    assert hashlib.sha256(standard.encode("utf-8")).hexdigest() == POLYFORM_NONCOMMERCIAL


def test_the_makerdiary_firmware_keeps_its_own_licence():
    """Its USB ID comes from a registry for open-source projects."""
    text = open(os.path.join(ROOT, "firmware", "pharos-radio", "LICENSE"), encoding="utf-8").read()
    assert text.split()[:6] == ["GNU", "GENERAL", "PUBLIC", "LICENSE", "Version", "3,"]
    assert "GPL-3.0" in open(os.path.join(ROOT, "firmware", "pharos-radio", "README.md"), encoding="utf-8").read()


def test_examples_of_sticker_codes_are_right():
    """A serial number and a sticker code shown side by side must belong together."""
    import sys
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from pharos.plant import labels
    pair = re.compile(r"\b([0-9A-F]{16})\b[^\n]*?\b([0-9A-F]{1,10}-[0-9A-F]{0,9}[%s])(?![0-9A-Za-z])" % labels.LETTERS)
    seen = 0
    for folder, names, files in os.walk(ROOT):
        names[:] = [name for name in names if name not in SKIP and name != "LICENSES"]
        for name in files:
            if name.endswith((".json", ".js", ".md", ".py", ".html")) and name != "test_docs.py":
                text = open(os.path.join(folder, name), encoding="utf-8", errors="replace").read()
                for serial, code in pair.findall(text):
                    seen += 1
                    assert labels.code_of(serial) == code, (name, serial, code)
    assert seen >= 3                     # the hint in both languages and the note in labels.py
