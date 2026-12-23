/* Pharos-Funkstick fuer Silicon Labs EFR32MG24 (SONOFF Dongle Max / Dongle-M).
 *
 * Gleiches Host-Protokoll wie firmware/pharos-radio (PROTOCOL.md, Version 2), ueber UART 115200 Bd. Dazwischen sitzt
 * der ESP32 des Sticks und reicht die Bytes durch. Funk ueber RAIL (Bibliothek von Silicon Labs, Zlib-Lizenz).
 *
 * nRF52840                         ->  EFR32MG24
 *   TIMER1/2 Slot-Takt 5 ms          RAIL-Zeit (us, 32 Bit, auf 64 erweitert): hslot = (t - t_base) / 5000
 *   RADIO RX mit END-Interrupt       RAIL-Empfang, Zeitstempel am Ende des SFD
 *   PPI TXEN an der Slotgrenze       RAIL_StartScheduledTx, absolute Zeit
 *   USB-DTR weg -> Senden sperren    30 s ohne Byte vom Host -> Senden sperren (UART hat kein DTR)
 *
 * Sicherheit wie bei den anderen Sticks: Senden nach jedem Start gesperrt (0x60 "PHTX" 1), nur Eingeplantes wird
 * gesendet, offene Fremd-Beacons mit Sonderkommando / Reset aller Knoten / PV aus werden verworfen.
 * Rueckweg: "B" startet den Gecko-Bootloader; nach drei Abstuerzen in Folge startet er von selbst. */
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include "em_device.h"
#include "em_chip.h"
#include "em_cmu.h"
#include "em_emu.h"
#include "em_eusart.h"
#include "em_gpio.h"
#include "em_wdog.h"
#include "rail.h"
#include "rail_ieee802154.h"
#include "pa_conversions_efr32.h"
#include "board.h"

#define FW_VERSION   "pharos-radio 0.5.1 Leuchtfeuer EFR32MG24 (Senden gesperrt bis Freigabe)"
#define SLOT_US      5000u
#define SFD_US       180u                  /* Ende des SFD nach der Slotgrenze, wie altes Gateway und andere Sticks */
#define SHR_US       160u                  /* Praeambel 4 Byte + SFD 1 Byte bei 250 kbit/s */
#define TX_POST_US   600u                  /* so lange vor dem Rahmenbeginn uebergeben (Empfangsluecke) */
#define TX_MIN_US    250u                  /* weniger Vorlauf reicht dem Funk nicht sicher */
#define CCA_DBM      (-75)
#define TXQ          32
#define PSDU_MAX     125
#define HOST_IDLE_MS 30000u

void *_sbrk(int incr) {                                       /* nur fuer snprintf; kein malloc im Betrieb */
  static uint8_t heap[2048] __attribute__((aligned(8)));
  static uint32_t used;
  if (incr < 0 || used + (uint32_t)incr > sizeof heap) return (void *)-1;
  void *p = heap + used;
  used += (uint32_t)incr;
  return p;
}

/* ---------------------------------------------------------------- Neustart, Bootloader, Absturz */
extern volatile uint32_t __reset_cause__;
static void enter_bootloader(void) {                          /* Grund 0x0202 "bootload", Kennung 0xF00F am RAM-Anfang */
  __disable_irq();
  __reset_cause__ = 0xF00F0202u;
  __DSB();
  NVIC_SystemReset();
}
/* Zaehler der Abstuerze im Backup-RAM (uebersteht den Neustart) */
#define CRASH_MAGIC 0x50480000u
static uint32_t boot_cause;
static uint32_t crashes(void) { uint32_t v = BURAM->RET[0].REG; return (v & 0xFFFF0000u) == CRASH_MAGIC ? v & 0xFFFFu : 0; }
static void crashes_set(uint32_t n) { BURAM->RET[0].REG = CRASH_MAGIC | (n & 0xFFFFu); }
/* Fundstelle fuer die Meldung nach dem Neustart: RET[1] Grund, RET[2] Adresse, RET[3] Fehlerregister, RET[4] Schritt */
static void crash(uint32_t why, uint32_t where) {
  __disable_irq();
  BURAM->RET[1].REG = why; BURAM->RET[2].REG = where; BURAM->RET[3].REG = SCB->CFSR;
  crashes_set(crashes() + 1);
  __DSB();
  NVIC_SystemReset();
}
#define PASS(n) (BURAM->RET[4].REG = (n))
__attribute__((used)) static void fault(const uint32_t *frame) { crash(SCB->ICSR & SCB_ICSR_VECTACTIVE_Msk, frame[6]); }
__attribute__((naked)) void HardFault_Handler(void) {
  __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n b fault\n");
}
void SMU_SECURE_IRQHandler(void) { crash(0x100, SMU->PPUFS); }
void RAILCb_AssertFailed(RAIL_Handle_t h, uint32_t code) { (void)h; crash(0x1000 + code, (uint32_t)__builtin_return_address(0)); }

