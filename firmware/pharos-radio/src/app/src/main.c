/* Pharos-Funkstick 0.2: nRF52840 empfaengt IEEE 802.15.4 (Mesh, Standard Kanal 22) und gibt jeden Rahmen ueber
 * USB-CDC an den Host; dazu Zeitschlitz-Zaehler (5 ms) und geplantes Senden an Slotgrenzen.
 * Protokoll: firmware/pharos-radio/PROTOCOL.md (Version 2). Senden ist nach jedem Start und nach jedem USB-Trennen
 * gesperrt; nur der Host kann es mit 0x60 "PHTX" 1 freigeben, und gesendet wird nur, was er mit 0x61 eingeplant hat.
 *
 * Host -> Stick
 *   ASCII-Zeilen: "C<11..26>" Kanal, "V" Version, "B" UF2-Bootloader, "S" Status, "L1"/"L2" Datensatz-Version,
 *                 "D" Diagnose (Text). 1200 Baud setzen (1200-bps-Touch) springt ebenfalls in den Bootloader.
 *   Datensaetze A5 <typ> <len> <daten>: 0x60 Freigabe, 0x61 einplanen, 0x62 Zaehler setzen, 0x63 Sendeleistung,
 *                 0x64 Warteschlange leeren, 0x65 Phase verschieben.
 * Stick -> Host (A5 <typ> <len> <daten>)
 *   V1 (nach dem Start): 0x5A Rahmen, 0x5C Status. V2 (nach "L2"): 0x5D Rahmen, 0x5F Status. Immer: 0x5B Text,
 *   0x5E Sendeergebnis.
 *
 * Zeitbasis (alles aus dem HFXO, 1 MHz):
 *   TIMER0  freilaufend, t_us der V1-Datensaetze; CC1 = SFD (PPI 26), CC3 = letzte Slotgrenze, CC0/CC2 Momentwerte
 *   TIMER1  Slot-Takt: CC0 = Periode (5000, COMPARE0->CLEAR), Zaehler = us seit Slotgrenze; CC1 = SFD (Fork von
 *           PPI 26), CC2 = Vorbereitung des Sendens (400 us vor der Grenze), CC3 = CCA-Start (vor der Grenze)
 *   TIMER2  Zaehler der Slotgrenzen (PPI 1), CC1 = SFD (PPI 0); hslot = hslot_base + Zaehler
 *   Sendezeitpunkt per PPI: TIMER1 COMPARE0 -> RADIO TXEN (PPI 2) bzw. COMPARE3 -> RADIO RXEN mit CCA-Shorts (PPI 3);
 *   beide Kanaele schalten sich ueber die Kanalgruppe 0 nach einmaligem Ausloesen selbst ab.
 */
#include <string.h>
#include <stdio.h>
#include "bsp/board_api.h"
#include "tusb.h"
#include "nrf.h"

#define FW_VERSION "pharos-radio 0.4 Leuchtfeuer (Senden gesperrt bis Freigabe)"
#define APP_START  0x23000u

#define SLOT_US      5000u        /* Slotlaenge */
#define PREARM_US    400u         /* Senden vorbereiten (RX aus, Puffer, PPI) so lange vor der Slotgrenze */
#define CCA_LEAD_US  149u         /* RXEN fuer CCA so lange vor der Grenze (Hochlauf RX + CCA 128 us + Umschalten),
                                     gemessen so abgeglichen, dass der SFD wie ohne CCA bei 180 us liegt */
#define SFD_CALC_US  180u         /* gemessen (TIMER1 bei RADIO ADDRESS): Startwert fuer 0x5F bis zum ersten Senden */
#define CCA_ED_DBM   (-75)        /* CCA-Schwelle wie die Optimierer */
#define ED_RSSIOFFS  (-92)        /* nRF52840: P[dBm] = ED_RSSIOFFS + Hardwarewert (1 dB je Stufe) */
#define WD_BUSY_DBM  (-94)        /* RX-Waechter: Kanal gilt als belegt ab dieser Energie (RSSI-Stichprobe) */
#define WD_STILL_MS  1000u        /* ... und ohne END so lange -> RX neu starten */
#define WD_LONG_MS   10000u       /* ohne END so lange (auch freier Kanal) -> RX neu starten */
#define TXQ          32
#define PSDU_MAX     125          /* ohne FCS */

/* ---------------------------------------------------------------- Empfang (ISR-Ring) */
typedef struct { uint32_t t, hslot; uint16_t slot_us; int8_t rssi; uint8_t crc_ok, ch, len; uint8_t psdu[127]; } rec_t;
#define RING 64
static volatile rec_t ring[RING];
static volatile uint32_t ring_w, ring_r, n_ok, n_crc, n_ovf;
static uint8_t rxbuf[1 + 127] __attribute__((aligned(4)));
static uint8_t txbuf[1 + 127] __attribute__((aligned(4)));
static volatile uint8_t channel = 22;
static volatile int8_t tx_dbm = 0;
static volatile uint32_t n_resume, last_end_ms;
static volatile uint32_t wd_busy_n, n_wd_state, n_wd_still, n_wd_long;
static volatile int8_t wd_rssi_max = -128;

/* ---------------------------------------------------------------- Zeitschlitz-Zaehler */
static volatile uint32_t hslot_base;        /* hslot = hslot_base + TIMER2-Zaehler */
static volatile uint32_t prearm_slot;       /* Slot, fuer den die Vorbereitung zuletzt lief */
static volatile uint8_t phase_req, phase_restore;
static volatile int16_t phase_us;
static volatile uint32_t last_bnd, per_min = 0xFFFFFFFFu, per_max, per_n;   /* Messung Slotperiode (TIMER0) */

