# Docker

The container image contains the same program as the Debian package, for
`amd64` and `arm64`. It needs Docker on Linux; Docker Desktop on Windows and
macOS does not pass USB devices through.

## Start

1. Plug the stick in and look up its name. The names in this folder stay the
   same when other USB devices are added:

   ```bash
   ls -l /dev/serial/by-id/
   ```

2. Put [`compose.yaml`](../packaging/docker/compose.yaml) into a folder of its
   own and write the name into a file `.env` next to it:

   ```
   PHAROS_STICK=/dev/serial/by-id/usb-...
   ```

   Without this file `/dev/ttyUSB0` is used.

3. Start it and open `http://<address>:8788`. The setup assistant does the rest,
   see [FIRST-RUN.md](FIRST-RUN.md).

   ```bash
   docker compose up -d
   ```

Only one Pharos can use the stick: stop an installed package first
(`sudo systemctl disable --now pharos`).

The API has no login, so keep the port inside your home network. Ports opened
by Docker are usually reachable even if a firewall such as `ufw` blocks them.
For another port change the left number in `ports`.

## Sticks

| Stick | In the container |
|-------|------------------|
| Sonoff ZBDongle-P | everything, including writing the firmware |
| Sonoff Dongle Max (Dongle-M) | the same; or on the network with the [Pharos link firmware](../firmware/pharos-link-esp32/README.md), then the container needs no device: remove the `devices` part of `compose.yaml` |
| Sonoff Dongle Max (Dongle-MP10) | the same, but the link firmware has to be on it in any case. By USB it is `/dev/ttyACM0`: change `PHAROS_STICK` |
| Makerdiary nRF52840 MDK | works once it runs the Pharos firmware; the firmware is written on the host |

To write the firmware of the Makerdiary stick, hold its button while plugging it
in. It appears as the drive `UF2BOOT`; copy
[`pharos_radio_mdk.uf2`](../firmware/pharos-radio/pharos_radio_mdk.uf2) onto it.

If the stick was unplugged and Pharos does not find it again, run
`docker compose restart`: Docker looks devices up only when a container starts.
For the same reason the container does not start while the stick is missing;
`PHAROS_STICK=/dev/null docker compose up -d` starts it without one.

## Plant on its gateway

For an RS485 adapter, remove the `#` from its line in `compose.yaml`, enter its
name on the left and use `/dev/ttyUSB1` in the setup assistant. A network adapter
needs no device. Without a stick, write `PHAROS_STICK=/dev/null` into `.env`.

## Update, data, settings

```bash
docker compose pull && docker compose up -d            # update
docker compose logs -f                                 # messages
docker compose cp pharos:/var/lib/pharos ./backup      # copy of the data, contains the network key
```

Without further settings this follows the releases. `PHAROS_VERSION` in `.env`
chooses something else: a fixed version such as `0.0.1-beta.1`, or `edge` for the
current state of `master`, which is meant for testing.

The data is in the volume `data` and survives updates. `docker compose down -v`
deletes it.

[`pharos.toml`](../packaging/deb/pharos.toml.default) is optional. To use one,
put it next to `compose.yaml` and add this line to `volumes`:

```yaml
      - ./pharos.toml:/etc/pharos/pharos.toml:ro
```

Network, Wi-Fi, clock and restart of the computer cannot be changed from the
container; the host does that.

## Build it yourself

```bash
docker build -f packaging/docker/Dockerfile -t ghcr.io/project-pharos/pharos .
docker run --rm -p 8788:8788 ghcr.io/project-pharos/pharos serve --demo
```
