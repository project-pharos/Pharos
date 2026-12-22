#!/usr/bin/env bash
# Baut die Funkstick-Firmware neu: firmware/pharos-radio/build.sh [ARBEITSORDNER]
# Braucht: git, make, python3, gcc-arm-none-eabi, libnewlib-arm-none-eabi (Debian/Raspberry Pi OS: apt install ...).
# Ergebnis: pharos_radio_mdk.uf2 + manifest.json (sha256) hier im Ordner.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:-$HOME/.cache/pharos-radio-build}"
TINYUSB_TAG=0.17.0
TINYUSB_REV=5217cee5de4cd555018da90f9f1bcc87fb1c1d3a
mkdir -p "$WORK"
if [ ! -d "$WORK/tinyusb" ]; then
    git clone -q --depth 1 --branch "$TINYUSB_TAG" https://github.com/hathach/tinyusb.git "$WORK/tinyusb"
    (cd "$WORK/tinyusb" && python3 tools/get_deps.py nrf)
fi
T="$WORK/tinyusb"
[ "$(git -C "$T" rev-parse HEAD)" = "$TINYUSB_REV" ] || {
    echo "Falscher TinyUSB-Stand im Cache; separaten Arbeitsordner verwenden." >&2
    exit 1
}
for spec in \
    hw/mcu/nordic/nrfx:7c47cc0a56ce44658e6da2458e86cd8783ccc4a2 \
    lib/CMSIS_5:20285262657d1b482d132d20d755c8c330d55c1f; do
    dep="${spec%:*}"; rev="${spec#*:}"
    [ "$(git -C "$T/$dep" rev-parse HEAD)" = "$rev" ] || {
        echo "Falscher Abhaengigkeitsstand: $dep; separaten Arbeitsordner verwenden." >&2
        exit 1
    }
done
mkdir -p "$T/hw/bsp/nrf/boards/mdk_dongle" "$T/examples/device/pharos_sniffer/src"
cp "$HERE"/src/board/mdk_dongle/* "$T/hw/bsp/nrf/boards/mdk_dongle/"
cp "$HERE"/src/app/Makefile "$T/examples/device/pharos_sniffer/"
cp "$HERE"/src/app/src/* "$T/examples/device/pharos_sniffer/src/"
make -C "$T/examples/device/pharos_sniffer" BOARD=mdk_dongle -j"$(nproc)" all uf2 >/dev/null
cp "$T/examples/device/pharos_sniffer/_build/mdk_dongle/pharos_sniffer.uf2" "$HERE/pharos_radio_mdk.uf2"
python3 - "$HERE" <<'PY'
import hashlib, json, sys
p = sys.argv[1] + "/"
m = json.load(open(p + "manifest.json"))
m["sha256"] = hashlib.sha256(open(p + m["file"], "rb").read()).hexdigest()
json.dump(m, open(p + "manifest.json", "w"), indent=1)
print("ok", m["file"], m["sha256"])
PY