/* ---------------------------------------------------------------- Senden */
enum { Q_FREE = 0, Q_PEND, Q_ACTIVE, Q_DONE };
typedef struct { uint32_t hslot, seq; uint8_t state, id, flags, len, result; uint8_t psdu[PSDU_MAX]; } txe_t;
static volatile txe_t txq[TXQ];
static uint32_t txq_seq;
enum { TX_IDLE = 0, TX_ARMED, TX_ACTIVE };
static volatile uint8_t tx_state, tx_enabled, tx_abort, tx_ppi;
static volatile int8_t tx_cur = -1;
static volatile uint32_t tx_slot;
static volatile uint16_t sfd_off = SFD_CALC_US;           /* gemessen (letztes Senden an der Grenze ohne CCA) */
static volatile uint16_t sfd_min = 0xFFFF, sfd_max, sfd_cca_last, sfd_cca_min = 0xFFFF, sfd_cca_max;
static volatile uint32_t n_tx, n_tx_cca, n_late, n_busy;

static uint8_t log_v2;                                    /* 0: V1-Datensaetze (0x5A/0x5C), 1: V2 (0x5D/0x5F) */

static inline uint32_t t0_now_isr(void) { NRF_TIMER0->TASKS_CAPTURE[0] = 1; return NRF_TIMER0->CC[0]; }
static inline uint32_t hslot_isr(void)  { NRF_TIMER2->TASKS_CAPTURE[3] = 1; return hslot_base + NRF_TIMER2->CC[3]; }
static inline uint32_t hslot_main(void) { NRF_TIMER2->TASKS_CAPTURE[2] = 1; return hslot_base + NRF_TIMER2->CC[2]; }

/* ---------------------------------------------------------------- Funk */
static void radio_wait_disabled(void) {
  NRF_RADIO->EVENTS_DISABLED = 0;
  if ((NRF_RADIO->STATE & RADIO_STATE_STATE_Msk) == RADIO_STATE_STATE_Disabled) return;   /* schon aus */
  NRF_RADIO->TASKS_DISABLE = 1;
  for (uint32_t i = 0; i < 100000 && !NRF_RADIO->EVENTS_DISABLED; i++) {}
  NRF_RADIO->EVENTS_DISABLED = 0;
}

static void rx_store(void) {                       /* fertigen Empfangsrahmen (END) in den Ring */
  uint8_t len = rxbuf[0] & 0x7F;
  uint32_t w = ring_w;
  if (w - ring_r >= RING) { n_ovf++; return; }
  volatile rec_t *r = &ring[w % RING];
  r->t = NRF_TIMER0->CC[1];
  r->slot_us = (uint16_t)NRF_TIMER1->CC[1];
  r->hslot = hslot_base + NRF_TIMER2->CC[1];
  r->rssi = (int8_t)(-(int)NRF_RADIO->RSSISAMPLE);
  r->crc_ok = NRF_RADIO->CRCSTATUS & 1;
  r->ch = channel;
  r->len = len;
  for (uint8_t i = 0; i < len; i++) r->psdu[i] = rxbuf[1 + i];
  if (r->crc_ok) n_ok++; else n_crc++;
  last_end_ms = board_millis();
  ring_w = w + 1;
}

static void rx_resume(void) {                      /* -> Dauerempfang; Funk wird vorher sicher DISABLED */
  n_resume++;
  if ((NRF_RADIO->STATE & RADIO_STATE_STATE_Msk) != RADIO_STATE_STATE_Disabled) {
    NRF_RADIO->SHORTS = 0;                          /* RXEN wirkt nur aus DISABLED, sonst bliebe der Funk stehen */
    radio_wait_disabled();
  }
  NRF_RADIO->PACKETPTR = (uint32_t)rxbuf;
  NRF_RADIO->SHORTS = RADIO_SHORTS_RXREADY_START_Msk | RADIO_SHORTS_ADDRESS_RSSISTART_Msk | RADIO_SHORTS_END_START_Msk;
  NRF_RADIO->INTENCLR = 0xFFFFFFFFu;
  NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->INTENSET = RADIO_INTENSET_END_Msk;
  NRF_RADIO->TASKS_RXEN = 1;
}

static void rx_stop(void) {                        /* Empfang beenden; fertigen Rahmen noch sichern */
  NRF_RADIO->SHORTS = 0;
  NRF_RADIO->INTENCLR = 0xFFFFFFFFu;
  if (NRF_RADIO->EVENTS_END) { NRF_RADIO->EVENTS_END = 0; rx_store(); }
  radio_wait_disabled();
  if (NRF_RADIO->EVENTS_END) { NRF_RADIO->EVENTS_END = 0; rx_store(); }
}

