#!/usr/bin/env python3
"""Puts the built images and their manifest into the folder Pharos ships.  Usage: pack.py BUILD_DIR"""
import hashlib
import json
import os
import shutil
import sys

here, build = os.path.dirname(os.path.abspath(__file__)), sys.argv[1]
app = open(os.path.join(build, "pharos_link_esp32.bin"), "rb").read()
assert app[0] == 0xE9 and app[80:112].split(b"\0")[0] == b"pharos_link_esp32", "not the link firmware"
version = app[48:80].split(b"\0")[0].decode()
first = {0x1000: "bootloader/bootloader.bin", 0x8000: "partition_table/partition-table.bin",
         0xF000: "ota_data_initial.bin", 0x20000: "pharos_link_esp32.bin"}
whole = bytearray()
for at, name in sorted(first.items()):                     # one file for the first installation over USB
    data = open(os.path.join(build, name), "rb").read()
    assert len(whole) <= at, name
    whole += b"\xff" * (at - len(whole)) + data
with open(os.path.join(here, "pharos_link_esp32_usb.bin"), "wb") as out:
    out.write(whole)
shutil.copyfile(os.path.join(build, "pharos_link_esp32.bin"), os.path.join(here, "pharos_link_esp32.bin"))
manifest = {"file": "pharos_link_esp32.bin", "first": "pharos_link_esp32_usb.bin", "version": version, "chip": "ESP32",
            "board": "sonoff_dongle_m", "format": "esp", "tested": False, "sha256": hashlib.sha256(app).hexdigest(),
            "first_sha256": hashlib.sha256(whole).hexdigest()}
with open(os.path.join(here, "manifest.json"), "w") as out:
    json.dump(manifest, out, indent=1)
    out.write("\n")
print("version", version, len(app), "bytes,", len(whole), "for the first installation")
