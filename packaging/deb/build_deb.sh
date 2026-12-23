#!/usr/bin/env bash
# Build the Pharos .deb. Installs the pharos package, web UI and stick
# firmwares under /opt/pharos and a systemd service. Our own packaging.
set -euo pipefail
here="$(cd "$(dirname "$0")/../.." && pwd)"
ver="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/src/pharos/__init__.py")"
out="${1:-$here/dist}"; mkdir -p "$out"
# pre-releases sort before the release: 0.0.2a3 -> 0.0.2~a3
# The "1:" in front of the package version ranks above every package without it: the numbering
# started anew at 0.0.1, and earlier packages (0.2.x, 2.0.0 betas) must still be upgradable.
debver="$(echo "$ver" | sed -E 's/([0-9])(a|b|rc|\.dev)([0-9]+)$/\1~\2\3/')"
stage="$(mktemp -d)"; trap 'rm -rf "$stage"' EXIT

install -d "$stage/opt/pharos" "$stage/lib/systemd/system" "$stage/DEBIAN"
cp -a "$here/src/pharos" "$stage/opt/pharos/pharos"
cp -a "$here/webui" "$stage/opt/pharos/webui"
[ -d "$here/firmware" ] && cp -a "$here/firmware" "$stage/opt/pharos/firmware"
find "$stage/opt/pharos" -name '__pycache__' -type d -prune -exec rm -rf {} +
cp "$here"/packaging/systemd/*.service "$stage/lib/systemd/system/"
echo "$ver" > "$stage/opt/pharos/VERSION"
install -D -m 644 "$here/packaging/udev/99-pharos-radio.rules" "$stage/lib/udev/rules.d/99-pharos-radio.rules"
cp "$here/LICENSE" "$here/THIRD_PARTY_NOTICES.md" "$stage/opt/pharos/"
cp -a "$here/LICENSES" "$stage/opt/pharos/LICENSES"       # notices for the code inside the firmware images
install -d "$stage/etc/pharos"
install -m 644 "$here/packaging/deb/pharos.toml.default" "$stage/etc/pharos/pharos.toml"
# local changes survive package upgrades
echo /etc/pharos/pharos.toml > "$stage/DEBIAN/conffiles"

cat > "$stage/DEBIAN/control" <<CTL
Package: pharos
Version: 1:$debver
Architecture: all
Maintainer: The contributors
Depends: python3 (>= 3.11), python3-serial
Recommends: network-manager
Section: misc
Priority: optional
Homepage: https://github.com/project-pharos/Pharos
Description: local control for module-level PV optimizers
 Runs the 2.4 GHz radio network of module-level PV optimizers with a USB radio
 stick: reads every module, switches the plant, serves a web interface and an
 HTTP API.  No cloud.
CTL

cat > "$stage/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
install -d -m 755 /var/lib/pharos || true
# coming from Pharos 1.x: carry plant, network identity and history over once
if [ -d /var/lib/pharos/ffs ] && [ ! -e /var/lib/pharos/plant.json ]; then
  PYTHONPATH=/opt/pharos python3 -m pharos import-v1 /var/lib/pharos/ffs || true
fi
# the 1.x service is gone with its files; drop what still points to it
if [ ! -e /lib/systemd/system/pharosd.service ]; then
  systemctl disable pharosd.service 2>/dev/null || true
fi
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules || true
  udevadm trigger --subsystem-match=block --subsystem-match=tty || true
fi
systemctl daemon-reload || true
systemctl enable pharos.service || true
systemctl restart pharos.service || true
# say where to go on; on a system that is not running (building an image) there is no address yet
if [ -d /run/systemd/system ]; then
  port="$(sed -n 's/^port *= *\([0-9][0-9]*\).*/\1/p' /etc/pharos/pharos.toml 2>/dev/null | head -n 1)"
  address="$(hostname -I 2>/dev/null | cut -d ' ' -f 1)"
  echo ""
  echo "  Pharos is running. Open this address in a browser:"
  echo "      http://${address:-localhost}:${port:-8788}"
  echo ""
fi
POST
cat > "$stage/DEBIAN/prerm" <<'PRE'
#!/bin/sh
set -e
systemctl stop pharos.service || true
[ "$1" = "upgrade" ] || systemctl disable pharos.service || true
# written by Python while running, unknown to the package manager
find /opt/pharos -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
PRE
chmod 0755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/prerm"

deb="$out/pharos_${ver}_all.deb"
dpkg-deb --build --root-owner-group "$stage" "$deb"
echo "built $deb"