/* aufrufen mit gesperrten Interrupts und tx_state == TX_IDLE */
static void radio_config(uint8_t ch) {
  NRF_RADIO->SHORTS = 0;
  NRF_RADIO->INTENCLR = 0xFFFFFFFFu;
  radio_wait_disabled();
  NRF_RADIO->POWER = 0;                           /* voller Reset des Funkblocks (wie Nordics 802.15.4-Treiber): */
  (void)NRF_RADIO->POWER;                         /* raeumt jeden haengenden Zustand und alle Register auf */
  NRF_RADIO->POWER = 1;
  NRF_RADIO->EVENTS_END = 0; NRF_RADIO->EVENTS_DISABLED = 0; NRF_RADIO->EVENTS_ADDRESS = 0;
  NRF_RADIO->MODE = RADIO_MODE_MODE_Ieee802154_250Kbit << RADIO_MODE_MODE_Pos;
  NRF_RADIO->MODECNF0 = (RADIO_MODECNF0_RU_Fast << RADIO_MODECNF0_RU_Pos) | (RADIO_MODECNF0_DTX_Center << RADIO_MODECNF0_DTX_Pos);
  NRF_RADIO->FREQUENCY = (uint32_t)(5 + 5 * (ch - 11));          /* 2405 + 5*(ch-11) MHz, ch22 -> 2460, ch26 -> 2480 */
  NRF_RADIO->PCNF0 = (8 << RADIO_PCNF0_LFLEN_Pos) | (RADIO_PCNF0_PLEN_32bitZero << RADIO_PCNF0_PLEN_Pos)
                   | (RADIO_PCNF0_CRCINC_Include << RADIO_PCNF0_CRCINC_Pos);
  NRF_RADIO->PCNF1 = (127 << RADIO_PCNF1_MAXLEN_Pos);
  NRF_RADIO->CRCCNF = (RADIO_CRCCNF_LEN_Two << RADIO_CRCCNF_LEN_Pos)
                    | (RADIO_CRCCNF_SKIPADDR_Ieee802154 << RADIO_CRCCNF_SKIPADDR_Pos);
  NRF_RADIO->CRCPOLY = 0x11021;
  NRF_RADIO->CRCINIT = 0;
  NRF_RADIO->TXPOWER = (uint32_t)(uint8_t)tx_dbm;
  NRF_RADIO->CCACTRL = (RADIO_CCACTRL_CCAMODE_EdMode << RADIO_CCACTRL_CCAMODE_Pos)
                     | ((uint32_t)(CCA_ED_DBM - ED_RSSIOFFS) << RADIO_CCACTRL_CCAEDTHRES_Pos);
  NVIC_SetPriority(RADIO_IRQn, 0);
  NVIC_EnableIRQ(RADIO_IRQn);
  rx_resume();
}

/* ---------------------------------------------------------------- Sendewarteschlange (ISR-Seite) */
static inline void q_done(int i, uint8_t res) {
  txq[i].result = res;
  if (res == 1) n_late++;
  if (res == 2) n_busy++;
  txq[i].state = Q_DONE;
}

static uint32_t airtime_us(int i, int cca) {     /* Hochlauf + Praeambel/SFD/PHR + PSDU inkl. FCS + Reserve */
  return 40u + (cca ? 168u : 0u) + 192u + 32u * (txq[i].len + 2u) + 60u;
}

static void tx_load(int i) {
  uint8_t n = txq[i].len;
  txbuf[0] = (uint8_t)(n + 2);                      /* PHR: Laenge inkl. FCS; FCS haengt die Hardware an */
  for (uint8_t k = 0; k < n; k++) txbuf[1 + k] = txq[i].psdu[k];
  NRF_RADIO->PACKETPTR = (uint32_t)txbuf;
  NRF_TIMER1->CC[1] = 0xFFFFFFFFu;                  /* Marke: ADDRESS beim Senden ueberschreibt sie (PPI 26 Fork) */
  NRF_RADIO->EVENTS_ADDRESS = 0; NRF_RADIO->EVENTS_PHYEND = 0; NRF_RADIO->EVENTS_END = 0;
  NRF_RADIO->EVENTS_CCABUSY = 0; NRF_RADIO->EVENTS_CCAIDLE = 0; NRF_RADIO->EVENTS_DISABLED = 0;
  NRF_RADIO->EVENTS_TXREADY = 0; NRF_RADIO->EVENTS_RXREADY = 0; NRF_RADIO->EVENTS_READY = 0;
  if (txq[i].flags & 1)
    NRF_RADIO->SHORTS = RADIO_SHORTS_RXREADY_CCASTART_Msk | RADIO_SHORTS_CCAIDLE_TXEN_Msk | RADIO_SHORTS_CCABUSY_DISABLE_Msk
                      | RADIO_SHORTS_TXREADY_START_Msk | RADIO_SHORTS_PHYEND_DISABLE_Msk;
  else
    NRF_RADIO->SHORTS = RADIO_SHORTS_TXREADY_START_Msk | RADIO_SHORTS_PHYEND_DISABLE_Msk;
  NRF_RADIO->INTENCLR = 0xFFFFFFFFu;
  NRF_RADIO->INTENSET = RADIO_INTENSET_DISABLED_Msk;
  txq[i].state = Q_ACTIVE;
  tx_cur = (int8_t)i;
}

static int q_pick(uint32_t slot) {               /* aeltester eingeplanter Eintrag fuer diesen Slot */
  int best = -1;
  for (int i = 0; i < TXQ; i++)
    if (txq[i].state == Q_PEND && txq[i].hslot == slot && (best < 0 || (int32_t)(txq[i].seq - txq[best].seq) < 0)) best = i;
  return best;
}

/* Vorbereitung PREARM_US vor der Slotgrenze (TIMER1 COMPARE2) */
static void tx_prearm(void) {
  uint32_t now = t0_now_isr();
  uint32_t bnd = NRF_TIMER0->CC[3];
  if (last_bnd && bnd != last_bnd && !phase_restore) {
    uint32_t p = bnd - last_bnd;
    if (p < per_min) per_min = p;
    if (p > per_max) per_max = p;
    per_n++;
  }
  last_bnd = bnd;
  uint32_t next = hslot_isr() + 1;
  prearm_slot = next;
  for (int i = 0; i < TXQ; i++)                   /* verpasste Slots: zu spaet */
    if (txq[i].state == Q_PEND && (int32_t)(txq[i].hslot - next) < 0) q_done(i, 1);
  int i = q_pick(next);
  if (i < 0) return;
  if (!tx_enabled) { q_done(i, 3); return; }
  if (tx_state != TX_IDLE) { q_done(i, 1); return; }
  int cca = txq[i].flags & 1;
  uint32_t trig = cca ? NRF_TIMER1->CC[3] : NRF_TIMER1->CC[0];   /* Ausloesezeitpunkt in us seit der Slotgrenze */
  if (now - bnd + 60u > trig) { q_done(i, 1); return; }
  rx_stop();
  tx_load(i);
  tx_slot = next;
  tx_abort = 0;
  tx_ppi = 1;
  tx_state = TX_ARMED;
  if (t0_now_isr() - bnd + 20u > trig) {          /* zu knapp geworden: nicht mehr scharf schalten */
    tx_state = TX_IDLE; tx_cur = -1; q_done(i, 1); rx_resume(); return;
  }
  NRF_PPI->CHENSET = cca ? (1u << 3) : (1u << 2);  /* einmalig, Gruppe 0 schaltet ab */
}