/* ---------------------------------------------------------------- Zeit */
static uint32_t t_last, t_hi;
static uint64_t t_base;
static uint64_t now64(void) {                                 /* mindestens einmal je Sekunde gerufen (Status) */
  uint32_t t = RAIL_GetTime();
  if (t < t_last) t_hi++;
  t_last = t;
  return ((uint64_t)t_hi << 32) | t;
}
static uint64_t ext64(uint32_t t) { uint64_t n = now64(); return n + (int64_t)(int32_t)(t - (uint32_t)n); }
static uint32_t hslot_of(uint64_t t) { return (uint32_t)((t - t_base) / SLOT_US); }
static uint32_t hslot_now(void) { return hslot_of(now64()); }
static uint64_t slot_start(uint32_t hs) {                     /* hs liegt nahe bei jetzt; Differenz mit Vorzeichen */
  uint64_t n = now64();
  uint64_t slot = (n - t_base) / SLOT_US;
  return t_base + (slot + (int64_t)(int32_t)(hs - (uint32_t)slot)) * SLOT_US;
}
static uint32_t millis(void) { return (uint32_t)(now64() / 1000u); }

/* ---------------------------------------------------------------- UART (Host) */
static uint8_t txring[8192]; static uint16_t txw, txr;
static volatile uint8_t rxring[4096]; static volatile uint16_t rxw, rxr;
static volatile uint32_t n_uart_lost;
void EUSART1_RX_IRQHandler(void) {
  while (EUSART1->STATUS & EUSART_STATUS_RXFL) {
    uint8_t c = (uint8_t)EUSART1->RXDATA;
    uint16_t w = (uint16_t)((rxw + 1) % sizeof rxring);
    if (w == rxr) n_uart_lost++; else { rxring[rxw] = c; rxw = w; }
  }
  if (EUSART1->IF & EUSART_IF_RXOF) n_uart_lost++;
  EUSART1->IF_CLR = EUSART_IF_RXFL | EUSART_IF_RXOF;
}
static void uart_pump(void) {
  while (txr != txw && (EUSART1->STATUS & EUSART_STATUS_TXFL)) {
    EUSART1->TXDATA = txring[txr];
    txr = (uint16_t)((txr + 1) % sizeof txring);
  }
}
static uint16_t tx_free(void) { return (uint16_t)((txr + sizeof txring - txw - 1) % sizeof txring); }
static void put_bytes(const uint8_t *p, uint16_t n) {
  for (uint16_t i = 0; i < n; i++) { txring[txw] = p[i]; txw = (uint16_t)((txw + 1) % sizeof txring); }
}
static void put_rec(uint8_t typ, const uint8_t *a, uint8_t na, const uint8_t *b, uint8_t nb) {
  if (tx_free() < (uint16_t)(3 + na + nb)) return;            /* Host zu langsam: verwerfen statt blockieren */
  uint8_t h[3] = { 0xA5, typ, (uint8_t)(na + nb) };
  put_bytes(h, 3); if (na) put_bytes(a, na); if (nb) put_bytes(b, nb);
}
static void put_text(const char *s) { put_rec(0x5B, (const uint8_t *)s, (uint8_t)strlen(s), NULL, 0); }
static void put_result(uint8_t id, uint8_t res, uint32_t hs) {
  uint8_t b[6] = { id, res }; memcpy(b + 2, &hs, 4); put_rec(0x5E, b, 6, NULL, 0);
}

/* ---------------------------------------------------------------- Funk */
static RAIL_Handle_t rail;
static uint8_t channel = 22;
static int8_t tx_dbm;
static uint32_t n_ok, n_crc, n_tx, n_late, n_busy, n_abort, n_rx_restart;
static volatile uint32_t n_ovf;
static volatile uint8_t ev_tx, ev_cal;                        /* ev_tx: 1 gesendet, 2 nicht gesendet */
static volatile uint32_t ev_tx_bits;
static uint32_t rail_err;                                     /* welcher Schritt der Einrichtung scheiterte */
static uint32_t rxfifo[2048 / 4], txfifo[256 / 4];

