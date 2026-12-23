# Pharos-Funkstick für TI CC2652P (SONOFF ZBDongle-P)

## Lizenz und Herkunft

Der eigene Anwendungsquelltext steht unter der [Lizenz von Pharos](../../LICENSE). Der Build bindet RF-Treiber,
NoRTOS und DriverLib aus TI SimpleLink Low Power F2 SDK 8.33.00.16 ein (festgehaltene
Revision `3615ad5d3f4f271258d18a2f5ce1785064ff9a58`). Die verwendeten TI-Dateien
tragen BSD-3-Clause-Hinweise. Diese bleiben auch bei Weitergabe des fertigen
Abbilds maßgeblich; Pharos behauptet kein eigenes Copyright an TI-Komponenten.
Die [vollständigen Dateihinweise](../../LICENSES/TI-SimpleLink-BSD-notices.txt)
liegen im Repository und werden im Debian-Paket mitgeliefert (`/opt/pharos/LICENSES`). Weitere
Komponenten und Einschränkungen: [Drittanbieterhinweise](../../THIRD_PARTY_NOTICES.md).

**Stand 0.5.1 „Leuchtfeuer“: an der Anlage erprobt.** Pharos führt das Netz seit 09.12.2026 mit diesem Stick
(Übernahme vom alten Gateway, bis 21 von 22 Modulen bei Schnee und wenig Licht, Senden mit +17 dBm). 0.5.1 = 0.5 plus die
Prüfbefehle `Q0/Q1` (Rahmenausgabe an/aus) und `F±kHz` (Empfänger verstimmen), beide über die serielle Schnittstelle des Sticks.
Gleiches
Host-Protokoll wie `firmware/pharos-radio` (`PROTOCOL.md`, Version 2), aber über UART (CP2102N, 460800 Baud) statt
USB-CDC. Pharos erkennt den Stick (`pharos/air/stick.py`, `BOARDS["sonoff_zbdongle_p"]`) und spielt diese Firmware
aus der Weboberfläche auf, auch über die Firmware, mit der der Stick ausgeliefert wird, ohne Knopf (`pharos/air/tibsl.py`,
ROM-Bootloader über DTR/RTS, Folge wie `cc2538-bsl`).

Warum dieser Stick: Der CC2652P hat einen eingebauten Verstärker bis +20 dBm und eine externe Antenne, das alte Gateway sendet
mit einem Hochleistungsmodul (PA/LNA). Der nRF52840-Stick schafft +8 dBm –
zu wenig für Neubeitritte ohne vorherige Übernahme und um von jedem Platz alle Module zu hören.

## Empfang und WLAN (10.12.2026)

Viele CRC-Fehler (bis 70 % der Modulrahmen) lagen **nicht am Stick**, sondern am 2,4-GHz-WLAN: alle Funkstellen
im Haus standen auf WLAN-Kanal 11 (2462 MHz, belegt 2452–2472 MHz) und überdeckten Kanal 22 (2460 MHz), die
nächste mit −46 dBm am Stick. Erkennungszeichen: Rahmen mit starkem Pegel fast alle defekt, gleichmäßig über alle
Module, tagsüber viel, nachts kaum. WLAN auf Kanal 6 bzw. 1 gestellt: Fehler aller Modulrahmen 69 % → 14 %, der direkt
an das Gateway gerichteten 60 % → 5 %, bei −80 dBm 0 %. Pharos erkennt dieses Muster jetzt selbst
(`pharos/air/interference.py`, Hinweis in der Weboberfläche, `GET /api/radio/wifi`).

Ohne Wirkung blieben am Stick: Bias-Modus, Frontend-Modus 1/2 (schlechter), TXRX-Pin, 5 statt 17 dBm, Frequenzversatz
±100 kHz. Gewirkt hat (09.12.): die Hauptschleife liest den Funk-Timer (RAT) nicht mehr dauernd – jeder Zugriff geht
über den Bus des Funkkerns (−80 dBm: 38 → 21 % Fehler, damals noch mit WLAN auf Kanal 11).

## Erprobt am echten Stick (08.12.2026)

- Flashen aus Pharos (Bootloader-Folge, Schreiben, CRC, CCFG), Versionsabfrage nach dem Start (der Stick startet beim
  Öffnen des Ports neu; Pharos wartet `boot_after_open_s`).
- Empfang: Gateway-Beacons lückenlos (alle 4 s ein 85-Byte-Rahmen, dazu drei 91-Byte-Rahmen), −48…−50 dBm wie der
  nRF-Stick; schwache Rahmen bis etwa −100 dBm.