/* nach einem Rahmen: weiterer Rahmen fuer denselben Slot direkt hinterher, sonst zurueck auf Empfang */
static void tx_next_or_rx(void) {
  if (tx_enabled && !tx_abort) {
    int i;
    while ((i = q_pick(tx_slot)) >= 0) {
      uint32_t el = t0_now_isr() - NRF_TIMER0->CC[3];
      if (el + airtime_us(i, txq[i].flags & 1) + PREARM_US > NRF_TIMER1->CC[0]) { q_done(i, 1); continue; }
      tx_load(i);
      tx_ppi = 0;
      tx_state = TX_ACTIVE;
      if (txq[i].flags & 1) NRF_RADIO->TASKS_RXEN = 1; else NRF_RADIO->TASKS_TXEN = 1;
      return;
    }
  }
  tx_state = TX_IDLE;
  rx_resume();
}

void RADIO_IRQHandler(void) {
  if (tx_state == TX_IDLE) {
    if (NRF_RADIO->EVENTS_END) { NRF_RADIO->EVENTS_END = 0; rx_store(); }
    return;
  }
  if (!NRF_RADIO->EVENTS_DISABLED) return;
  NRF_RADIO->EVENTS_DISABLED = 0;
  int i = tx_cur;
  uint8_t res;
  if (tx_abort) res = 3;
  else if (NRF_RADIO->EVENTS_CCABUSY) res = 2;
  else if (NRF_RADIO->EVENTS_PHYEND) res = 0;
  else res = 3;
  if (res == 0 && i >= 0) {
    int cca = txq[i].flags & 1;
    uint32_t c = NRF_TIMER1->CC[1];
    if (tx_ppi && c < 0xFFFFu) {                  /* an der Slotgrenze per PPI ausgeloest: Abstand Grenze -> SFD */
      uint16_t s = (uint16_t)c;
      if (cca) { sfd_cca_last = s; if (s < sfd_cca_min) sfd_cca_min = s; if (s > sfd_cca_max) sfd_cca_max = s; }
      else { sfd_off = s; if (s < sfd_min) sfd_min = s; if (s > sfd_max) sfd_max = s; }
    }
    if (cca) n_tx_cca++; else n_tx++;
  }
  NRF_RADIO->EVENTS_CCABUSY = 0; NRF_RADIO->EVENTS_CCAIDLE = 0; NRF_RADIO->EVENTS_PHYEND = 0;
  NRF_RADIO->EVENTS_END = 0; NRF_RADIO->EVENTS_ADDRESS = 0;
  if (i >= 0) q_done(i, res);
  tx_cur = -1;
  tx_next_or_rx();
}

static void set_period(uint32_t p) {
  NRF_TIMER1->CC[0] = p;
  NRF_TIMER1->CC[2] = p - PREARM_US;
  NRF_TIMER1->CC[3] = p - CCA_LEAD_US;
}

void TIMER1_IRQHandler(void) {
  if (NRF_TIMER1->EVENTS_COMPARE[0]) {            /* Slotgrenze; nur fuer den Phasenabgleich aktiv */
    NRF_TIMER1->EVENTS_COMPARE[0] = 0;
    if (phase_restore) { set_period(SLOT_US); phase_restore = 0; last_bnd = 0; }   /* verschobene Periode nicht messen */
    if (phase_req) { set_period((uint32_t)((int32_t)SLOT_US + phase_us)); phase_req = 0; phase_restore = 1; }
    if (!phase_req && !phase_restore) NRF_TIMER1->INTENCLR = TIMER_INTENCLR_COMPARE0_Msk;
  }
  if (NRF_TIMER1->EVENTS_COMPARE[2]) {
    NRF_TIMER1->EVENTS_COMPARE[2] = 0;
    tx_prearm();
  }
}

/* ---------------------------------------------------------------- Senden (Hauptschleife, mit IRQ-Sperre) */
/* Warteschlange leeren; abort=1 bricht auch einen laufenden Rahmen ab (Sperre) */
static void tx_flush(int abort) {
  __disable_irq();
  NRF_PPI->CHENCLR = (1u << 2) | (1u << 3);
  if (tx_state == TX_ARMED && (NRF_RADIO->STATE & RADIO_STATE_STATE_Msk) == RADIO_STATE_STATE_Disabled) {
    int i = tx_cur;                               /* noch nicht ausgeloest: zurueck auf Empfang */
    if (i >= 0) q_done(i, 3);
    tx_cur = -1; tx_state = TX_IDLE;
    rx_resume();
  } else if (tx_state != TX_IDLE && abort) {
    tx_abort = 1;
    NRF_RADIO->SHORTS = 0;
    NRF_RADIO->TASKS_DISABLE = 1;                 /* ISR meldet Ergebnis 3 und schaltet auf Empfang */
  }
  for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND) q_done(i, 3);
  __enable_irq();
}

