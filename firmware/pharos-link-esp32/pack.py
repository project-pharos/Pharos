#!/usr/bin/env python3
"""Puts the built images and their manifest into the folder Pharos ships.  Usage: pack.py TARGET BUILD_DIR"""
import hashlib
import json
import os
import shutil
import sys

TARGETS = {"esp32": ("ESP32", "sonoff_dongle_m", 0x1000, "."),
           "esp32s3": ("ESP32-S3", "sonoff_dongle_mp10", 0, "../pharos-link-esp32s3")}
target, build = sys.argv[1:]
chip, board, boot, folder = TARGETS[target]
name = "pharos_link_" + target
out_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), folder))
os.makedirs(out_dir, exist_ok=True)
app = open(os.path.join(build, name + ".bin"), "rb").read()
assert app[0] == 0xE9 and app[80:112].split(b"\0")[0] == name.encode(), "not the link firmware"
version = app[48:80].split(b"\0")[0].decode()
first = {boot: "bootloader/bootloader.bin", 0x8000: "partition_table/partition-table.bin",
         0xF000: "ota_data_initial.bin", 0x20000: name + ".bin"}
whole = bytearray()
for at, part in sorted(first.items()):                     # one file for the first installation over USB
    data = open(os.path.join(build, part), "rb").read()
    assert len(whole) <= at, part
    whole += b"\xff" * (at - len(whole)) + data
with open(os.path.join(out_dir, name + "_usb.bin"), "wb") as out:
    out.write(whole)
shutil.copyfile(os.path.join(build, name + ".bin"), os.path.join(out_dir, name + ".bin"))
manifest = {"file": name + ".bin", "first": name + "_usb.bin", "version": version, "chip": chip,
            "board": board, "format": "esp", "tested": False, "sha256": hashlib.sha256(app).hexdigest(),
            "first_sha256": hashlib.sha256(whole).hexdigest()}
with open(os.path.join(out_dir, "manifest.json"), "w") as out:
    json.dump(manifest, out, indent=1)
    out.write("\n")
print("version", version, len(app), "bytes,", len(whole), "for the first installation")
