#!/usr/bin/env bash
# Baut das fertige Raspberry-Pi-Image von Pharos: Raspberry Pi OS Lite (64 Bit) + Pharos-.deb, mit pi-gen
# (offizielles Bauwerkzeug von Raspberry Pi, im Docker-Container). Laeuft in GitHub Actions
# (.github/workflows/release.yml); geht auch auf jedem Linux mit Docker (ARM-Emulation richtet pi-gen im
# privilegierten Container selbst ein).
#
#   image/pi-gen/build_image.sh <pharos_X_all.deb> [AUSGABEORDNER]     -> pharos_<version>_rpi-arm64.img.xz
#
# Umgebung: PI_GEN_REF  pi-gen-Tag (Standard unten; Zweig arm64 = 64 Bit, Raspberry Pi 3/4/5/Zero 2 W)
#           PHAROS_VERSION  Version im Dateinamen (Standard: aus dem .deb-Namen)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
DEB="$(realpath "${1:?Aufruf: build_image.sh <pharos.deb> [ausgabe]}")"
OUT="$(mkdir -p "${2:-$ROOT/dist}" && cd "${2:-$ROOT/dist}" && pwd)"
PI_GEN_REF="${PI_GEN_REF:-2026-12-09-raspios-trixie-arm64}"
VER="${PHAROS_VERSION:-$(basename "$DEB" | sed -E 's/^pharos_(.*)_all\.deb$/\1/')}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

git clone -q --depth 1 --branch "$PI_GEN_REF" https://github.com/RPi-Distro/pi-gen.git "$WORK/pi-gen"
cp -a "$HERE/stage-pharos" "$WORK/pi-gen/"
install -m 644 "$DEB" "$WORK/pi-gen/stage-pharos/00-pharos/files/pharos.deb"
touch "$WORK/pi-gen/stage2/SKIP_IMAGES"          # nur unser Image exportieren, nicht zusaetzlich das Lite-Image
sed "s/@VERSION@/$VER/" "$HERE/config.in" > "$WORK/pi-gen/config"
( cd "$WORK/pi-gen" && ./build-docker.sh )
IMG="$(ls "$WORK/pi-gen/deploy/"*.img.xz | head -1)"
[ -f "$IMG" ] || { echo "build_image.sh: kein Image in deploy/" >&2; exit 1; }
mv "$IMG" "$OUT/pharos_${VER}_rpi-arm64.img.xz"
echo "$OUT/pharos_${VER}_rpi-arm64.img.xz"