static void tx_lock(void) { tx_enabled = 0; tx_flush(1); }

static void wait_tx_idle_disable_irq(void) {     /* kehrt mit gesperrten Interrupts und tx_state == TX_IDLE zurueck */
  for (;;) {
    __disable_irq();
    if (tx_state == TX_IDLE) return;
    __enable_irq();
  }
}

/* unverschluesselte Fremd-Beacons mit gefaehrlichem Inhalt erkennen (PROTOCOL.md "Sicherheit") */
static int frame_unsafe(const uint8_t *p, uint8_t n) {
  if (n < 3) return 0;
  uint16_t fc = (uint16_t)(p[0] | p[1] << 8);
  int dm = (fc >> 10) & 3, sm = (fc >> 14) & 3;
  if (dm == 1 || sm == 1) return 1;               /* reservierter Adressmodus: nicht pruefbar -> verwerfen */
  int o = 3;
  if (dm) o += 2 + (dm == 3 ? 8 : 2);
  if (sm) { if (!((fc & 0x40) && dm)) o += 2; o += (sm == 3 ? 8 : 2); }
  if (o > n) return 1;                            /* MAC-Kopf unvollstaendig -> verwerfen */
  if (fc & 0x08) return 0;                        /* gesichert: prueft der Host */
  const uint8_t *b = p + o; int m = n - o;
  if (m < 2 || b[0] != 0x00 || b[1] != 0x03) return 0;   /* kein Beacon (Typ BE16 3) */
  if (m < 0x21) return 1;                         /* Beacon zu kurz zum Pruefen */
  if (b[0x1C] | b[0x1D] | b[0x1E] | b[0x1F]) return 1;   /* Sonderkommando */
  if (b[0x20] & 0x20) return 1;                   /* Flags D Bit 5: Reset aller Knoten */
  if (!(b[0x14] & 0x10)) return 1;                /* Flags A Bit 4 = 0: PV aus */
  return 0;
}

/* ---------------------------------------------------------------- USB-Ausgabe */
static void put_rec(uint8_t typ, const uint8_t *a, uint8_t na, const uint8_t *b, uint8_t nb) {
  if (!tud_cdc_connected()) return;
  if (tud_cdc_write_available() < (uint32_t)(3 + na + nb)) return;   /* Host zu langsam: verwerfen statt blockieren */
  uint8_t h[3] = { 0xA5, typ, (uint8_t)(na + nb) };
  tud_cdc_write(h, 3); if (na) tud_cdc_write(a, na); if (nb) tud_cdc_write(b, nb);
}
static void put_text(const char *s) { put_rec(0x5B, (const uint8_t *)s, (uint8_t)strlen(s), NULL, 0); tud_cdc_write_flush(); }

static void put_result(uint8_t id, uint8_t res, uint32_t hs) {
  uint8_t d[6] = { id, res }; memcpy(d + 2, &hs, 4);
  put_rec(0x5E, d, 6, NULL, 0);
}

static void enter_bootloader(void) {
  __disable_irq();
  NRF_PPI->CHENCLR = (1u << 2) | (1u << 3);
  NRF_RADIO->SHORTS = 0;
  NRF_RADIO->TASKS_DISABLE = 1;
  NRF_POWER->GPREGRET = 0x57;                                    /* Adafruit/Makerdiary UF2: DFU_MAGIC_UF2_RESET */
  NVIC_SystemReset();
}

void tud_cdc_line_coding_cb(uint8_t itf, cdc_line_coding_t const *lc) { (void)itf; if (lc->bit_rate == 1200) enter_bootloader(); }

static volatile uint8_t usb_gone;
void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts) { (void)itf; (void)rts; if (!dtr) usb_gone = 1; }
void tud_umount_cb(void) { usb_gone = 1; }
void tud_suspend_cb(bool remote_wakeup_en) { (void)remote_wakeup_en; usb_gone = 1; }

/* ---------------------------------------------------------------- RX-Waechter (Hauptschleife, alle 10 ms)
 * Steht der Funk ohne Senden nicht in RX (RXRU/RX), laeuft er > 1 s ohne END bei belegtem Kanal (mind. 3 RSSI-
 * Stichproben >= WD_BUSY_DBM seit dem letzten END) oder > 10 s ganz ohne END, wird der Empfang mit vollem Funk-Reset
 * neu gestartet. Zaehler: wd=Zustand/still/lang in "D". */
static void rx_restart(void) {                    /* mit gesperrten Interrupts und tx_state == TX_IDLE */
  radio_config(channel);
  last_end_ms = board_millis();
  wd_busy_n = 0;
}

static void rx_watchdog(uint32_t now) {
  static uint32_t wd_t, wd_bad, wd_seen_end;
  if (now - wd_t < 10) return;
  wd_t = now;
  __disable_irq();
  if (tx_state != TX_IDLE) { wd_bad = 0; __enable_irq(); return; }
  uint32_t st = NRF_RADIO->STATE & RADIO_STATE_STATE_Msk;
  if (st == RADIO_STATE_STATE_RxRu || st == RADIO_STATE_STATE_Rx) wd_bad = 0; else wd_bad++;
  if (wd_bad >= 3) { wd_bad = 0; n_wd_state++; rx_restart(); __enable_irq(); return; }
  if (last_end_ms != wd_seen_end) { wd_seen_end = last_end_ms; wd_busy_n = 0; }
  if (st == RADIO_STATE_STATE_Rx) {
    NRF_RADIO->EVENTS_RSSIEND = 0;
    NRF_RADIO->TASKS_RSSISTART = 1;
    for (uint32_t i = 0; i < 400 && !NRF_RADIO->EVENTS_RSSIEND; i++) {}
    if (NRF_RADIO->EVENTS_RSSIEND) {
      int r = -(int)NRF_RADIO->RSSISAMPLE;
      if (r >= WD_BUSY_DBM) wd_busy_n++;
      if (r > wd_rssi_max) wd_rssi_max = (int8_t)r;
    }
  }
  uint32_t age = now - last_end_ms;
  if (age > WD_STILL_MS && wd_busy_n >= 3) { n_wd_still++; rx_restart(); }
  else if (age > WD_LONG_MS) { n_wd_long++; rx_restart(); }
  __enable_irq();
}