static void on_rail(RAIL_Handle_t h, RAIL_Events_t ev) {
  if (ev & RAIL_EVENT_RX_PACKET_RECEIVED) (void)RAIL_HoldRxPacket(h);
  if (ev & RAIL_EVENT_RX_FIFO_OVERFLOW) n_ovf++;
  if (ev & RAIL_EVENT_TX_PACKET_SENT) ev_tx = 1;
  if (ev & (RAIL_EVENT_TX_ABORTED | RAIL_EVENT_TX_BLOCKED | RAIL_EVENT_TX_UNDERFLOW | RAIL_EVENT_TX_SCHEDULED_TX_MISSED)) {
    ev_tx_bits = (uint32_t)(ev >> RAIL_EVENT_TX_PACKET_SENT_SHIFT);
    ev_tx = 2;
  }
  if (ev & RAIL_EVENT_CAL_NEEDED) ev_cal = 1;
}
RAIL_Status_t RAILCb_SetupRxFifo(RAIL_Handle_t h) {
  uint16_t size = sizeof rxfifo;
  return RAIL_SetRxFifo(h, (uint8_t *)rxfifo, &size);
}

/* RAIL verlangt diese beiden fuer die Mitschnitt-Schnittstelle PTI, die hier nicht eingerichtet wird. */
uint32_t sl_gpio_set_pin(const void *gpio) { (void)gpio; return 0; }
uint32_t sl_gpio_clear_pin(const void *gpio) { (void)gpio; return 0; }

static void rx_start(void) { (void)RAIL_StartRx(rail, channel, NULL); }
static void set_power(int8_t dbm) {
  if (dbm > BOARD_TX_DBM_MAX) dbm = BOARD_TX_DBM_MAX;
  if (RAIL_SetTxPowerDbm(rail, (RAIL_TxPower_t)(dbm * 10)) == RAIL_STATUS_NO_ERROR) tx_dbm = dbm;
}
#define STEP(n, call) do { PASS(100 + (n)); if (!rail_err && (call) != RAIL_STATUS_NO_ERROR) rail_err = (n); } while (0)
static void rf_init(void) {
  static RAIL_Config_t cfg = { .eventsCallback = on_rail };
  static const RAIL_DataConfig_t data = { .txSource = TX_PACKET_DATA, .rxSource = RX_PACKET_DATA,
                                          .txMethod = PACKET_MODE, .rxMethod = PACKET_MODE };
  static const RAIL_IEEE802154_Config_t ieee = {
    .addresses = NULL,
    .ackConfig = { .enable = false, .ackTimeout = 672,
                   .rxTransitions = { RAIL_RF_STATE_RX, RAIL_RF_STATE_RX }, .txTransitions = { RAIL_RF_STATE_RX, RAIL_RF_STATE_RX } },
    .timings = { .idleToRx = 100, .txToRx = 100, .idleToTx = 100, .rxToTx = 192, .rxSearchTimeout = 0, .txToRxSearchTimeout = 0, .txToTx = 0 },
    .framesMask = RAIL_IEEE802154_ACCEPT_STANDARD_FRAMES, .promiscuousMode = true, .isPanCoordinator = false,
    .defaultFramePendingInOutgoingAcks = false };
  static const RAIL_StateTransitions_t to_rx = { RAIL_RF_STATE_RX, RAIL_RF_STATE_RX };
  static const RAIL_TxPowerConfig_t pa = { .mode = RAIL_TX_POWER_MODE_2P4GIG_HIGHEST, .voltage = BOARD_PA_MV, .rampTime = 10 };
  PASS(101);
  rail = RAIL_Init(&cfg, NULL);
  if (rail == NULL) { rail_err = 1; return; }
  STEP(2, RAIL_ConfigData(rail, &data));
  STEP(3, RAIL_ConfigCal(rail, RAIL_CAL_ALL));
  STEP(4, RAIL_IEEE802154_Config2p4GHzRadio(rail));
  STEP(5, RAIL_IEEE802154_Init(rail, &ieee));
  STEP(6, RAIL_ConfigEvents(rail, RAIL_EVENTS_ALL,
                            RAIL_EVENT_RX_PACKET_RECEIVED | RAIL_EVENT_RX_FIFO_OVERFLOW | RAIL_EVENT_TX_PACKET_SENT
                            | RAIL_EVENT_TX_ABORTED | RAIL_EVENT_TX_BLOCKED | RAIL_EVENT_TX_UNDERFLOW
                            | RAIL_EVENT_TX_SCHEDULED_TX_MISSED | RAIL_EVENT_CAL_NEEDED));
  STEP(7, RAIL_ConfigRxOptions(rail, RAIL_RX_OPTIONS_ALL, RAIL_RX_OPTION_STORE_CRC | RAIL_RX_OPTION_IGNORE_CRC_ERRORS));
  STEP(8, RAIL_SetRxTransitions(rail, &to_rx));
  STEP(9, RAIL_SetTxTransitions(rail, &to_rx));
  STEP(10, RAIL_InitTxPowerCurvesAlt(&RAIL_TxPowerCurvesVbat));
  STEP(11, RAIL_ConfigTxPower(rail, &pa));
  if (RAIL_SetTxFifo(rail, (uint8_t *)txfifo, 0, sizeof txfifo) != sizeof txfifo && !rail_err) rail_err = 12;
  set_power(0);
  t_base = now64();
  STEP(13, RAIL_StartRx(rail, channel, NULL));
}
static int8_t rf_rssi(void) {
  int16_t r = RAIL_GetRssi(rail, false);
  return r == RAIL_RSSI_INVALID ? -128 : (int8_t)(r / 4);
}

