# Pharos-Funkstick (nRF52840)

Der eigene Quelltext steht unter der [Lizenz von Pharos](../../LICENSE); eingebundene TinyUSB-, Nordic-nrfx- und
Arm-CMSIS-Komponenten behalten MIT, BSD-3-Clause bzw. Apache-2.0. Versionen,
Revisionen und vollständige Hinweise: [Drittanbieter](../../THIRD_PARTY_NOTICES.md).

Eigene Firmware für einen nRF52840-USB-Stick, mit dem Pharos den Mesh-Funk (IEEE 802.15.4, Kanal 22) direkt
empfängt. Ziel ist der Ersatz des Gateways.

**Stand 0.4 „Leuchtfeuer“: Empfang, Zeitschlitz-Zähler und geplantes Senden, mit RX-Wächter** (Protokoll Version 2, `PROTOCOL.md`). Senden ist nach
jedem Start und nach jedem USB-Trennen **gesperrt**. Freigeben kann es nur der Host mit `0x60 "PHTX" 1`. Gesendet wird
nur, was der Host mit `0x61` für einen bestimmten Slot eingeplant hat. Nach dem Start liefert die Firmware wie 0.1 die
Datensätze `0x5A`/`0x5C`, ein Host der Version 1 hört also unverändert mit.

Stand 0.1: nur Empfang, ohne Sendepfad.

## Unterstützter Stick

Makerdiary **nRF52840 MDK USB Dongle** mit UF2-Bootloader (Adafruit 0.7.x): UF2-Familie `0x2886F00F`; die Anwendung
liegt ab `0x23000`, hinter MBR und SoftDevice S132 5.1.0, die unberührt bleiben.

## Aufspielen

In der Web-UI unter **Einrichtung → Verbindung → Funkstick**: Pharos erkennt den Stick und spielt die mitgelieferte
`pharos_radio_mdk.uf2` selbst auf.
- **Erstes Mal** (Werksfirmware): Den Knopf am Stick gedrückt halten, den Stick dabei einstecken und nach 2 s
  loslassen. Danach meldet er sich als Laufwerk `UF2BOOT`.
- **Später** schaltet Pharos die laufende Firmware per Befehl in den Bootloader, der Knopf ist dann nicht mehr nötig.

Geschrieben wird direkt aufs Blockgerät, ohne Einhängen. Der Bootloader erkennt UF2-Sektoren an jeder Stelle. Die
Rechte dafür gibt `packaging/udev/99-pharos-radio.rules`, und zwar nur für dieses eine Laufwerk.

Von Hand geht es auch: Laufwerk `UF2BOOT` einhängen und `pharos_radio_mdk.uf2` darauf kopieren.

Zurück zur Werksfirmware: In den Bootloader wechseln (Knopf oder Befehl `B`) und die vorher gesicherte `CURRENT.UF2`
aufs Laufwerk kopieren.

## Datenstrom (USB-CDC, `/dev/pharos-radio` bzw. `/dev/ttyACM*`)

- **Host → Stick**, ASCII-Zeilen:
  - `C<11..26>`: Kanal
  - `V`: Version
  - `B`: Bootloader; das Setzen von 1200 Baud wirkt genauso
- **Stick → Host**, Datensätze `A5 <typ> <len> <daten>`:
  - `5A` Rahmen: `u32 t_us` (SFD, LE) | `i8 RSSI` | `u8 crc_ok` | `u8 Kanal` | PSDU inkl. FCS
  - `5B` Text
  - `5C` Status je Sekunde: `u32 t_us` | `u32 ok` | `u32 crc_fehler` | `u32 ueberlauf` | `u8 Kanal`

Ab 0.2 außerdem `L1`/`L2` (Datensatz-Version), `S` (Status), `D` (Diagnose als Text) und die binären Befehle
`0x60`–`0x65`; Stick → Host zusätzlich `0x5D`/`0x5E`/`0x5F`. Alles Weitere steht in `PROTOCOL.md`.