/* ---------------------------------------------------------------- Befehle */
static const int8_t pw_ok[] = { -40, -20, -16, -12, -8, -4, 0, 2, 3, 4, 5, 6, 7, 8 };
static int8_t pw_round(int v) {
  int best = pw_ok[0];
  for (unsigned k = 0; k < sizeof pw_ok; k++) {
    int d = v - pw_ok[k], db = v - best;
    if (d < 0) d = -d;
    if (db < 0) db = -db;
    if (d < db) best = pw_ok[k];                  /* bei Gleichstand der kleinere Wert */
  }
  return (int8_t)best;
}

static void handle_bin(uint8_t typ, const uint8_t *d, uint8_t n) {
  char b[64];
  if (typ == 0x60) {
    if (n == 5 && memcmp(d, "PHTX", 4) == 0 && d[4] <= 1) {
      if (d[4]) { tx_enabled = 1; put_text("OK TX frei"); }
      else { tx_lock(); put_text("OK TX gesperrt"); }
    } else put_text("ERR 0x60 ohne Kennung");
  } else if (typ == 0x61) {
    if (n < 6) { put_text("ERR 0x61 zu kurz"); return; }
    uint32_t hs; memcpy(&hs, d, 4);
    uint8_t id = d[4], fl = d[5], len = (uint8_t)(n - 6);
    if (!tx_enabled) { put_result(id, 5, hs); return; }
    if (len < 1 || len > PSDU_MAX || frame_unsafe(d + 6, len)) { put_result(id, 3, hs); return; }
    if ((int32_t)(hs - prearm_slot) <= 0) { put_result(id, 1, hs); return; }
    int f = -1;
    for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_FREE) { f = i; break; }
    if (f < 0) { put_result(id, 4, hs); return; }
    volatile txe_t *e = &txq[f];
    e->hslot = hs; e->id = id; e->flags = fl; e->len = len; e->result = 0; e->seq = txq_seq++;
    for (uint8_t k = 0; k < len; k++) e->psdu[k] = d[6 + k];
    __disable_irq();
    if ((int32_t)(hs - prearm_slot) <= 0) { __enable_irq(); put_result(id, 1, hs); return; }   /* Vorbereitung lief gerade */
    e->state = Q_PEND;
    __enable_irq();
  } else if (typ == 0x62) {
    if (n != 4) { put_text("ERR 0x62"); return; }
    uint32_t v; memcpy(&v, d, 4);
    __disable_irq();
    NRF_TIMER2->TASKS_CAPTURE[2] = 1;
    hslot_base = v - NRF_TIMER2->CC[2];
    NRF_TIMER0->TASKS_CAPTURE[2] = 1;
    uint32_t el = NRF_TIMER0->CC[2] - NRF_TIMER0->CC[3];
    prearm_slot = (el + 5u >= NRF_TIMER1->CC[2]) ? v + 1 : v;   /* Vorbereitung fuer v+1 schon gelaufen? */
    __enable_irq();
    tx_flush(0);
    snprintf(b, sizeof b, "OK H%lu", (unsigned long)v); put_text(b);
  } else if (typ == 0x63) {
    if (n != 1) { put_text("ERR 0x63"); return; }
    tx_dbm = pw_round((int8_t)d[0]);
    NRF_RADIO->TXPOWER = (uint32_t)(uint8_t)tx_dbm;            /* wirkt ab dem naechsten TXEN */
    snprintf(b, sizeof b, "OK P%d", tx_dbm); put_text(b);
  } else if (typ == 0x64) {
    tx_flush(0);
    put_text("OK Warteschlange leer");
  } else if (typ == 0x65) {
    if (n != 2) { put_text("ERR 0x65"); return; }
    int16_t v; memcpy(&v, d, 2);
    if (v > 2500) v = 2500;
    if (v < -2500) v = -2500;
    __disable_irq();
    phase_us = v; phase_req = 1;
    per_min = 0xFFFFFFFFu; per_max = 0; per_n = 0;
    NRF_TIMER1->EVENTS_COMPARE[0] = 0;
    NRF_TIMER1->INTENSET = TIMER_INTENSET_COMPARE0_Msk;
    __enable_irq();
    snprintf(b, sizeof b, "OK PH%d", v); put_text(b);
  }
}

