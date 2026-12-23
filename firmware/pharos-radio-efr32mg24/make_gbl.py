#!/usr/bin/env python3
"""Packs the application into a GBL file, the upload format of the Gecko bootloader, and writes manifest.json.

A GBL file is a row of tags, each ``id(4) length(4) data`` in little-endian: header, application, program data and an
end tag with a CRC-32 over everything before the CRC.
"""
import hashlib
import json
import os
import struct
import sys
import zlib

BASE, FLASH_END = 0x08006000, 0x08180000
MAGIC = bytes.fromhex("13b779fac925ddb7adf3cfe0f1b614b8")
NAME, VERSION = "pharos_radio_efr32mg24.gbl", "0.5.1"


def tag(kind, data):
    return struct.pack("<II", kind, len(data)) + data


def pack(image):
    image += b"\xff" * (-len(image) % 4)
    assert BASE + len(image) <= FLASH_END, "image too large"
    stack, reset = struct.unpack_from("<II", image)
    assert 0x20000000 < stack <= 0x20040000 and BASE < reset < BASE + len(image) and reset & 1, "vector table"
    properties = struct.unpack_from("<I", image, 13 * 4)[0] - BASE      # the bootloader looks for them here
    assert image[properties:properties + 16] == MAGIC, "application properties"
    application = image[properties + 28:properties + 56]
    body = tag(0x03A617EB, struct.pack("<II", 0x03000000, 0)) + tag(0xF40A0AF4, application)
    body += tag(0xFD0303FD, struct.pack("<I", BASE) + image) + struct.pack("<II", 0xFC0404FC, 4)
    return body + struct.pack("<I", zlib.crc32(body))


def main(source, folder):
    with open(source, "rb") as f:
        data = pack(f.read())
    with open(os.path.join(folder, NAME), "wb") as f:
        f.write(data)
    manifest = {"file": NAME, "version": VERSION, "name": "Leuchtfeuer", "board": "sonoff_dongle_m", "chip": "EFR32MG24",
                "format": "gbl", "sha256": hashlib.sha256(data).hexdigest(), "tested": False}
    with open(os.path.join(folder, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
        f.write("\n")
    print("ok", NAME, len(data), manifest["sha256"])


if __name__ == "__main__":
    main(*sys.argv[1:3])
