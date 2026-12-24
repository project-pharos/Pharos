# Pharos-Funkstick für TI CC2674P10 (SONOFF Dongle Max „Dongle-MP10“)

Firmware des Funkchips. Der Quelltext ist der des
[ZBDongle-P](../pharos-radio-cc2652p/README.md) (`../pharos-radio-cc2652p/src/main.c`); hier liegt nur, was den Stick
unterscheidet: `src/board.h` (Pins, Funkeinstellungen, Leistungstabelle), `src/ccfg_pharos.c` (Chip-Konfiguration) und
`src/pharos_nortos.lds` (Speicheraufteilung). Host-Protokoll: [`PROTOCOL.md`](../pharos-radio/PROTOCOL.md), Version 2, über
UART mit 115200 Baud. Davor sitzt ein ESP32-S3 mit der [Netzwerk-Firmware](../pharos-link-esp32/README.md), der die Bytes
über USB oder Netzwerk weiterreicht.

## Erprobt am echten Stick (24.12.2026)

- Flashen aus Pharos ohne Taste, über USB und über LAN, je rund 6 Sekunden, mit Prüfsumme über Programm und Konfiguration.
- Empfang: 45 von 45 Beacons eines anderen Pharos-Sticks in 60 s bei rund -75 dBm. Uhr 2 ppm neben diesem Stick.
- Senden mit 17 dBm an einer Anlage mit neun Modulen: Der Stick übernahm das laufende Netz, einmal über USB (zweieinhalb Minuten),
  einmal über LAN (gut eine Minute). Alle neun meldeten Messwerte, nach 38 und 50 s, und folgten seinem Zeitraster. Er stand am
  Schreibtisch (-90 bis -105 dBm), einzelne Module waren dort zeitweise nicht zu hören.
- Sendezeitpunkt: SFD 177 bis 182 µs nach der Slotgrenze (Soll 180), bestimmt aus dem Zeitraster der Module.

**Noch nicht erprobt:** Anmeldung eines neuen Moduls, Aus- und Einschalten, Dauerbetrieb, Leistung mit einem Messempfänger.

## Unterschiede zum CC2652P

- 1 MB Flash in Seiten zu 2 KB. Die Chip-Konfiguration (CCFG) liegt in einer eigenen Seite bei `0x50000000`. Das Abbild enthält die
  benutzten Seiten des Programms und als letzte Seite die CCFG.
- CCFG wie in der Firmware des Herstellers (Quarz-Kapazität -43). Der ROM-Bootloader bleibt an (DIO15, low): Ein Abbild ohne ihn
  lehnt Pharos ab.
- Keine eigene LED am Funkchip.

## Zurück zur Firmware des Herstellers

Der Hersteller bietet die Firmware beider Chips zum Herunterladen an. Den ESP32-S3 stellt man mit dem eigenen Abzug wieder her
(siehe Netzwerk-Firmware), danach den Funkchip über die Weboberfläche des Herstellers.

## Bauen

`build.sh` neben dem TI SimpleLink Low Power F2 SDK 8.33.00.16 (Revision `3615ad5d3f4f271258d18a2f5ce1785064ff9a58`).

[Lizenz von Pharos](../../LICENSE), [Hinweise zu den TI-Dateien](../../LICENSES/TI-SimpleLink-BSD-notices.txt),
[Drittanbieterhinweise](../../THIRD_PARTY_NOTICES.md).