static char cmd[32]; static uint8_t ncmd;
static void handle_cmd(void) {
  char b[200];
  if (cmd[0] == 'C') {
    int ch = 0; for (uint8_t i = 1; i < ncmd && cmd[i] >= '0' && cmd[i] <= '9'; i++) ch = ch * 10 + (cmd[i] - '0');
    if (ch >= 11 && ch <= 26) {
      wait_tx_idle_disable_irq();
      channel = (uint8_t)ch; radio_config(channel);
      __enable_irq();
      snprintf(b, sizeof b, "OK C%d", ch);
    } else snprintf(b, sizeof b, "ERR Kanal 11..26");
    put_text(b);
  } else if (cmd[0] == 'V') put_text(FW_VERSION);
  else if (cmd[0] == 'B') { put_text("Bootloader"); board_delay(50); enter_bootloader(); }
  else if (cmd[0] == 'L' && (cmd[1] == '1' || cmd[1] == '2')) { log_v2 = cmd[1] == '2'; put_text(log_v2 ? "OK L2" : "OK L1"); }
  else if (cmd[0] == 'D') {
    snprintf(b, sizeof b, "D h=%lu per=%lu..%lu n=%lu sfd=%u (%u..%u) cca=%u (%u..%u) tx=%lu/%lu spaet=%lu belegt=%lu frei=%u P=%d",
             (unsigned long)hslot_main(), (unsigned long)(per_n ? per_min : 0), (unsigned long)per_max, (unsigned long)per_n,
             sfd_off, sfd_min == 0xFFFF ? 0 : sfd_min, sfd_max, sfd_cca_last, sfd_cca_min == 0xFFFF ? 0 : sfd_cca_min,
             sfd_cca_max, (unsigned long)n_tx, (unsigned long)n_tx_cca, (unsigned long)n_late, (unsigned long)n_busy,
             tx_enabled, tx_dbm);
    put_text(b);
    snprintf(b, sizeof b, "D rx=%lu txs=%u ch=%u end=%lu rssi=%d belegt=%lu wd=%lu/%lu/%lu neu=%lu ok=%lu crc=%lu ovf=%lu hf=%lu",
             (unsigned long)(NRF_RADIO->STATE & RADIO_STATE_STATE_Msk), tx_state, channel,
             (unsigned long)(board_millis() - last_end_ms), wd_rssi_max, (unsigned long)wd_busy_n,
             (unsigned long)n_wd_state, (unsigned long)n_wd_still, (unsigned long)n_wd_long, (unsigned long)n_resume,
             (unsigned long)n_ok, (unsigned long)n_crc, (unsigned long)n_ovf,
             (unsigned long)(NRF_CLOCK->HFCLKSTAT & CLOCK_HFCLKSTAT_SRC_Msk));
    wd_rssi_max = -128;
    put_text(b);
  }
  else if (cmd[0] == 'X' && (cmd[1] == '1' || cmd[1] == '2')) {   /* Testhilfe RX-Waechter, sendet nie */
    wait_tx_idle_disable_irq();
    if (cmd[1] == '1') { NRF_RADIO->SHORTS = 0; radio_wait_disabled(); }       /* Funk aus, ohne Neustart */
    else NRF_RADIO->FREQUENCY = NRF_RADIO->FREQUENCY + 3;                       /* taub: 3 MHz daneben */
    __enable_irq();
    put_text(cmd[1] == '1' ? "OK X1 Funk aus" : "OK X2 verstimmt");
  }
  else if (cmd[0] == 'S') { /* Status folgt im naechsten Takt */ }
}

static void timers_init(void) {
  NRF_TIMER0->MODE = 0; NRF_TIMER0->BITMODE = 3; NRF_TIMER0->PRESCALER = 4;  /* 1 MHz, 32 Bit, freilaufend */
  NRF_TIMER2->MODE = TIMER_MODE_MODE_LowPowerCounter; NRF_TIMER2->BITMODE = 3;  /* zaehlt Slotgrenzen */
  NRF_TIMER1->MODE = 0; NRF_TIMER1->BITMODE = 3; NRF_TIMER1->PRESCALER = 4;  /* Slot-Takt */
  set_period(SLOT_US);
  NRF_TIMER1->SHORTS = TIMER_SHORTS_COMPARE0_CLEAR_Msk;
  NRF_TIMER1->INTENSET = TIMER_INTENSET_COMPARE2_Msk;
  /* PPI 26 (fest): RADIO ADDRESS -> TIMER0 CAPTURE[1]; Fork -> TIMER1 CAPTURE[1] */
  NRF_PPI->FORK[26].TEP = (uint32_t)&NRF_TIMER1->TASKS_CAPTURE[1];
  /* PPI 0: RADIO ADDRESS -> TIMER2 CAPTURE[1] (hslot beim SFD) */
  NRF_PPI->CH[0].EEP = (uint32_t)&NRF_RADIO->EVENTS_ADDRESS;
  NRF_PPI->CH[0].TEP = (uint32_t)&NRF_TIMER2->TASKS_CAPTURE[1];
  /* PPI 1: Slotgrenze -> TIMER2 COUNT; Fork -> TIMER0 CAPTURE[3] */
  NRF_PPI->CH[1].EEP = (uint32_t)&NRF_TIMER1->EVENTS_COMPARE[0];
  NRF_PPI->CH[1].TEP = (uint32_t)&NRF_TIMER2->TASKS_COUNT;
  NRF_PPI->FORK[1].TEP = (uint32_t)&NRF_TIMER0->TASKS_CAPTURE[3];
  /* PPI 2: Slotgrenze -> RADIO TXEN (nur scharf, wenn eingeplant); Fork -> Gruppe 0 aus */
  NRF_PPI->CH[2].EEP = (uint32_t)&NRF_TIMER1->EVENTS_COMPARE[0];
  NRF_PPI->CH[2].TEP = (uint32_t)&NRF_RADIO->TASKS_TXEN;
  NRF_PPI->FORK[2].TEP = (uint32_t)&NRF_PPI->TASKS_CHG[0].DIS;
  /* PPI 3: CCA-Start vor der Grenze -> RADIO RXEN (CCA-Shorts); Fork -> Gruppe 0 aus */
  NRF_PPI->CH[3].EEP = (uint32_t)&NRF_TIMER1->EVENTS_COMPARE[3];
  NRF_PPI->CH[3].TEP = (uint32_t)&NRF_RADIO->TASKS_RXEN;
  NRF_PPI->FORK[3].TEP = (uint32_t)&NRF_PPI->TASKS_CHG[0].DIS;
  NRF_PPI->CHG[0] = (1u << 2) | (1u << 3);
  NRF_PPI->CHENCLR = (1u << 2) | (1u << 3);
  NRF_PPI->CHENSET = (1u << 26) | (1u << 0) | (1u << 1);
  NVIC_SetPriority(TIMER1_IRQn, 0);
  NVIC_EnableIRQ(TIMER1_IRQn);
  NRF_TIMER0->TASKS_CLEAR = 1; NRF_TIMER1->TASKS_CLEAR = 1; NRF_TIMER2->TASKS_CLEAR = 1;
  NRF_TIMER2->TASKS_START = 1;
  NRF_TIMER0->TASKS_START = 1;
  NRF_TIMER1->TASKS_START = 1;
}