/* ---------------------------------------------------------------- Senden */
enum { Q_FREE = 0, Q_PEND, Q_ACTIVE, Q_DONE };
typedef struct { uint32_t hslot, seq; uint8_t state, id, flags, len, result; uint8_t psdu[PSDU_MAX]; } txe_t;
static txe_t txq[TXQ];
static uint32_t txq_seq, tx_given;
static uint8_t tx_enabled, log_v2, rx_quiet;
static int8_t tx_cur = -1;
static uint16_t sfd_off = SFD_US, sfd_min = 0xFFFF, sfd_max;  /* gemessen am eigenen Rahmen (RAIL, Ende SFD) */

static int frame_unsafe(const uint8_t *p, uint8_t n) {        /* wie firmware/pharos-radio */
  if (n < 3) return 0;
  uint16_t fc = (uint16_t)(p[0] | p[1] << 8);
  int dm = (fc >> 10) & 3, sm = (fc >> 14) & 3;
  if (dm == 1 || sm == 1) return 1;
  int o = 3;
  if (dm) o += 2 + (dm == 3 ? 8 : 2);
  if (sm) { if (!((fc & 0x40) && dm)) o += 2; o += (sm == 3 ? 8 : 2); }
  if (o > n) return 1;
  if (fc & 0x08) return 0;
  const uint8_t *b = p + o; int m = n - o;
  if (m < 2 || b[0] != 0x00 || b[1] != 0x03) return 0;
  if (m < 0x21) return 1;
  if (b[0x1C] | b[0x1D] | b[0x1E] | b[0x1F]) return 1;
  if (b[0x20] & 0x20) return 1;
  if (!(b[0x14] & 0x10)) return 1;
  return 0;
}

static void tx_flush(void) {
  if (tx_cur >= 0) { RAIL_Idle(rail, RAIL_IDLE_ABORT, true); ev_tx = 0; rx_start(); }
  for (int i = 0; i < TXQ; i++)
    if (txq[i].state == Q_PEND || txq[i].state == Q_ACTIVE) { txq[i].result = 3; txq[i].state = Q_DONE; }
  tx_cur = -1;
}

