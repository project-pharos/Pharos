# HTTP API

JSON over HTTP on port 8788. There is no login: keep the port inside your own
network.

- `GET` reads, `POST` changes; a `POST` body is a JSON object.
- Calls that switch something, change the network or delete data answer
  `409 {"ok": false, "needs_confirm": true, "error": "..."}` until the body
  carries `"confirm": true`.
- Other refusals are `409` with a short code in `error`, for example
  `not_sending`, `no_network`, `coordinator_present`, or `gateway_mode` for
  what only the stick can do while the plant runs on its gateway. `400` means the request
  itself is wrong, `404` that the path does not exist.

## For other programs

`GET /api/v1/plant` is the stable interface for home automation. Add
`?lang=en` for English texts.

```json
{
  "api_version": 1,
  "plant": {"power_w": 5167.2, "modules_total": 22, "modules_reporting": 22,
            "pv_on": true, "energy_today_wh": 610.3, "energy_total_wh": 610.3},
  "modules": [
    {"label": "A1", "id": "AABBCC4000000100", "mppt": 1, "string": 1, "position": 1,
     "state": "producing", "power_w": 231.3, "vin_v": 31.45, "iin_a": 7.356,
     "vout_v": 31.0, "temperature_c": 29.0, "age_s": 0, "energy_today_wh": 27.5}
  ]
}
```

## Reading

| Path | Content |
|------|---------|
| `/api/health` | `{"ok": true, "version": ...}` |
| `/api/state`, `/api/status` | plant summary and the latest values of every module, by label |
| `/api/modules` | only the modules of `/api/state` |
| `/api/inventory` | inverter inputs, strings and modules |
| `/api/history` | power of the plant over the last hours |
| `/api/modules/history?label=A1` | recent values of one module |
| `/api/day?date=YYYY-MM-DD&bin=300` | values of one day per module |
| `/api/day/dates` | days with data |
| `/api/day/sections` | roof sections per string, as set in the day view |
| `/api/compare` | every module against the median of its roof section over the last four weeks, day by day; `findings` lists those that delivered noticeably less for several days in a row |
| `/api/mesh/topology` | through which module each module reaches the stick |
| `/api/mesh/nodes` | short id, tree address, depth, signal and age per module |
| `/api/mesh/status` | whether the stick sends and whether the modules may produce |
| `/api/radio/stick` | stick, its firmware and the state of the coordinator |
| `/api/radio/wifi` | Wi-Fi networks that overlap the radio channel |
| `/api/setup` | where the installation stands |
| `/api/setup/identity` | channel and network id; never the key |
| `/api/setup/modules` | all modules known to the coordinator |
| `/api/setup/search` | state of a running module search |
| `/api/settings/registry`, `/api/settings/values` | settings: rapid shutdown of the modules, network, Wi-Fi, time |
| `/api/view/modules_signal_loss` | what every module does when the network disappears, as it reported last |
| `/api/system/network`, `/api/system/time` | network and clock |
| `/api/update` | installed version, update settings and state |

## Switching the plant

```bash
curl -X POST http://pharos.local:8788/api/action/pv \
     -H 'Content-Type: application/json' -d '{"on": false, "confirm": true}'
```

| Path | Body | Effect |
|------|------|--------|
| `/api/action/pv` | `on`, `confirm` | modules produce power (`true`) or switch their output off (`false`) |
| `/api/action/power.pv_on`, `/api/action/power.pv_off` | `confirm` | the same with fixed direction |

The stick has to be sending, or the gateway has to answer (`not_sending` otherwise).

Rapid shutdown on AC loss, that is, what the modules do when they hear no
network any more:

```bash
curl -X POST http://pharos.local:8788/api/settings -H 'Content-Type: application/json' \
     -d '{"values": {"modules.signal_loss": "off"}, "confirm": ["modules.signal_loss"]}'
```

`on`: they switch off. `off`: they stay on. `auto`: Pharos changes nothing. Each
module gets the setting when it is awake; the table at
`/api/view/modules_signal_loss` tells how far that is.

## Setting up

| Path | Body | Effect |
|------|------|--------|
| `/api/inventory` | `name`, `mppts` | store the inventory |
| `/api/inventory/check_id` | `value` | turn a serial number or sticker code into both |
| `/api/inventory/import` | `xml`, `apply` | read the plant file of a previous controller; stored only with `apply` |
| `/api/radio/flash` | `confirm` | write the bundled firmware to the stick |
| `/api/radio/connection` | `host`, `code` | use the stick at that address on the network; an empty `host` means USB |
| `/api/radio/scan` | | listen on every channel for networks |
| `/api/radio/tx` | `on`, `confirm`, `takeover` | switch sending; `takeover` waits for another gateway to fall silent |
| `/api/setup/identity/new` | `channel`, `confirm` | create a network identity |
| `/api/setup/identity/enter` | `channel`, `pan`, `key`, `confirm` | use a known identity |
| `/api/setup/identity/reveal` | `confirm` | show the network key |
| `/api/setup/gateway/read` | `device` or `host`, `port` | read identity and module list from a gateway |
| `/api/setup/gateway/adopt` | `address`, `confirm` | the stick shall continue the network read before |
| `/api/setup/gateway/use` | `address`, `confirm` | keep the plant on that gateway and work through it |
| `/api/setup/gateway/passive` | `passive`, `confirm` | tell that gateway to stop running its network (`true`) or to run it again (`false`), stored in the gateway (`kept` says whether it took that); afterwards disconnect the gateway from power for some seconds, older ones send empty beacons otherwise |
| `/api/setup/search/start` | `seconds`, `everything_in_range`, `confirm` | open the network for modules without one |
| `/api/setup/search/accept` | `serials`, `confirm` | admit modules that asked for a network; `asking` in `/api/setup/modules` lists them |
| `/api/setup/search/stop` | | close it again |
| `/api/setup/modules/forget` | `serial`, `confirm` | remove a module that has no label |

## The computer

Network, Wi-Fi, time and restart are reached through `/api/settings`
(`values`, `confirm`) and `/api/action/<name>`; the names are listed in
`/api/settings/registry`. `/api/settings/meta` is reserved and answers `{}`.

A change of the network connection has to be kept within a time limit,
otherwise Pharos puts the old connection back: `/api/system/network/pending`
shows the open change, `POST /api/system/network/keep` and `.../revert` (body
`token`) close it.

`POST /api/update/config` (`channel`, `auto`, `check_interval_h`) stores the
update settings; `/api/action/update_check` and `/api/action/update_apply`
look for and install a release (the latter with `confirm`). In a
container `update_apply` answers `container` and installs nothing.