int main(void) {
  SCB->VTOR = APP_START;                                         /* eigene Vektoren statt MBR/SoftDevice-Weiterleitung */
  board_init();
  NRF_CLOCK->EVENTS_HFCLKSTARTED = 0; NRF_CLOCK->TASKS_HFCLKSTART = 1;
  while (!NRF_CLOCK->EVENTS_HFCLKSTARTED) {}
  tx_enabled = 0;                                                /* nach jedem Start gesperrt */
  timers_init();
  tud_init(BOARD_TUD_RHPORT);
  if (board_init_after_tusb) board_init_after_tusb();
  __disable_irq(); radio_config(channel); __enable_irq();
  uint32_t next_stat = 0, blink = 0, bin_t0 = 0;
  uint8_t bin[2 + 250]; uint16_t nbin = 0; uint8_t in_bin = 0;
  while (1) {
    tud_task();
    if (!(NRF_CLOCK->HFCLKSTAT & CLOCK_HFCLKSTAT_SRC_Msk)) { NRF_CLOCK->TASKS_HFCLKSTART = 1; }
    if (usb_gone || (!tud_cdc_connected() && (tx_enabled || log_v2))) {   /* USB getrennt / DTR weg: sperren, V1 */
      usb_gone = 0;
      tx_lock();
      log_v2 = 0;
      in_bin = 0; ncmd = 0;
    }
    while (ring_r != ring_w) {
      volatile rec_t *r = &ring[ring_r % RING];
      uint8_t h[9]; uint8_t p[127]; uint8_t n = r->len;
      for (uint8_t i = 0; i < n; i++) p[i] = r->psdu[i];
      if (log_v2) {
        uint32_t hs = r->hslot; uint16_t su = r->slot_us;
        memcpy(h, &hs, 4); memcpy(h + 4, &su, 2); h[6] = (uint8_t)r->rssi; h[7] = r->crc_ok; h[8] = r->ch;
        ring_r++;
        put_rec(0x5D, h, 9, p, n);
      } else {
        uint32_t t = r->t;
        memcpy(h, &t, 4); h[4] = (uint8_t)r->rssi; h[5] = r->crc_ok; h[6] = r->ch;
        ring_r++;
        put_rec(0x5A, h, 7, p, n);
      }
      blink = board_millis();
    }
    for (int i = 0; i < TXQ; i++) {                            /* Sendeergebnisse melden */
      if (txq[i].state != Q_DONE) continue;
      if (tud_cdc_connected()) {
        if (tud_cdc_write_available() < 9) break;
        put_result(txq[i].id, txq[i].result, txq[i].hslot);
      }
      txq[i].state = Q_FREE;
    }
    tud_cdc_write_flush();
    uint32_t now = board_millis();
    if (in_bin && now - bin_t0 > 200) in_bin = 0;              /* unvollstaendiger Datensatz: verwerfen */
    while (tud_cdc_available()) {
      uint8_t c = (uint8_t)tud_cdc_read_char();
      if (in_bin) {
        bin[nbin++] = c;
        if (nbin == 2 && bin[1] > 250) { in_bin = 0; continue; }
        if (nbin >= 2 && nbin == 2u + bin[1]) { in_bin = 0; handle_bin(bin[0], bin + 2, bin[1]); }
      } else if (c == 0xA5) { in_bin = 1; nbin = 0; bin_t0 = now; ncmd = 0; }
      else if (c == '\n' || c == '\r') { if (ncmd) { cmd[ncmd] = 0; handle_cmd(); } ncmd = 0; }
      else if (ncmd < sizeof cmd - 1) cmd[ncmd++] = (char)c;
    }
    rx_watchdog(now);
    board_led_write(now - blink < 30);
    if ((int32_t)(now - next_stat) >= 0) {
      next_stat = now + 1000;
      NRF_TIMER0->TASKS_CAPTURE[2] = 1;
      uint32_t t = NRF_TIMER0->CC[2];
      if (log_v2) {
        uint8_t s[26]; uint32_t v[5] = { t, hslot_main(), n_ok, n_crc, n_ovf };
        uint8_t q = 0; for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND || txq[i].state == Q_ACTIVE) q++;
        uint16_t so = sfd_off;
        memcpy(s, v, 20); s[20] = channel; s[21] = tx_enabled; s[22] = q; s[23] = (uint8_t)tx_dbm; memcpy(s + 24, &so, 2);
        put_rec(0x5F, s, 26, NULL, 0);
      } else {
        uint8_t s[17]; uint32_t v[4] = { t, n_ok, n_crc, n_ovf };
        memcpy(s, v, 16); s[16] = channel;
        put_rec(0x5C, s, 17, NULL, 0);
      }
    }
  }
}
