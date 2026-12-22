#!/bin/bash -e
# Install the Pharos package into the image. In the chroot the package only
# enables its service; it starts on first boot. Web UI at http://pharos.local:8788
install -m 644 files/pharos.deb "${ROOTFS_DIR}/var/tmp/pharos.deb"
on_chroot <<'CHROOT'
apt-get update
apt-get install -y /var/tmp/pharos.deb
rm -f /var/tmp/pharos.deb
systemctl enable pharos.service
# Factory login: root / pharos over SSH (change with passwd after first login).
echo "root:pharos" | chpasswd
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/50-pharos.conf <<'SSHD'
PermitRootLogin yes
PasswordAuthentication yes
SSHD
CHROOT
