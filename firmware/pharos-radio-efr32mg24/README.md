# Pharos-Funkstick für Silicon Labs EFR32MG24 (SONOFF Dongle Max / Dongle-M)

**Stand 0.5.1: am Tisch erprobt, noch nicht an einer Anlage.** Gleiches Host-Protokoll wie
[`firmware/pharos-radio`](../pharos-radio/PROTOCOL.md) (Version 2), über UART mit 115200 Baud. Pharos erkennt den
Stick (`BOARDS["sonoff_dongle_m"]` in `pharos/air/stick.py`) und spielt die Firmware aus der Weboberfläche auf
(`pharos/air/gecko.py`), auch über die Zigbee- oder Thread-Firmware des Herstellers, ohne Knopf.

## Lizenz und Herkunft

Der eigene Quelltext steht unter der [Lizenz von Pharos](../../LICENSE). Der Build bindet aus dem Simplicity SDK
2024.12.2 von Silicon Labs die Funkbibliothek RAIL, deren Funk- und Leistungseinstellungen und emlib ein (Zlib-Lizenz),
dazu den Startcode von Arm (Apache-2.0). Dateien unter der „Master Software License Agreement“ werden nicht verwendet;
die Kennung für den Bootloader (`src/app_properties.c`) ist deshalb selbst geschrieben.
[Drittanbieterhinweise](../../THIRD_PARTY_NOTICES.md).

## Aufbau des Sticks

Aus dem [Schaltplan des Herstellers](https://github.com/SONOFF-Technologies/sonoff-dongle-series-open-source-firmware)
(Dongle-M V1.1):

- USB → CP2102N → ESP32 → EFR32MG24 (`A420F1536IM48`), UART an PC1 (TX) und PC2 (RX). Der ESP32 reicht die Bytes durch,
  auch 0x11/0x13 (geprüft mit dem Befehl `E`: alle 256 Werte).
- Quarz 38,4 MHz, Trimmung 100 wie in der Hersteller-Firmware. Die Funkeinstellungen in der Bibliothek gelten für
  39 MHz; ohne `rail_util_built_in_phys` bricht RAIL beim Einrichten ab (Fehler 66).
- Antenne direkt am Chip, kein externer Verstärker, kein Schalter. Begrenzt auf +17 dBm (EU: 20 dBm EIRP mit etwa
  3 dBi Antenne).
- **DTR/RTS** hängen an der Neustart-Schaltung des ESP32. Geht DTR vor RTS aus, startet er neu und ist etwa 7 s nicht da.
  Beide eingeschaltet lassen (`open_lines`).

Der Stick muss in seiner eigenen Weboberfläche auf USB-Betrieb mit 115200 Baud stehen. Der Netzwerkbetrieb (TCP) wird
nicht unterstützt.

## Erprobt am echten Stick (23.12.2026)

- Aufspielen aus der Thread-Firmware, aus der Zigbee-Firmware und aus der eigenen; zurück auf die Hersteller-Firmware.
- Empfang fremder Rahmen auf Kanal 25, dieselben Geräte wie mit der Hersteller-Firmware.
- Senden auf Kanal 26 mit 0 dBm: 10-mal drei Rahmen (91 Byte) in direkt aufeinanderfolgenden Slots, 30 Slots in Folge mit
  125 Byte, 30 Rahmen mit CCA, alle gesendet. Ende des SFD 180 µs nach der Slotgrenze (179 bis 185; Angabe von RAIL über
  den eigenen Sender, nicht mit einem zweiten Empfänger gemessen).
- Sperren: gesperrtes Senden, gefährliche Beacons, zu spät, Warteschlange voll, Zurückrufen.

## Offen

- Betrieb an einer Anlage: Empfang der Module, Übernahme des Netzes, Beitritt.
- Zeitpunkt und Leistung mit einem zweiten Stick nachmessen; Frequenzabweichung gegen das Gateway.

## Sicherheit und Rückweg

- Senden ist nach jedem Start gesperrt, nur Eingeplantes geht in die Luft, offene Beacons mit Sonderkommando, Reset oder
  PV aus werden verworfen. Ohne Byte vom Host 30 s lang wird das Senden gesperrt.
- Der Gecko-Bootloader (v2.04.02) bleibt unberührt; `gecko.check_image` lehnt Dateien ab, die außerhalb der Anwendung
  schreiben. Der Befehl `B` startet ihn.
- Nach drei Abstürzen in Folge meldet die Firmware die Fundstelle (`ERR Absturz …`) und geht selbst in den Bootloader.
- Die [Firmware des Herstellers](https://github.com/SONOFF-Technologies/sonoff-dongle-series-open-source-firmware) lässt
  sich jederzeit wieder aufspielen, zum Beispiel mit `universal-silabs-flasher` aus dem Bootloader.

## Bauen

`./build.sh` (Debian ab 13: `gcc-arm-none-eabi libnewlib-arm-none-eabi git git-lfs python3`). Ergebnis:
`pharos_radio_efr32mg24.gbl` und `manifest.json`.