## Version 2 (Firmware 0.2): Zeitschlitze und Senden

### Zeitbasis

Alle Zeitgeber laufen mit 1 MHz aus dem HFXO-Quarz.

| Zeitgeber | Aufgabe |
|---|---|
| TIMER0 | freilaufend; `t_us` der V1-Datensätze; nimmt zusätzlich jede Slotgrenze auf (Messung, Diagnose) |
| TIMER1 | Slot-Takt: Vergleich bei 5000 µs, setzt sich dort selbst zurück. Der Zählerstand ist also „µs seit der Slotgrenze“ |
| TIMER2 | zählt die Slotgrenzen per PPI; `hslot` = Basis + Zählerstand (`0x62` setzt nur die Basis) |

PPI-Kanäle:
- Kanal 26 (fest verdrahtet: RADIO ADDRESS → TIMER0) nimmt über eine Gabel auch TIMER1 auf.
- Kanal 0 nimmt TIMER2 auf. Damit stammen `hslot` und `slot_us` eines Rahmens in `0x5D` aus derselben Hardware-Aufnahme
  beim SFD.
- `0x65` verlängert bzw. verkürzt genau eine Slotperiode um höchstens ±2500 µs. Positiv heißt: Die nächste Slotgrenze
  kommt später, die `slot_us` aller folgenden Rahmen werden also kleiner.

### Senden

- **Vorbereitung:** 400 µs vor einer Slotgrenze sucht die Firmware den ältesten für den nächsten Slot eingeplanten Rahmen
  heraus. Dann beendet sie den Empfang (ein bereits fertig empfangener Rahmen wird noch gesichert), lädt den Rahmen und
  schaltet einen PPI-Kanal scharf.
- **Auslösung:** Der Kanal schaltet sich nach dem Auslösen über eine PPI-Kanalgruppe selbst wieder ab.
  - Ohne CCA: TIMER1-Vergleich an der Slotgrenze → `RADIO TXEN`, schneller Hochlauf, `TXREADY→START`,
    `PHYEND→DISABLE`.
  - Mit CCA (`flags` Bit 0): 149 µs vor der Grenze `RXEN`, `RXREADY→CCASTART`, `CCAIDLE→TXEN`, `CCABUSY→DISABLE`
    (Ergebnis 2).
- **CCA:** Modus Energieerkennung, Schwelle −75 dBm. Das Register CCAEDTHRES = 17 ergibt sich aus
  P = −92 dBm + Hardwarewert.
- **FCS:** Die FCS erzeugt die Hardware.
- **Danach:** Nach dem Rahmen kehrt der Funk ins Dauerempfangen zurück.
- **Abstand Slotgrenze → SFD** (gemessen mit TIMER1 beim RADIO-ADDRESS-Ereignis des eigenen Rahmens):
  - **180 µs** ohne CCA und, nach Abgleich des CCA-Vorlaufs, ebenso 180 µs mit CCA.
  - Über alle Testsendungen ohne Streuung (Auflösung 1 µs).
  - `0x5F` meldet den zuletzt gemessenen Wert (vor dem ersten Senden 180).
- **Mehrere Rahmen:**
  - Rahmen für aufeinanderfolgende Slots gehen jeweils an ihrer Slotgrenze raus, z. B. die 3 Beacons eines Blocks.
  - Mehrere Rahmen für **denselben** Slot gehen in Einplanungsreihenfolge direkt nacheinander raus. Nur der erste liegt
    an der Slotgrenze. Passt ein weiterer nicht mehr vor die nächste Vorbereitung, ist das Ergebnis 1.
- **Empfangspause:** Während ein Rahmen eingeplant ist, fehlt der Empfang von 400 µs vor der Slotgrenze bis zum
  Sendeende.

### Sicherheit und Ergänzungen zu `PROTOCOL.md`

