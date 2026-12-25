<p align="center">
  <img src="assets/icon.gif" width="96" alt="Pharos logo">
</p>

<h1 align="center">Pharos</h1>

<p align="center">
  Read and control module-level PV optimizers on their 2.4 GHz radio network,
  locally, with a Raspberry Pi and a radio stick or the gateway you already have.
  No cloud, no separate controller.
</p>

<p align="center">
  <img alt="License: PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/License-PolyForm%20Noncommercial-F2A50C.svg">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-18223F.svg">
  <img alt="CI" src="https://github.com/project-pharos/Pharos/actions/workflows/ci.yml/badge.svg">
</p>

---

## What it does

- **Read**: power, voltages, current and temperature of every module, day
  curves, energy, a map of the radio network and diagnostics.
- **Find weak modules**: Pharos compares every module with the others of its
  roof section, day after day, and says when one has delivered noticeably less
  for several days, and whether all day long (dirt, snow, a defect) or in some
  hours only (shade).
- **Control**: switch the module outputs off and on, and choose whether the
  modules switch off by themselves on AC loss; always with confirmation.
- **Set up**: an assistant for new plants, for moving a plant from its gateway to
  the stick (with or without reading the gateway), and for plants that stay on their gateway.
- **Integrate**: a JSON API, for example for Home Assistant.

Pharos does not update the firmware of modules or gateways and changes no other
module parameters.

## What you need

- Raspberry Pi 3, 4, 5 or Zero 2 W (64 bit), or any Debian-based Linux with
  Python 3.11 or newer, or any Linux with Docker
- One of:
  - a radio stick. The assistant writes the bundled firmware:
    - Sonoff Zigbee 3.0 USB Dongle Plus (ZBDongle-P, CC2652P; not the "-E"
      variant), by USB
    - Makerdiary nRF52840 MDK USB Dongle, by USB
    - Sonoff Dongle Max (Dongle-M, EFR32MG24; new), by USB or over the network:
      Ethernet, also with PoE, or Wi-Fi. For the network the stick needs the
      [Pharos link firmware](firmware/pharos-link-esp32/README.md), installed once
      by USB with `esptool`. Prefer Ethernet: the modules switch off by themselves
      when the radio network is gone for about ten seconds.
  - the gateway the plant already has, connected by RS485 (USB adapter, built-in
    port or a network adapter for that line).
- To move a plant from its gateway to the stick you need both once.

## Install

Three ways to the same program:

| | Good for |
|---|---|
| [Debian package](#debian-package) | a Raspberry Pi or computer that is already running: Raspberry Pi OS, Debian or Ubuntu |
| [Raspberry Pi image](#raspberry-pi-image) | a Raspberry Pi that only runs Pharos, nothing installed yet |
| [Docker](#docker) | a Linux computer that already runs other containers |

Afterwards open `http://<address>:8788`. The API has no login, so keep it on your
home network. Image and package are on the
[releases page](https://github.com/project-pharos/Pharos/releases).

### Debian package

For Raspberry Pi OS and Debian from version 12, Ubuntu from 24.04. Open a terminal
and paste these two lines:

```bash
wget -O /tmp/pharos.deb https://github.com/project-pharos/Pharos/releases/latest/download/pharos_latest_all.deb
sudo apt install -y /tmp/pharos.deb
```

At the end it shows the address to open in the browser. Pharos starts by itself
from now on, also after a restart of the computer.

To update, use *Settings* in the web interface or paste the two lines again. To
remove it: `sudo apt remove pharos`. Your plant and its history stay in
`/var/lib/pharos` in both cases.

### Raspberry Pi image

1. Download
   [`pharos_latest_rpi-arm64.img.xz`](https://github.com/project-pharos/Pharos/releases/latest/download/pharos_latest_rpi-arm64.img.xz).
2. Open Raspberry Pi Imager, choose your Pi, then *Use custom* and the downloaded
   file, and write it to an SD card.
3. Put the card into the Pi, connect a network cable and the radio stick, and
   switch it on.
4. After a few minutes open `http://pharos.local:8788`.

SSH login is `root` / `pharos`; change it with `passwd`.

### Docker

**1. Get the files**

```bash
git clone https://github.com/project-pharos/Pharos.git
cd Pharos/packaging/docker
```

**2. Enter the stick.** Plug it in, look up its name and put it in place of `NAME`:

```bash
ls /dev/serial/by-id/
echo "PHAROS_STICK=/dev/serial/by-id/NAME" > .env
```

No stick at hand? `PHAROS_STICK=/dev/null` starts Pharos without one.

**3. Start**

```bash
docker compose up -d
```

**Everyday commands**, in the same folder:

| | |
|---|---|
| Update | `docker compose pull && docker compose up -d` |
| Show messages | `docker compose logs -f` |
| Stop, keeping the data | `docker compose down` |

Sticks, gateway by RS485, backup and settings: [`docs/DOCKER.md`](docs/DOCKER.md).

## Set up

Without a stored plant Pharos opens the setup assistant.
Details: [`docs/FIRST-RUN.md`](docs/FIRST-RUN.md).

### New plant

Enter the modules by serial number or sticker code. Pharos creates channel,
network id and key, and the module search brings the modules into the network
of the stick.

### Moving a plant from its gateway to the stick

The network key is stored in the gateway and cannot be picked up over the air.
Connect the gateway by RS485 once. Pharos reads channel, network id, key and
module list without changing anything on it. Then power the gateway off, or
let Pharos tell it to stop sending; the stick continues the same network and
the modules do not have to search.

The gateway still knows the modules and can take over again later.

### Moving without reading the gateway (experimental)

Without an RS485 adapter the modules can get a new network over the air: they
report to Pharos and you admit them. There is no easy way back; for the old
gateway the plant has to be set up anew with the app of its maker. So far tried
with a single module on the bench only.

### Keeping the gateway

Leave the gateway in place and connect its RS485 line to the computer for good.
The gateway keeps running the radio network; Pharos fetches the measurements
from it and switches the plant through it. No stick is needed. New modules
cannot be added this way: that needs the stick.

## Safety

Pharos switches power electronics.

- Everything that switches, changes the network or deletes data needs a
  confirmation, in the interface and in the API.
- The stick sends only after you switched sending on, and never while another
  gateway is heard in the same network.
- Through a gateway Pharos only fetches values; it tells the gateway to switch
  only when you ask for it. An "off" given through Pharos is repeated every
  five minutes so that it survives a restart of the gateway.
- Rapid shutdown on AC loss is a setting inside the modules. Pharos leaves it as
  it is until you choose otherwise. When it is disabled, the lines from the roof
  carry high DC voltage even during a power failure, and unplugging the stick or
  the gateway switches nothing off. Nor can Pharos switch off modules it does not
  reach. Whether that is allowed depends on where you live and on your
  installation.
- Pharos is not a certified rapid-shutdown device and does not replace one.

## Development

```bash
python3 -m pytest -q
cd src && python3 -m pharos serve --demo --data /tmp/pharos-demo --host 127.0.0.1
```

| Path | Content |
|------|---------|
| `src/pharos/wire` | frame and packet formats |
| `src/pharos/air` | the radio network over time, radio stick |
| `src/pharos/wired` | a gateway on its serial line: reading it, running a plant through it |
| `src/pharos/plant` | inventory, values, history |
| `src/pharos/app` | service, HTTP API, program entry |
| `webui` | web interface |
| `firmware` | firmware of the radio sticks |
| `packaging`, `image` | Debian package, container image and Raspberry Pi image |
| `docs` | [architecture](docs/ARCHITECTURE.md), [protocol](docs/PROTOCOL.md), [API](docs/API.md), [first run](docs/FIRST-RUN.md), [Docker](docs/DOCKER.md), [releasing](docs/RELEASING.md) |

## Status

Version 2.0 is a beta. See the [changelog](CHANGELOG.md). What has been
tried on a real plant with this version, and what only in tests:

| | Real plant |
|---|---|
| Reading a gateway over RS485: identity and module list | yes |
| Handing a network from its gateway to the stick, also by silencing the gateway | yes, at night and in daylight |
| A silenced gateway staying silent after a restart | yes, on a gateway with G8.65, restarted over RS485 |
| Measurements over the stick and over the gateway | yes, 22 modules; the power values are not checked against an independent meter |
| Switching the module outputs off and on, over the stick and through the gateway | yes |
| Rapid shutdown on AC loss | read over the stick: 20 of 22 modules answered within seven minutes. Changing it: not yet on a plant; on the bench one module took both settings and behaved accordingly |
| Modules returning to the stick by themselves after seven minutes without any network | yes, all 22 within two minutes and without a search |
| Modules returning to a gateway that had been silent | not always all: one to three of 22 found no seat; the stick took them in |
| Module search of a new plant | not yet |
| Finding weak modules | run on the recorded history of a plant with 22 modules: two modules of one string delivered about half of what their neighbours did, all day, for as long as the records went back; the cause is not yet checked on the roof |
| Sonoff Dongle Max as the radio stick | only for five minutes by USB, from a desk: six of nine modules reported. On the bench over Ethernet with one new module: search, values, switching off and on. Wi-Fi and PoE not tried |
| Docker container | stick and gateway are found and read; sending and switching not yet |
| Raspberry Pi image | not yet, only started in an emulation |

## Independence and interoperability

Pharos is an independent project with public source code for the local
monitoring and control of compatible photovoltaic equipment. Its purpose is interoperability
with existing hardware, so that users can operate their own equipment locally.

The project is not affiliated with, sponsored by or endorsed by any equipment
manufacturer. All trademarks and product names remain the property of their
respective owners.

How the project was developed and where its technical knowledge comes from is
described under [Origin](docs/ARCHITECTURE.md#origin).

## License

[PolyForm Noncommercial 1.0.0](LICENSE) © The contributors, with an additional
permission for your own plant:

- **Allowed:** using, changing and passing on Pharos for noncommercial purposes,
  and running your own plant with it, also when you are paid for feeding in.
- **Not allowed without our consent:** selling Pharos or devices that contain it,
  and installing or operating it for others in return for payment.

The text in [LICENSE](LICENSE) is what counts. It also covers the firmware of the
Sonoff sticks; the firmware of the Makerdiary stick is
[GPL-3.0](firmware/pharos-radio/LICENSE). Parts of others in them are listed in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
