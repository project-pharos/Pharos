# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/); this project uses semantic
versioning.

## [Unreleased]
### Added
- Finding weak modules: every module is compared with the median of its roof section,
  minute by minute and only while it reported, over the last four weeks. A module that
  delivered at most 90 % for at least four days with enough light in a row is shown on
  the modules page, with how much less, since when, and whether all day or in some hours
  only. The day view has a new tab *Weeks* with the share of every module day by day.
- Sonoff Dongle Max (Dongle-M, EFR32MG24) as a radio stick, connected by USB. The
  assistant writes the firmware over the Zigbee or Thread firmware the stick comes
  with, without a button. Tried on the bench, not yet on a plant.
- The Sonoff Dongle Max can hang on the network (Ethernet, PoE or Wi-Fi) with a firmware
  of our own for its ESP32: setup page, access code, and updates that come with Pharos.
  Tried over Ethernet: access, updates of both chips, the way back after a faulty
  version, and a new module on a bench supply: search, values, switching off and on,
  the return after an outage. Not yet tried: Wi-Fi, PoE and a plant.
- Description of the move from the previous controller over an RS485 network adapter.
- The assistant can move a plant to the stick without reading its gateway (experimental):
  modules without a network report to Pharos and are admitted after a look at the
  sticker. There is no easy way back to the gateway. Tried with one module on a bench
  supply.
- Rapid shutdown on AC loss can be chosen under *Settings → Modules*: determined
  by the system, enabled or disabled. A table shows what every module reports.
  Without a choice Pharos only reads the setting and changes nothing.
  With one it writes only to modules whose setting differs.
### Changed
- Silencing the old gateway is stored in the gateway: it stays silent after a power cut
  instead of running the network again and keeping the stick from sending.
### Fixed
- The firmware of the radio stick was shown with the note "(Senden gesperrt bis Freigabe)",
  also while the stick was sending. The note only says how the firmware starts; whether
  the stick sends is shown in the line *Sending*.
- A module from another network keeps its old short id until it gets a new one. Its place
  and its values could go to the module that has this number in the plant.
- The channel scan did not list other networks once Pharos had a key of its own.
- A stick that is plugged in but not passed to the container was reported as one with
  foreign firmware.
- A network created while the channels were still being scanned ended up on the channel
  the stick had before. Sending can now only be switched on after the scan.
- After letting a gateway run its network again, the assistant says to disconnect it from
  power for a moment. An older gateway (G8.59) sent empty beacons until then.
- A gateway behind an RS485 network adapter was sometimes not found, because the
  adapter lost the first question after connecting.
- The beacons of an older gateway (G8.59) are recognised. Before, the stick could have
  started to send while such a gateway was still running the network.
- After the radio stick was unplugged and plugged in again, Pharos could take a
  gateway that had been switched off meanwhile for a running one and never start
  to send. It now listens anew for ten seconds and then decides.

## [0.0.1-beta.1]
First official release. The numbering starts anew here; the entries below with
2.0.0 are the development versions that led to it.
### Changed
- The Debian package installs over every earlier one, although its number is lower.

## [2.0.0-beta.3]
### Changed
- One file for each way to install, under a name that stays the same:
  `pharos_latest_all.deb` and `pharos_latest_rpi-arm64.img.xz`. The readme has
  the commands to paste.
- Betas are offered as updates in the web interface. So far only final releases
  were, so an installed beta never found a newer one.
- The Debian package shows the address to open in the browser after installing.
- The transmit power stays at 8 dBm by default, now tried on a plant with 22
  modules.
### Fixed
- Removing the Debian package left files behind in `/opt/pharos`.

## [2.0.0-beta.2]
### Licence
- Our own sources of the Makerdiary stick firmware are GPL-3.0 again. Its USB ID is
  to be registered at pid.codes, which takes open-source projects only.
### Added
- The container image is also built from every state of `master`, as `:edge`.
  `PHAROS_VERSION` in `.env` chooses the version for `compose.yaml`.
### Changed
- Tried in daylight on a plant with 22 modules: measurements over the gateway and
  over the stick, handing the network from one to the other with the modules
  awake, switching the module outputs off and on both ways, and the return of all
  modules to the stick after seven minutes without any network. The table in the
  readme is updated.
- Plant on its gateway: 16 entries are fetched at once instead of 4, which
  catches up faster and leaves room for larger plants.
- A module that did not answer the question for its version is asked again after
  10 seconds, then at growing intervals, instead of after two minutes. Until the
  version is known its power is missing, also in the total.
### Fixed
- Plant on its gateway: the web interface showed the module outputs as switched
  on after they had been switched off, and as switched off before the user had
  switched at all. It now shows what the gateway confirmed, or "unknown".
- The answer to a switching request said "confirmed" while the old state was still
  in force.

## [2.0.0-beta.1]
### Licence
- Pharos is under the PolyForm Noncommercial License 1.0.0 instead of MIT, with an
  additional permission to run one's own plant, paid feed-in included. Selling
  Pharos or offering it as a paid service needs the consent of the licensor. The
  same now holds for our own sources of the stick firmware, so far GPL-3.0.
### Added
- Container image and `packaging/docker/compose.yaml`: the radio stick is passed
  through as `/dev/pharos-radio`, the web interface is on port 8788. See
  `docs/DOCKER.md`.
### Changed
- The serial port of a stick is recognised by its device number, so it is also
  found when a container has it under another name than the host.
- The Raspberry Pi image is built from the tag of its release instead of the
  current `master`.