static void tx_poll(void) {
  if (tx_cur >= 0) {                                          /* laufendes Senden fertig? */
    txe_t *e = &txq[tx_cur];
    uint8_t ev = ev_tx;
    if (!ev && (uint32_t)(RAIL_GetTime() - tx_given) > 20000u) {   /* keine Meldung vom Funk: nicht haengen bleiben */
      RAIL_Idle(rail, RAIL_IDLE_ABORT, true); ev = 2;
    }
    if (!ev) return;
    if (ev == 1) {
      RAIL_TxPacketDetails_t d = { .timeSent = { .totalPacketBytes = (uint16_t)(e->len + 3), .timePosition = RAIL_PACKET_TIME_DEFAULT } };
      e->result = 0; n_tx++;
      if (RAIL_GetTxPacketDetailsAlt(rail, false, &d.timeSent.packetTime) == RAIL_STATUS_NO_ERROR
          && RAIL_GetTxTimeSyncWordEnd(rail, d.timeSent.totalPacketBytes, &d.timeSent.packetTime) == RAIL_STATUS_NO_ERROR) {
        uint16_t s = (uint16_t)(d.timeSent.packetTime - (uint32_t)slot_start(e->hslot));
        sfd_off = s; if (s < sfd_min) sfd_min = s; if (s > sfd_max) sfd_max = s;
      }
    } else { e->result = 1; n_abort++; }
    ev_tx = 0; e->state = Q_DONE; tx_cur = -1;
    if (ev == 2) rx_start();
    return;
  }
  int any = 0;
  for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND) { any = 1; break; }
  if (!any) return;
  uint64_t now = now64(); uint32_t cur = hslot_of(now);
  int best = -1;
  for (int i = 0; i < TXQ; i++) {
    if (txq[i].state != Q_PEND) continue;
    if ((int32_t)(txq[i].hslot - cur) <= 0) { txq[i].result = 1; txq[i].state = Q_DONE; n_late++; continue; }
    if (txq[i].hslot == cur + 1 && (best < 0 || (int32_t)(txq[i].seq - txq[best].seq) < 0)) best = i;
  }
  if (best < 0) return;
  txe_t *e = &txq[best];
  uint64_t start = slot_start(e->hslot) + SFD_US - SHR_US;    /* Beginn der Praeambel */
  int64_t left = (int64_t)(start - now);
  if (left > (int64_t)TX_POST_US) return;                     /* bis kurz vorher empfangen */
  if (left < (int64_t)TX_MIN_US) { e->result = 1; e->state = Q_DONE; n_late++; return; }
  if (!tx_enabled) { e->result = 3; e->state = Q_DONE; return; }
  if ((e->flags & 1) && rf_rssi() >= CCA_DBM) { e->result = 2; e->state = Q_DONE; n_busy++; return; }
  uint8_t phr = (uint8_t)(e->len + 2);
  /* Empfang anhalten: sonst verschiebt oder verwirft ein gerade ankommender Rahmen das Senden */
  RAIL_Idle(rail, RAIL_IDLE_ABORT, true);
  ev_tx = 0;
  RAIL_WriteTxFifo(rail, &phr, 1, true);
  RAIL_WriteTxFifo(rail, e->psdu, e->len, false);
  RAIL_ScheduleTxConfig_t when = { .when = (RAIL_Time_t)start, .mode = RAIL_TIME_ABSOLUTE,
                                   .txDuringRx = RAIL_SCHEDULED_TX_DURING_RX_ABORT_TX };
  e->state = Q_ACTIVE; tx_cur = (int8_t)best; tx_given = RAIL_GetTime();
  if (RAIL_StartScheduledTx(rail, channel, RAIL_TX_OPTIONS_DEFAULT, &when, NULL) != RAIL_STATUS_NO_ERROR) {
    e->result = 1; e->state = Q_DONE; tx_cur = -1; n_abort++; rx_start();
  }
}

/* ---------------------------------------------------------------- Empfang */
static void rx_poll(void) {
  for (int k = 0; k < 8; k++) {
    RAIL_RxPacketInfo_t info;
    RAIL_RxPacketHandle_t p = RAIL_GetRxPacketInfo(rail, RAIL_RX_PACKET_HANDLE_OLDEST_COMPLETE, &info);
    if (p == RAIL_RX_PACKET_HANDLE_INVALID) return;
    RAIL_RxPacketDetails_t d;
    memset(&d, 0, sizeof d);
    d.timeReceived.timePosition = RAIL_PACKET_TIME_AT_SYNC_END;
    d.timeReceived.totalPacketBytes = info.packetBytes;
    uint8_t f[130];
    int good = info.packetBytes >= 3 && info.packetBytes <= 128
               && (info.packetStatus == RAIL_RX_PACKET_READY_SUCCESS || info.packetStatus == RAIL_RX_PACKET_READY_CRC_ERROR)
               && RAIL_GetRxPacketDetailsAlt(rail, p, &d) == RAIL_STATUS_NO_ERROR
               && RAIL_GetRxTimeSyncWordEndAlt(rail, &d) == RAIL_STATUS_NO_ERROR;
    if (good) RAIL_CopyRxPacket(f, &info);
    RAIL_ReleaseRxPacket(rail, p);
    if (!good) continue;
    uint8_t n = (uint8_t)(info.packetBytes - 1);              /* f[0] = PHR; danach PSDU inkl. FCS */
    uint8_t ok = info.packetStatus == RAIL_RX_PACKET_READY_SUCCESS;
    if (ok) n_ok++; else n_crc++;
    if (rx_quiet) continue;
    uint64_t t = ext64(d.timeReceived.packetTime);
    uint8_t h[9];
    if (log_v2) {
      uint32_t hs = hslot_of(t); uint16_t us = (uint16_t)((t - t_base) % SLOT_US);
      memcpy(h, &hs, 4); memcpy(h + 4, &us, 2); h[6] = (uint8_t)d.rssi; h[7] = ok; h[8] = (uint8_t)d.channel;
      put_rec(0x5D, h, 9, f + 1, n);
    } else {
      uint32_t us = (uint32_t)t;
      memcpy(h, &us, 4); h[4] = (uint8_t)d.rssi; h[5] = ok; h[6] = (uint8_t)d.channel;
      put_rec(0x5A, h, 7, f + 1, n);
    }
  }
}

