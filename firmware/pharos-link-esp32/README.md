# Netzwerk-Firmware für den SONOFF Dongle Max (ESP32 und ESP32-S3)

Bindet den Stick über **LAN (auch PoE) oder WLAN** an Pharos an. Der Funkchip im Stick behält seine eigene Firmware
([`pharos-radio-efr32mg24`](../pharos-radio-efr32mg24/README.md) oder
[`pharos-radio-cc2674p10`](../pharos-radio-cc2674p10/README.md)); der ESP32 reicht nur dessen Bytes weiter.

| Stick | Chips | Fertige Firmware |
|---|---|---|
| Dongle Max „Dongle-M“ | ESP32, EFR32MG24 | dieser Ordner, `pharos_link_esp32*.bin` |
| Dongle Max „Dongle-MP10“ | ESP32-S3, CC2674P10 | [`pharos-link-esp32s3`](../pharos-link-esp32s3), `pharos_link_esp32s3*.bin` |

Beide entstehen aus demselben Quelltext; was sie unterscheidet, steht in `main/board.h`. Den Dongle-MP10 braucht diese
Firmware auch für den Betrieb über USB: Dort ist der ESP32-S3 selbst der USB-Anschluss, und mit der Firmware des
Herstellers kommt Pharos nicht an den Bootloader des Funkchips.

**Dongle-MP10, Stand 0.3.0:** Am echten Stick erprobt: LAN, USB, Zugangscode, Updates beider Chips. **Noch nicht erprobt:**
WLAN, Einrichtungs-WLAN, PoE, Dauerbetrieb.

**Dongle-M, Stand 0.2.0:** Am echten Stick über LAN erprobt: Zugangscode, Updates beider Chips, Ablehnen falscher und beschädigter
Dateien, Rückkehr nach einer abstürzenden Version, Empfang und Senden (Antwortzeit im Mittel 8 ms), ein neues Modul am
Labornetzteil, eine Anlage mit neun Modulen über LAN (gut eine Stunde). **Noch nicht erprobt:**
WLAN, Einrichtungs-WLAN, PoE.

## Erste Installation (einmalig über USB)

### Dongle-M

Vorher die vorhandene Firmware sichern, sie lässt sich sonst nicht wiederherstellen:

```bash
pip install esptool
esptool --port /dev/ttyUSB0 --baud 460800 read-flash 0 0x1000000 dongle-max-original.bin
esptool --port /dev/ttyUSB0 --baud 460800 erase-region 0x9000 0x6000
esptool --port /dev/ttyUSB0 --baud 460800 write-flash 0 pharos_link_esp32_usb.bin
```

Zurück: `esptool --port /dev/ttyUSB0 --baud 460800 write-flash 0 dongle-max-original.bin`.

### Dongle-MP10

USB und LAN abziehen, die Taste gedrückt halten, USB einstecken, nach zwei Sekunden loslassen: Der ESP32-S3 wartet dann
in seinem Bootloader und erscheint meist als `/dev/ttyACM0`.

```bash
esptool --port /dev/ttyACM0 read-flash 0 0x1000000 dongle-mp10-original.bin
esptool --port /dev/ttyACM0 write-flash 0 ../pharos-link-esp32s3/pharos_link_esp32s3_usb.bin
```

Danach den Stick kurz abziehen. Mit dieser Firmware geht es später ohne Taste in den Bootloader: den Port mit 1200 Baud öffnen
und wieder schließen.

## Einrichten

1. Mit LAN-Kabel: die Adresse des Sticks aus dem Router nehmen und im Browser öffnen. Ohne: mit dem WLAN
   `pharos-stick-xxxx` verbinden, die Seite öffnet sich von selbst (sonst `http://192.168.4.1`).
2. **Zugangscode** festlegen (mindestens 8 Zeichen), bei Bedarf WLAN suchen und aus der Liste wählen. Bis dahin ist der Stick offen: Wer ihn
   zuerst erreicht, legt den Code fest.
3. In Pharos: Einrichtung, *Funkstick*, *Anschluss des Sticks*: Netzwerk, Adresse und Zugangscode.

| Licht | Bedeutung |
|---|---|
| orange blinkend | das Einrichtungs-WLAN ist offen |
| blau blinkend | kein Netz |
| blau | im Netz, Pharos ist nicht verbunden |
| grün | Pharos ist verbunden |

**Taste:** kurz drücken öffnet das Einrichtungs-WLAN für 10 Minuten (Passwort: der Zugangscode). 10 Sekunden halten
löscht alle Einstellungen.

LAN ist die bessere Wahl. Ein Modul schaltet seinen Ausgang nach rund 10 Sekunden ohne Funknetz selbst ab; fällt die
Verbindung zum Stick aus oder wird er aktualisiert, liefert die Anlage so lange nichts. WLAN teilt sich das Funkband mit den Modulen, darum schaltet der Stick es ab, solange er über
LAN verbunden ist.

## Updates

Pharos bringt zu jeder Version die passende Firmware für beide Chips mit. „Firmware neu aufspielen“ bringt den Stick auf
genau diesen Stand, auch zurück auf einen älteren. Der Stick lädt nie selbst etwas aus dem Internet.

Eine neue Version liegt zuerst neben der alten. Hat der Stick damit nicht innerhalb von 5 Minuten 20 Sekunden lang Netz,
startet er die alte wieder. Eine Anfrage mit richtigem Zugangscode bestätigt die neue Version sofort.

## Schnittstellen

**TCP 6638**, eine Verbindung zur Zeit, danach sind es die Bytes des Funkchips (115200 Baud):

```
Stick:   PHAROS-LINK 1 <Zufallszahl> <Version>       (oder SETUP: kein Zugangscode, BUSY: schon verbunden)
Pharos:  HMAC-SHA256(Zugangscode, Zufallszahl), hexadezimal
Stick:   OK                                          (oder NO)
```

Solange dort niemand verbunden ist, arbeitet der Stick wie bisher über USB.

**HTTP 80:** `GET /api/status`, `GET /api/nonce`, `GET /api/scan`, `GET /api/check` (stimmt der Zugangscode?), `POST /api/settings`, `/api/update`, `/api/restart`,
`/api/radio/restart`, `/api/radio/bootloader`. Alles, was etwas ändert, sowie `scan` und `check` tragen `X-Nonce`, `X-Digest` (SHA-256 des Inhalts)
und `X-Answer` = HMAC-SHA256(Zugangscode, Nonce ⏎ Pfad ⏎ Digest). Jede Nonce gilt einmal und 60 Sekunden lang.

**Sicherheit:** Der Zugangscode geht nur beim Festlegen unverschlüsselt über das Netz. Die Verbindung selbst ist nicht
verschlüsselt; die Rahmen für die Module sind es schon, und den Netzschlüssel der Anlage kennt der Stick nicht. Er gehört
ins Heimnetz, nicht ins Internet. Reißt die Verbindung ab, sperrt der Funkchip das Senden nach 30 Sekunden selbst.

## Bauen

`./build.sh esp32` oder `./build.sh esp32s3` (Docker und python3; ESP-IDF 5.5.1). Ergebnis: `pharos_link_<chip>.bin` für
Updates, `pharos_link_<chip>_usb.bin` für die erste Installation, `manifest.json`.

[Lizenz von Pharos](../../LICENSE), [Drittanbieterhinweise](../../THIRD_PARTY_NOTICES.md).