- **Sperre:**
  - Senden ist nach dem Start gesperrt.
  - Fällt DTR weg, wird der Stick abgemeldet oder geht USB in den Ruhezustand, dann sperrt die Firmware das Senden,
    leert die Warteschlange und schaltet auf V1-Datensätze zurück.
  - `0x60` mit falscher Kennung bewirkt nichts (Antwort `ERR`). Sperren (`0x60` … `0`) bricht auch einen gerade
    laufenden Rahmen ab.
- **Beacon-Prüfung** vor dem Einplanen, für alle Rahmentypen. Verworfen (Ergebnis 3) werden unverschlüsselte Fremd-Beacons
  mit:
  - Sonderkommando ≠ 0
  - Flags D Bit 5
  - Flags A Bit 4 = 0
  - weniger als 0x21 Byte Nutzlast

  Ebenso verworfen werden Rahmen mit reserviertem Adressmodus oder abgeschnittenem MAC-Kopf.
- **Antworttexte** (`0x5B`):
  - `0x60` → `OK TX frei` / `OK TX gesperrt`
  - `0x62` → `OK H<n>`
  - `0x63` → `OK P<dBm>` (tatsächlich eingestellter Wert)
  - `0x64` → `OK Warteschlange leer`
  - `0x65` → `OK PH<µs>`
- **`0x5F` `tx_an`** = Anzahl der eingeplanten bzw. gerade gesendeten Rahmen (0..32).
- **`0x63`:** Rundung auf den nächsten Wert aus −40, −20, −16, −12, −8, −4, 0, +2…+8 dBm; bei Gleichstand der kleinere.
- **Diagnose `D`:** `h=` Zähler, `per=` gemessene Slotperiode min..max (TIMER0), `sfd=`/`cca=` Abstand Grenze → SFD
  (letzter, min..max), Zähler gesendet/zu spät/belegt, Freigabe, Leistung.

### 0.4 „Leuchtfeuer“ (05.12.2026)

Funktional wie 0.3, neue Kennung `pharos-radio 0.4 Leuchtfeuer`. Mit diesem Stand gelang am 05.12.2026 die erste
Neuanmeldung von Optimierern ohne altes Gateway und ohne Steuergerät (Ursache der Fehlversuche war nicht die Firmware,
sondern die Aufnahmeschwelle der Optimierer). Der RX-Wächter von 0.3
war unschuldig: auch 0.2 blieb auf dem stillen Kanal ohne Empfang, weil schlicht kein Modul sendete.

### 0.3: RX-Wächter und Funk-Reset (Fehler vom 04.12.2026)

**Fehlerbild mit 0.2:** Bei der Live-Neuanlage zählte der Stick nach einer Kanalsuche keine empfangenen Rahmen mehr.
Das blieb auch nach erneutem `C22`, `L2` und während laufendem Senden so; erst ein Neustart half.

**Nachstellversuch:** Der Fehler ließ sich auf der Bank nicht nachstellen:
- 70 schnelle Kanalwechsel in V1 und V2
- Port-Neuöffnungen wie beim Neustart des Pharos-Dienstes
- Wechsel mit Senden auf Kanal 26

Funk-Zustand, Register und HF-Takt waren dabei immer korrekt.

**Schwachstellen in 0.2, die einen solchen Zustand erklären können:**
- `rx_resume()` hat `RXEN` ausgelöst, ohne zu prüfen, ob der Funk wirklich DISABLED ist. Aus jedem anderen Zustand wird
  `RXEN` ignoriert. Beim Verwerfen eines scharfen Eintrags (`0x60`/`0x62`/`0x64`/DTR) genau an der Slotgrenze wäre der
  Funk so in TXIDLE bzw. DISABLED stehen geblieben.
- Kanalwechsel haben den Funk nur per DISABLE umgestellt, ohne vollen Reset.
- Es gab keine Selbstheilung.