/* ---------------------------------------------------------------- Befehle */
static void handle_bin(uint8_t typ, const uint8_t *d, uint8_t n) {
  char b[64];
  if (typ == 0x60) {
    if (n == 5 && memcmp(d, "PHTX", 4) == 0 && d[4] <= 1) {
      if (d[4]) { tx_enabled = 1; put_text("OK TX frei"); } else { tx_enabled = 0; tx_flush(); put_text("OK TX gesperrt"); }
    } else put_text("ERR 0x60 ohne Kennung");
  } else if (typ == 0x61) {
    if (n < 6) { put_text("ERR 0x61 zu kurz"); return; }
    uint32_t hs; memcpy(&hs, d, 4);
    uint8_t id = d[4], fl = d[5], len = (uint8_t)(n - 6);
    if (!tx_enabled) { put_result(id, 5, hs); return; }
    if (len < 1 || len > PSDU_MAX || frame_unsafe(d + 6, len)) { put_result(id, 3, hs); return; }
    if ((int32_t)(hs - (hslot_now() + 1)) <= 0) { put_result(id, 1, hs); return; }
    int f = -1;
    for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_FREE) { f = i; break; }
    if (f < 0) { put_result(id, 4, hs); return; }
    txe_t *e = &txq[f];
    e->hslot = hs; e->id = id; e->flags = fl; e->len = len; e->result = 0; e->seq = txq_seq++;
    memcpy(e->psdu, d + 6, len);
    e->state = Q_PEND;
  } else if (typ == 0x62) {
    if (n != 4) { put_text("ERR 0x62"); return; }
    uint32_t v; memcpy(&v, d, 4);
    tx_flush();
    uint64_t now = now64();
    t_base = now - (uint64_t)v * SLOT_US - ((now - t_base) % SLOT_US);   /* Phase bleibt; Rechnung modulo 2^64 */
    snprintf(b, sizeof b, "OK H%lu", (unsigned long)v); put_text(b);
  } else if (typ == 0x63) {
    if (n != 1) { put_text("ERR 0x63"); return; }
    set_power((int8_t)d[0]);
    snprintf(b, sizeof b, "OK P%d", tx_dbm); put_text(b);
  } else if (typ == 0x64) {
    tx_flush(); put_text("OK Warteschlange leer");
  } else if (typ == 0x65) {
    if (n != 2) { put_text("ERR 0x65"); return; }
    int16_t v; memcpy(&v, d, 2);
    if (v > 2500) v = 2500;
    if (v < -2500) v = -2500;
    t_base += (uint64_t)(int64_t)v;
    snprintf(b, sizeof b, "OK PH%d", v); put_text(b);
  }
}

static char cmd[32]; static uint8_t ncmd;
static void handle_cmd(void) {
  char b[200];
  if (cmd[0] == 'C') {
    int ch = 0; for (uint8_t i = 1; i < ncmd && cmd[i] >= '0' && cmd[i] <= '9'; i++) ch = ch * 10 + (cmd[i] - '0');
    if (ch >= 11 && ch <= 26) {
      if (ch != channel) { tx_flush(); RAIL_Idle(rail, RAIL_IDLE_ABORT, true); channel = (uint8_t)ch; rx_start(); }
      snprintf(b, sizeof b, "OK C%d", ch);
    } else snprintf(b, sizeof b, "ERR Kanal 11..26");
    put_text(b);
  } else if (cmd[0] == 'V') put_text(FW_VERSION);
  else if (cmd[0] == 'B' && ncmd == 1) {
    put_text("OK Bootloader");
    while (txr != txw) uart_pump();
    while (!(EUSART1->STATUS & EUSART_STATUS_TXC)) {}
    crashes_set(0);
    enter_bootloader();
  }
  else if (cmd[0] == 'Q' && (cmd[1] == '0' || cmd[1] == '1')) { rx_quiet = cmd[1] == '1'; put_text(rx_quiet ? "OK Q1" : "OK Q0"); }
  else if (cmd[0] == 'L' && (cmd[1] == '1' || cmd[1] == '2')) { log_v2 = cmd[1] == '2'; put_text(log_v2 ? "OK L2" : "OK L1"); }
  else if (cmd[0] == 'E') {                                   /* Pruefung der Strecke: alle 256 Bytewerte zum Host */
    uint8_t x[128];
    for (int k = 0; k < 2; k++) { for (int i = 0; i < 128; i++) x[i] = (uint8_t)(k * 128 + i); put_rec(0x5B, x, 128, NULL, 0); }
  }
  else if (cmd[0] == 'D') {
    snprintf(b, sizeof b, "D h=%lu sfd=%u (%u..%u) tx=%lu spaet=%lu belegt=%lu abbruch=%lu/%lX frei=%u P=%d",
             (unsigned long)hslot_now(), sfd_off, sfd_min == 0xFFFF ? 0 : sfd_min, sfd_max, (unsigned long)n_tx,
             (unsigned long)n_late, (unsigned long)n_busy, (unsigned long)n_abort, (unsigned long)ev_tx_bits, tx_enabled, tx_dbm);
    put_text(b);
    snprintf(b, sizeof b, "D2 rail=%lu state=%u ch=%u ok=%lu crc=%lu ovf=%lu neu=%lu uart=%lu absturz=%lu/%lX start=%lX",
             (unsigned long)rail_err, (unsigned)RAIL_GetRadioState(rail), channel, (unsigned long)n_ok, (unsigned long)n_crc,
             (unsigned long)n_ovf, (unsigned long)n_rx_restart, (unsigned long)n_uart_lost, (unsigned long)crashes(),
             (unsigned long)BURAM->RET[1].REG, (unsigned long)boot_cause);
    put_text(b);
  } else if (cmd[0] == 'R') {
    snprintf(b, sizeof b, "R rssi=%d", rf_rssi()); put_text(b);
  }
}

