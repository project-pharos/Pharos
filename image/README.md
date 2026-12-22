# Pharos Raspberry Pi image

A ready-to-flash Raspberry Pi OS image with Pharos preinstalled: the service,
the web UI and the USB-serial drivers. First-run setup happens in the browser
at `http://pharos.local:8788`.

- Built with [pi-gen](https://github.com/RPi-Distro/pi-gen); see
  `pi-gen/config.in` and the `stage-pharos` stage.
- Factory login: SSH `root` / `pharos` — change it with `passwd` on first login.
- No cloud service is contacted, except GitHub for the update check (can be switched off).

The release workflow builds the `.deb`; the image build consumes that `.deb`
(copied into `stage-pharos/00-pharos/files/pharos.deb`). Image builds run on
CI/build infrastructure with pi-gen's dependencies; see pi-gen's own docs.
