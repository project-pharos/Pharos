# Pharos-Funkstick: USB-Protokoll Version 2 (Firmware 0.2, Senden)

Gilt ab Firmware 0.2. Die Rahmen-Datensätze der Version 1 (`0x5A`, `0x5B`, `0x5C`) bleiben unverändert, so dass ein
Host der Version 1 weiter mithören kann. Alle Zahlen sind little-endian, sofern nicht anders angegeben.

## Rahmung (beide Richtungen)

`A5 <typ> <len> <daten[len]>`, wobei `len` ≤ 250 ist.

## Zeitschlitz-Zähler (Netzuhr)

- **Takt:** Die Firmware zählt `hslot` als freilaufenden u32. Er erhöht sich alle **5,000 ms** (TIMER1, aus dem
  HFXO-Quarz) und beginnt beim Start bei 0.
- **Umrechnung:** Den Netz-HyperSlot (0..191999, 16-Minuten-Takt) berechnet der Host als
  `(hslot + offset) % 192000`. Den Offset legt der Host fest.
- **Slotgrenze:** Sie ist der Zeitpunkt, an dem der Zähler weiterschaltet. Gesendete Rahmen beginnen (SFD) einen
  festen, kleinen Abstand nach der Slotgrenze, nämlich Hochlaufzeit des Funks plus Präambel. Die Firmware meldet
  diesen Abstand in `0x5F`.
- **Gleichlauf:** Mit `0x62` kann der Host den Zähler auf einen Wert setzen, etwa um im Mithör-Betrieb auf die Uhr
  eines vorhandenen Gateways zu synchronisieren. Phasenfeinabgleich ist mit `0x65` möglich.

## Host → Stick

| Typ | Daten | Wirkung |
|---|---|---|
| ASCII-Zeilen | `C<11..26>`, `V`, `B`, `S` | wie Version 1 (Kanal, Version, Bootloader, Status) |
| `0x60` | `"PHTX"` (4 Byte) + u8 an (1/0) | Senden freigeben (1) bzw. sperren (0). Nach jedem Start ist Senden **gesperrt**. Ohne genau diese Kennung keine Wirkung. Sperren leert die Sendewarteschlange. |
| `0x61` | u32 `hslot` + u8 `id` + u8 `flags` + PSDU (ohne FCS) | Rahmen für den Slot `hslot` einplanen. Gesendet wird an der Slotgrenze, die FCS hängt die Firmware an. `flags` Bit 0: CCA vor dem Senden (−75 dBm wie die Optimierer); bei belegtem Kanal Ergebnis 2. Höchstens 32 eingeplante Rahmen. Liegt `hslot` schon in der Vergangenheit: kein Senden, Ergebnis 1. |
| `0x62` | u32 `hslot` | Zähler sofort auf diesen Wert setzen. Eingeplante Rahmen verfallen (Ergebnis 3). |
| `0x63` | i8 dBm | Sendeleistung, auf den nächsten erlaubten nRF52840-Wert gerundet (−40..+8). Standard 0 dBm. |
| `0x64` | — | Warteschlange leeren (Ergebnis 3 für alle) |
| `0x65` | i16 µs | Phase des Slot-Takts um höchstens ±2500 µs verschieben (einmalig, Feinabgleich) |

## Stick → Host

| Typ | Daten | Bedeutung |
|---|---|---|
| `0x5A` | u32 t_us, i8 rssi, u8 crc_ok, u8 kanal, PSDU inkl. FCS | empfangener Rahmen, Version 1 (nur ohne Version 2 aktiv) |
| `0x5B` | Text | Antwort/Info; Version beginnt mit `pharos-radio` |
| `0x5C` | u32 t_us, u32 ok, u32 crc_fail, u32 ueberlauf, u8 kanal | Status je Sekunde (Version 1) |
| `0x5D` | u32 hslot, u16 slot_us, i8 rssi, u8 crc_ok, u8 kanal, PSDU inkl. FCS | empfangener Rahmen, Version 2: Zähler und µs seit der Slotgrenze beim SFD |
| `0x5E` | u8 `id`, u8 Ergebnis, u32 hslot | Sendeergebnis: 0 gesendet, 1 zu spät, 2 Kanal belegt (CCA), 3 verworfen (Sperre/Zähler gesetzt/geleert), 4 Warteschlange voll, 5 Senden gesperrt |
| `0x5F` | u32 t_us, u32 hslot, u32 ok, u32 crc_fail, u32 ueberlauf, u8 kanal, u8 tx_frei, u8 tx_an, i8 dbm, u16 sfd_offset_us | Status je Sekunde, Version 2 |

Nach dem Start sendet die Firmware 0.2 wie Version 1 die Datensätze `0x5A`/`0x5C`, damit ältere Hosts weiter
funktionieren. Mit der ASCII-Zeile `L2` schaltet der Host auf `0x5D`/`0x5F` um, mit `L1` wieder zurück.

## Sicherheit (in der Firmware)

- Senden ist nach jedem Start und nach jedem USB-Trennen gesperrt (`0x60` nötig).
- **Kein Rahmen ohne Plan:** Gesendet wird nur, was der Host mit `0x61` eingeplant hat.
- **Prüfung unverschlüsselter Fremd-Beacons** (FC ohne Sicherheitsbit, Typ 3) vor dem Senden. Verworfen
  (Ergebnis 3) werden Beacons mit einem dieser Inhalte:
  - Sonderkommando (Offset 0x1C) ≠ 0
  - Flags D Bit 5 (Reset aller Knoten)
  - Flags A Bit 4 = 0 (PV aus)

  Die Prüfung für verschlüsselte Rahmen und das bewusste PV-Aus macht der Host.