**Änderungen in 0.3:**
- **`rx_resume()`:** schaltet vor `RXEN` immer sicher auf DISABLED.
- **Kanalwechsel (`C`) und Neustart durch den Wächter:** setzen den Funkblock über `POWER` 0/1 vollständig zurück
  (wie Nordics 802.15.4-Treiber) und stellen ihn neu ein.
- **RX-Wächter** in der Hauptschleife, alle 10 ms, nur wenn nicht gesendet wird. Er startet den Empfang neu, wenn:
  - der Funk 30 ms lang weder in RXRU noch in RX steht (Zähler `Zustand`),
  - RX > 1 s ohne END läuft, obwohl seit dem letzten END ≥ 3 RSSI-Stichproben ≥ −94 dBm lagen (Zähler `still`),
  - RX > 10 s ganz ohne END läuft (Zähler `lang`).

  Ein Neustart kostet unter 100 µs Empfang. Auf Kanal 22 liegt am Aufstellort starke Fremdenergie (bis −29 dBm,
  vermutlich WLAN). Dort löst „still“ in Lücken des Verkehrs etwa alle 4 s aus. Das ist gewollt billig, die
  Zähler machen es sichtbar.
- **Diagnose `D`:** liefert eine zweite Zeile:
  - `rx=` Funk-Zustand (3 = RX), `txs=` Sendezustand, `ch=`
  - `end=` ms seit dem letzten END, `rssi=` höchste Stichprobe seit dem letzten `D`, `belegt=` belegte Stichproben
    seit dem letzten END
  - `wd=Zustand/still/lang`, `neu=` Anzahl RX-Starts
  - `ok`/`crc`/`ovf`, `hf=` 1 = Quarz
- **Testhilfen** (senden nie):
  - `X1` schaltet den Funk ab, ohne ihn neu zu starten.
  - `X2` verstimmt den Empfänger um 3 MHz.

  Beides muss der Wächter selbst beheben.

### Grenzen

- **CCA-Schwelle:** Die Umrechnung −75 dBm → 17 folgt der Datenblattformel. Am belegten Kanal ist sie nicht geprüft:
  Auf Kanal 26 war es beim Test immer frei, Ergebnis 2 kam nie vor.
- **SFD-Zeitpunkt:** Gemessen ist das ADDRESS-Ereignis des eigenen Senders. Wann ein fremder Empfänger seinen SFD
  stempelt, ist ohne zweiten Empfänger nicht gemessen.
- **Gang gegen das alte Gateway:** Die Uhr des alten Gateways läuft gegenüber dem Stick um etwa +75 ppm anders, das sind rund 300 µs je
  Block aus 800 Slots. Der Host muss die Phase mit `0x65` laufend nachführen.

### Selbsttest

`tools/stick_selftest.py` braucht pyserial und den Port für sich allein (`systemctl stop pharos`).

Ohne Schalter wird nur empfangen:
- Version
- V1
- V2 mit Beacon-Analyse, Phasen- und Zählerabgleich
- Sperre
- Rundung der Sendeleistung

Mit `--tx-test` wird zusätzlich gesendet, **nur auf Kanal 26** mit −20 dBm, PAN 0xBEEF, Ziel 0xFFFF und ASCII-Nutzlast.
Geprüft werden:
- Slotfolge, zwei Rahmen im selben Slot, CCA
- vergangener Slot, volle Warteschlange, Leeren
- Beacon-Filter: gefährliche Beacons nur weit in der Zukunft eingeplant, sie werden sofort verworfen
- `0x62`, Sperre, Sperre nach DTR-Wegfall

Zum Schluss stellt das Skript immer gesperrt, Kanal 22 und V1 ein.

## Bauen

`./build.sh` holt TinyUSB 0.17.0 (MIT) mit nrfx (BSD-3) und baut mit `gcc-arm-none-eabi`. Danach aktualisiert es
`manifest.json` (sha256). Die eigenen Quellen liegen unter `src/`, mit einem Board `mdk_dongle` für TinyUSB.
