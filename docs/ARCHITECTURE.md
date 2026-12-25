# Architecture

Pharos is one Python process: it talks to a USB radio stick, keeps the plant in
a data directory and serves a web interface and an HTTP API. It needs Python
3.11+ and `pyserial`.

```
 browser ── HTTP ──┐
                   │
              app/api.py ── app/service.py ──┬── plant/   inventory, live values, history, weak modules, files
                                             │
                                             └── app/radio.py ── air/driver.py ── USB ── radio stick ))) modules
                                                                 air/coordinator.py
                                                                 wire/   frame and packet formats
```

| Package | Content |
|---------|---------|
| `pharos.wire` | Formats only, no state: checks, AES-CCM, radio frames, tree addresses, packets, measurements |
| `pharos.air` | The network over time: slot clock, seats, outbox, coordinator, the thread that owns the serial port, stick detection and flashing, a stick on the network (`netstick`) |
| `pharos.wired` | A gateway on its serial line: reading identity and module list (`reader`), running a plant through it (`session`) |
| `pharos.plant` | Inventory, serial numbers and sticker codes, data files, live values, history database |
| `pharos.system` | Network, Wi-Fi and time of the computer; self-update |
| `pharos.app` | The service, its HTTP API, settings, import from Pharos 1.x, program entry |
| `webui` | The web interface (plain HTML, CSS and JavaScript, no build step) |
| `firmware` | Firmware of the radio sticks; `pharos-link-esp32` is the network side of the Sonoff Dongle Max |

[PROTOCOL.md](PROTOCOL.md) describes the wireless and serial interfaces.
`pharos.wire`, `pharos.air` and `pharos.wired` implement them.

## Origin

This Pharos builds on Pharos 1.x, its predecessor by the same authors. Both were
developed for interoperability with existing photovoltaic equipment through its
wireless and serial communication interfaces.

For this version the radio communication (`pharos.wire`, the coordinator in
`pharos.air`), the gateway communication (`pharos.wired`) and the application
around them were reimplemented by developers familiar with 1.x.

Existing Pharos components were retained with at most small changes: the
firmware of both radio sticks, stick detection and flashing (`air/stick.py`,
`air/tibsl.py`), the Wi-Fi check (`air/interference.py`), `pharos.system`, the
history database (`plant/history.py`), most of the web interface, the scripts
for the Raspberry Pi image (`image/`), the self-update unit and the udev rules.

The repository contains no files of the original system. The project does not
claim a formal clean-room development process.

### Licensing

The terms are in [LICENSE](../LICENSE) and
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md). Pharos 1.x is under
GPL-3.0; its copyright holder has licensed the parts retained in 2.0, the
firmware of the CC2652P stick included, under the licence of this repository.
The firmware for the EFR32MG24 is derived from it and under the same licence.
The firmware of the Makerdiary stick stays under GPL-3.0. Third-party components
remain under their own licences.

## Threads

- one thread reads the serial port and feeds the coordinator (`air/driver.py`);
- one thread ticks the service once a second (ageing, history, version questions);
- the HTTP server uses a thread per request.

The coordinator itself never blocks and is always used under one lock
(`Radio.hold()`).

A plant that stays on its gateway has `app/gateway.py` in place of
`app/radio.py`: one thread asks the gateway several times a second what it
collected (`wired/session.py`). The service sees the same seat either way:
modules, identity, `set_power`, `ask`.

## Data directory

`/var/lib/pharos` by default (`[data] dir` in `/etc/pharos/pharos.toml`, or
`--data`).

| File | Content |
|------|---------|
| `plant.json` | name, inverter inputs, strings, modules with label and serial number |
| `network.json` | network identity, short ids, state of the coordinator, and whether the plant runs on the stick or on its gateway. Contains the network key; mode 0600 |
| `settings.json` | settings changed in the web interface |
| `signal_loss.json` | what every module reported to do when the network disappears |
| `versions.json` | version text of every module, so that current and power are right immediately after a restart |
| `energy.json` | energy counters |
| `history.sqlite` | minute values per module |
| `update/` | settings and state of the self-update |

## Safety rules in the code

- `Coordinator.switch()` refuses to send without permission (`[radio] sending`),
  without confirmation, without a complete identity, and while another
  coordinator is heard.
- Every API call that switches, changes the network or deletes something
  answers `409` with `needs_confirm` unless the request carries
  `"confirm": true` (`app/service.py`, `need_confirm`).
- What the modules do without a network (rapid shutdown on AC loss) is only read
  until the user chooses it. Then it is written to modules of the inventory that
  are awake and differ, at most four times in a row (`plant/loss.py`). A module
  that has the setting already is not written, even if it reports it as not saved.
- The stick firmware sends nothing that the host has not scheduled, and nothing
  at all until the host enables sending after each start.