- In a container Pharos does not install updates itself but says how to fetch
  the new image, and it does not send a Makerdiary stick into its bootloader,
  whose drive only the host can see.
- `docs/ARCHITECTURE.md` describes the origin of Pharos, lists the image scripts
  among the parts retained from 1.x and notes the licence of those parts. The
  readme states the purpose of the project and its independence.
### Fixed
- Plant on its gateway, switched off: "off" was not told again at once after
  every restart of the gateway, as the notes of alpha.8 said. It is now
  repeated after a new connection, after an unanswered request and after any
  break in the numbering, not only when the numbering jumps backwards.
- The example of a sticker code in the setup assistant did not belong to the
  serial number shown next to it (`4-123K` is right). A test now checks such
  pairs wherever they appear.

## [2.0.0-alpha.8]
### Changed
- Plant on its gateway: an "off" is told again every five minutes and at once
  after a restart of the gateway (before: hourly). A break in the numbering of
  the collected entries is followed instead of starting over, and the first
  request no longer carries a special number.
- Module details in the web interface show what the program really knows:
  serial number, short ID, place in the radio network, firmware text.
- The value that reserves slots for the star way of running modules during a
  search is now called what it is (`star_blocks`, before `contention_groups`),
  and `docs/PROTOCOL.md` says what the frame sent there is and that Pharos
  only repeats it. Saved networks are read as before.
- `docs/PROTOCOL.md` describes the sticker codes; `docs/ARCHITECTURE.md` says
  which parts were taken over from Pharos 1.x; the readme lists what has been
  tried on a real plant.
### Fixed
- The notices for the third-party code inside the two ready-built stick
  firmware images were missing: `LICENSES/` is back, `THIRD_PARTY_NOTICES.md`
  says which text belongs to which image, and the Debian package installs
  them. A test checks every relative link in the documentation.
- `LICENSE` carries the complete MIT text again; the disclaimer had been cut
  short.

## [2.0.0-alpha.7]
### Changed
- The coordinator keeps its seats by simpler rules of its own
  (`air/roster.py`): a module is listed for two minutes after it was last
  heard, its seat stays reserved for another 90 seconds, and a module that is
  heard again in that time is listed again without having to join anew. With
  more than eight modules the beacons take turns without repeating one.
- Tag places of a beacon that are not needed now carry the coordinator's own
  tag instead of whatever an earlier beacon had there.
- The unused byte of a join reply is sent as 0.

## [2.0.0-alpha.6]
### Added
- A gateway can be told to stop sending, so that the stick takes a plant over
  without the gateway being unplugged (`/api/setup/gateway/passive`, button in
  the setup assistant).
### Changed
- A stick that is meant to send but finds another gateway running the network
  now waits and continues by itself once that gateway has fallen silent.

## [2.0.0-alpha.5]
### Added
- A plant can stay on its gateway: Pharos fetches the measurements over the
  RS485 line and switches through the gateway (`wired/session.py`,
  `app/gateway.py`, third way in the setup assistant,
  `/api/setup/gateway/use`).
- Animated icon (`assets/icon.gif`, drawn by `assets/animate_icon.py`).
### Changed
- Reading a gateway is much faster: the serial line returns as soon as an
  answer arrived, and silent addresses are given up after 0.4 s.

## [2.0.0-alpha.4]
### Changed
- The software was rebuilt around the radio stick. New packages `wire`, `air`,
  `wired`, `plant`, `system` and `app` replace `core` and `server`.
- A gateway is read once for network identity and module list; after that the
  stick runs the network. Running a plant through a gateway is gone.
- Data is kept in plain files under `/var/lib/pharos` (`plant.json`,
  `network.json`, `history.sqlite`, ...). Settings are in `/etc/pharos/pharos.toml`.
- The setup assistant follows the new flow: stick, identity or old gateway,
  modules, sending, search.
- Switching sending off and installing an update need a confirmation in the API.
### Added
- `pharos import-v1` carries plant, identity, short ids and history over from
  Pharos 1.x; the package does this on installation.
- `docs/API.md`; diagnosis table with short id, depth and signal per module.
### Removed
- Expert settings, module parameters, anti-theft settings, gateway tuner and
  the management of several gateways.
- The interactive API page.

## [2.0.0-alpha.3]
### Added
- Turnkey first start: inventory, network identity and connection are stored by
  the setup wizard; the radio stick takes over the stored identity. The module
  OUI is learned from the inventory (`PHAROS_OUI` still wins).
- Wizard button to start/stop transmitting, with confirmation.
- `pharos serve --real --host --port`.
- Release files with fixed names and `SHA256SUMS`; self-update runs in its own unit.
- Module prefix is also learned from the table of an existing gateway, and a key
  read from the old gateway reaches a stick that had only heard the network.
### Changed
- README and provenance statement rewritten.
### Removed
- Module and gateway firmware update (code, API, UI) and the vendor update check.
- Star mode (untested legacy radio mode) with its settings, views and actions.
### Fixed
- The web UI stopped initialising because of a missing script.
- Bundled radio stick firmware was not found, so flashing from the wizard failed.
- Server errors are reported as such instead of an empty success.

## [2.0.0-alpha.2]
### Added
- Protocol contract (`docs/PROTOCOL.md`).
- Test suite (`tests/`).
- Project scaffolding, brand asset, community health files.
- Implementation of the protocol core (`src/pharos/`): crc, framing,
  messages, report, stick transport, mesh coordinator with safe-state fallback.
- Package renamed to `pharos`; CI (pytest on 3.11–3.13).