/* ---------------------------------------------------------------- Start */
static void board_init(void) {
  CHIP_Init();
  EMU_DCDCInit_TypeDef dcdc = EMU_DCDCINIT_DEFAULT;
  EMU_DCDCInit(&dcdc);
  CMU_HFXOInit_TypeDef xo = CMU_HFXOINIT_DEFAULT;
  xo.ctuneXoAna = BOARD_HFXO_CTUNE; xo.ctuneXiAna = BOARD_HFXO_CTUNE;
  SystemHFXOClockSet(BOARD_HFXO_HZ);
  CMU_HFXOInit(&xo);
  CMU_ClockSelectSet(cmuClock_SYSCLK, cmuSelect_HFXO);
  CMU_ClockSelectSet(cmuClock_EM01GRPACLK, cmuSelect_HFXO);
  CMU_ClockSelectSet(cmuClock_EM01GRPCCLK, cmuSelect_HFXO);
  CMU_ClockSelectSet(cmuClock_WDOG0, cmuSelect_ULFRCO);
  CMU_ClockEnable(cmuClock_BURAM, true);
  CMU_ClockEnable(cmuClock_GPIO, true);
  CMU_ClockEnable(cmuClock_PRS, true);
  CMU_ClockEnable(cmuClock_EUSART1, true);
  CMU_ClockEnable(cmuClock_WDOG0, true);
  GPIO_PinModeSet(BOARD_UART_PORT, BOARD_UART_TX, gpioModePushPull, 1);
  GPIO_PinModeSet(BOARD_UART_PORT, BOARD_UART_RX, gpioModeInputPull, 1);
  EUSART_UartInit_TypeDef u = EUSART_UART_INIT_DEFAULT_HF;
  u.baudrate = BOARD_UART_BAUD;
  EUSART_UartInitHf(EUSART1, &u);
  GPIO->EUSARTROUTE[1].TXROUTE = (uint32_t)BOARD_UART_PORT << _GPIO_EUSART_TXROUTE_PORT_SHIFT | BOARD_UART_TX << _GPIO_EUSART_TXROUTE_PIN_SHIFT;
  GPIO->EUSARTROUTE[1].RXROUTE = (uint32_t)BOARD_UART_PORT << _GPIO_EUSART_RXROUTE_PORT_SHIFT | BOARD_UART_RX << _GPIO_EUSART_RXROUTE_PIN_SHIFT;
  GPIO->EUSARTROUTE[1].ROUTEEN = GPIO_EUSART_ROUTEEN_TXPEN | GPIO_EUSART_ROUTEEN_RXPEN;
  EUSART_IntClear(EUSART1, _EUSART_IF_MASK);
  EUSART_IntEnable(EUSART1, EUSART_IEN_RXFL | EUSART_IEN_RXOF);
  NVIC_SetPriority(EUSART1_RX_IRQn, 3);
  NVIC_EnableIRQ(EUSART1_RX_IRQn);
}