- Funk über den **TI-RF-Treiber** (`RFCC26X2_multiMode`, NoRTOS). Die
  Eigenansteuerung des Entwurfs (Doorbell direkt) lief nie stabil.
- Senden (Kanal 26, nRF-Stick als Messempfänger, Uhrbezug über die Gateway-Beacons auf Kanal 22): SFD 180,3–180,5 µs
  nach der Slotgrenze (Soll 180 wie altes Gateway/nRF), Streuung 0,3 µs; 0/5/14/17 dBm kommen mit −73/−65/−53/−52 dBm an;
  gesperrtes Senden (Ergebnis 5) und gefährliche Rahmen (Ergebnis 3) gehen nicht in die Luft.
- HF-Schalter: DIO29 schaltet die Antenne auf den 20-dBm-Pfad (high: Empfang −25 dB). Standard-PA: DIO29 low;
  20-dBm-PA: DIO29 folgt dem PA-Signal des Funkkerns (`RFC_GPO3`).
- CCFG (Konfigurationsbereich des Chips) wie im Auslieferungszustand des Sticks: Quarz-Kapazität −63 (ohne lief die Uhr −126 ppm gegen den nRF; jetzt
  −24 ppm gegen das alte Gateway, der nRF liegt bei −75 ppm), DC/DC aus, VDDR erzwungen hoch (`CCFG_FORCE_VDDR_HH`).
- Empfang gegen den nRF (3 min gleichzeitig): 167 von 168 Gateway-Rahmen.
- Funde: Empfangseinträge müssen auf 4 Byte ausgerichtet sein (145 Byte ließen den Funkkern nach dem ersten Rahmen
  verstummen); eigener Lesezeiger der Warteschlange (der Funkkern rückt `pCurrEntry` selbst weiter); Setup wie TI
  SysConfig „IEEE 802.15.4“ für CC2652P mit externem Bias (`biasMode 1`, so ist die Platine beschaltet).

## Sicherheit

- **ROM-Bootloader bleibt an** (`src/ccfg_pharos.c`: `BOOTLOADER_ENABLE`/`BL_ENABLE` 0xC5, Backdoor DIO15 aktiv low).
  Die SDK-Vorlage schaltet ihn ab; ein solches Abbild würde den Stick ohne Programmiergerät unerreichbar machen.
  `build.sh` bricht dann ab, Pharos (`tibsl.check_image`) lehnt es ab.
- **Schreibreihenfolge:** erst alles außer der letzten Seite, CRC prüfen, dann die CCFG-Seite. Bricht es vorher ab,
  ist das Abbild ungültig und der Chip startet wieder im Bootloader.
- Senden wie 0.4: nach jedem Start gesperrt, nur Eingeplantes, offene Beacons mit Sonderkommando / Reset / PV aus
  werden verworfen. Ohne Byte vom Host 30 s lang wird das Senden gesperrt (UART hat kein DTR).
- Sendeleistung begrenzt auf +17 dBm (EU: 20 dBm EIRP mit etwa 3 dBi Antenne).

## Abbildung nRF52840 → CC2652P

| nRF52840 | CC2652P |
|---|---|
| TIMER1/2: 5-ms-Slots | RAT (4 MHz): `hslot = (RAT − rat_base) / 20000` |
| RADIO-RX mit END-Interrupt | `CMD_IEEE_RX` im Hintergrund, Datenwarteschlange mit RSSI, CRC und Zeitstempel |
| PPI: TXEN an der Slotgrenze | `CMD_IEEE_TX`, Start `TRIG_ABSTIME` = Slotgrenze + `TX_LEAD` |
| CCA (ED −75 dBm) | `RF_getRssi` vor dem Einplanen |

## Offen

- **Übernahme** des Netzes im Tageslicht mit dem Rückweg wie beim nRF-Stick.
- LED-Pin.

## Bauen

`./build.sh` (Debian/Raspberry Pi OS: `gcc-arm-none-eabi libnewlib-arm-none-eabi git python3`). Holt aus dem TI
SimpleLink Low Power F2 SDK (GitHub, Tag `lpf2-8.33.00.16`) nur die nötigen Teile (`devices/cc13x2_cc26x2`,
`drivers/{rf,power,dpl,utils,temperature}`, `kernel/nortos`). Ergebnis: `pharos_radio_cc2652p.bin` (volles
Flash-Abbild 352 KiB) + `manifest.json`.