int main(void) {
  board_init();
  boot_cause = EMU->RSTCAUSE;
  EMU->CMD_SET = EMU_CMD_RSTCAUSECLR;
  if (boot_cause & (EMU_RSTCAUSE_WDOG0 | EMU_RSTCAUSE_LOCKUP)) crashes_set(crashes() + 1);
  if (boot_cause & (EMU_RSTCAUSE_POR | EMU_RSTCAUSE_PIN)) crashes_set(0);   /* Strom oder ESP32: kein Absturz */
  if (crashes() >= 3) {
    char b[120];
    crashes_set(0);
    snprintf(b, sizeof b, "ERR Absturz grund=%lX bei=%08lX cfsr=%lX schritt=%lu", (unsigned long)BURAM->RET[1].REG,
             (unsigned long)BURAM->RET[2].REG, (unsigned long)BURAM->RET[3].REG, (unsigned long)BURAM->RET[4].REG);
    put_text(b);
    while (txr != txw) uart_pump();
    while (!(EUSART1->STATUS & EUSART_STATUS_TXC)) {}
    enter_bootloader();
  }
  PASS(1);
  WDOG_Init_TypeDef w = WDOG_INIT_DEFAULT;
  w.perSel = wdogPeriod_4k;                                   /* ~4 s an 1 kHz */
  WDOGn_Init(WDOG0, &w);
  rf_init();
  if (rail_err) { char b[40]; snprintf(b, sizeof b, "ERR Funk Schritt %lu", (unsigned long)rail_err); put_text(b); }
  PASS(200);
  uint32_t next_stat = 0, last_host = millis(), bin_t0 = 0, rx_bad = 0;
  uint8_t bin[2 + 250]; uint16_t nbin = 0; uint8_t in_bin = 0, settled = 0;
  while (1) {
    WDOGn_Feed(WDOG0);
    uint32_t now = millis();
    if (!settled && now > 10000u) { settled = 1; crashes_set(0); }
    while (rxr != rxw) {
      uint8_t c = rxring[rxr];
      rxr = (uint16_t)((rxr + 1) % sizeof rxring);
      last_host = now;
      if (in_bin) {
        bin[nbin++] = c;
        if (nbin == 2 && bin[1] > 250) { in_bin = 0; continue; }
        if (nbin >= 2 && nbin == 2u + bin[1]) { in_bin = 0; handle_bin(bin[0], bin + 2, bin[1]); break; }
      } else if (c == 0xA5) { in_bin = 1; nbin = 0; bin_t0 = now; ncmd = 0; }
      else if (c == '\n' || c == '\r') { if (ncmd) { cmd[ncmd] = 0; handle_cmd(); ncmd = 0; break; } }
      else if (ncmd < sizeof cmd - 1) cmd[ncmd++] = (char)c;
    }
    if (in_bin && now - bin_t0 > 200) in_bin = 0;
    if (tx_enabled && now - last_host > HOST_IDLE_MS) { tx_enabled = 0; tx_flush(); log_v2 = 0; }   /* Host weg */
    tx_poll();
    rx_poll();
    if (ev_cal && tx_cur < 0) { ev_cal = 0; RAIL_Calibrate(rail, NULL, RAIL_CAL_ALL_PENDING); }
    for (int i = 0; i < TXQ; i++) {
      if (txq[i].state != Q_DONE) continue;
      if (tx_free() < 9) break;
      put_result(txq[i].id, txq[i].result, txq[i].hslot);
      txq[i].state = Q_FREE;
    }
    if (tx_cur < 0 && !(RAIL_GetRadioState(rail) & RAIL_RF_STATE_RX)) {   /* Waechter: Empfang muss laufen */
      if (++rx_bad > 200) { rx_bad = 0; n_rx_restart++; rx_start(); }
    } else rx_bad = 0;
    if ((int32_t)(now - next_stat) >= 0) {
      next_stat = now + 1000;
      if (log_v2) {
        uint8_t s[26]; uint32_t v[5] = { (uint32_t)now64(), hslot_now(), n_ok, n_crc, n_ovf };
        uint8_t q = 0; for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND || txq[i].state == Q_ACTIVE) q++;
        memcpy(s, v, 20); s[20] = channel; s[21] = tx_enabled; s[22] = q; s[23] = (uint8_t)tx_dbm; memcpy(s + 24, &sfd_off, 2);
        put_rec(0x5F, s, 26, NULL, 0);
      } else {
        uint8_t s[17]; uint32_t v[4] = { (uint32_t)now64(), n_ok, n_crc, n_ovf };
        memcpy(s, v, 16); s[16] = channel;
        put_rec(0x5C, s, 17, NULL, 0);
      }
    }
    uart_pump();
  }
}
