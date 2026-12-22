/* Pharos-Funkstick fuer TI CC2652P (SONOFF ZBDongle-P). Empfang am echten Stick erprobt (08.12.2026: Gateway-Beacons
 * lueckenlos), Senden auf Kanal 26 gegen den nRF-Stick gemessen (Zeitpunkt, Leistung, Inhalt, Sperren).
 *
 * Gleiches Host-Protokoll wie firmware/pharos-radio (PROTOCOL.md, Version 2), nur ueber UART (CP2102N, 460800 Bd)
 * statt USB-CDC. Pharos (pharos.air) merkt keinen Unterschied. Funk ueber den TI-RF-Treiber
 * (RFCC26X2_multiMode, NoRTOS); die Eigenansteuerung des Entwurfs lief nie stabil.
 *
 * nRF52840                         ->  CC2652P
 *   TIMER1/TIMER2 Slot-Takt 5 ms     RAT (Radio Timer, 4 MHz, RF_getCurrentTime): hslot = (RAT - rat_base) / 20000
 *   RADIO RX mit END-Interrupt       CMD_IEEE_RX im Hintergrund, Datenwarteschlange (RSSI, CRC, Zeitstempel)
 *   PPI TXEN an der Slotgrenze        CMD_IEEE_TX im Vordergrund, Start TRIG_ABSTIME = Slotgrenze + TX_LEAD
 *   CCA (ED, -75 dBm)                 RF_getRssi vor dem Einplanen (zeitlicher Abstand ungeprueft)
 *   USB-DTR weg -> Senden sperren     30 s ohne Byte vom Host -> Senden sperren (UART hat kein DTR)
 *
 * Sicherheit wie 0.4: Senden nach jedem Start gesperrt (0x60 "PHTX" 1), nur Eingeplantes wird gesendet, offene
 * Fremd-Beacons mit Sonderkommando / Reset aller Knoten / PV aus werden verworfen. Sendeleistung begrenzt auf
 * BOARD_TX_DBM_MAX (EU 20 dBm EIRP). CCFG: ROM-Bootloader bleibt an (ccfg_pharos.c).
 *
 * Live-Befunde 08.12.: Empfangseintraege muessen auf 4 Byte ausgerichtet sein (145 Byte liessen den Funkkern nach dem
 * ersten Rahmen verstummen); Funk-Setup wie TI SysConfig CC2652P IEEE 802.15.4 mit externem Bias (biasMode 1, so ist
 * die Platine beschaltet); CCFG (Quarztrimmung, LDO, VDDR) wie im Auslieferungszustand des Sticks; HF-Schalter DIO29 je
 * PA-Typ; Senden mit SFD +180 us gemessen. OFFEN: LED-Pin. */
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <inc/hw_types.h>
#include <inc/hw_memmap.h>
#include <inc/hw_prcm.h>
#include <inc/hw_rfc_rat.h>
#include <inc/hw_rfc_dbell.h>
#include <driverlib/prcm.h>
#include <driverlib/sys_ctrl.h>
#include <driverlib/osc.h>
#include <driverlib/ioc.h>
#include <driverlib/gpio.h>
#include <driverlib/uart.h>
#include <driverlib/aon_rtc.h>
#include <driverlib/cpu.h>
#include <driverlib/rf_mailbox.h>
#include <driverlib/rf_common_cmd.h>
#include <driverlib/rf_ieee_cmd.h>
#include <driverlib/rf_ieee_mailbox.h>
#include <driverlib/rf_data_entry.h>
#include <driverlib/interrupt.h>
#include <rf_patches/rf_patch_cpe_ieee_802_15_4.h>
#include <ti/drivers/rf/RF.h>
#include <ti/drivers/Power.h>
#include <ti/drivers/power/PowerCC26X2.h>
#include <NoRTOS.h>
#include "board.h"

#define FW_VERSION   "pharos-radio 0.5.1 Leuchtfeuer CC2652P (Senden gesperrt bis Freigabe)"
#define RAT_HZ       4000000u
#define SLOT_TICKS   20000u               /* 5 ms */
#define TX_LEAD      (85u * 4u)           /* Trigger 85 us nach der Slotgrenze -> SFD bei +180 us wie altes Gateway/nRF-Stick
                                              (gemessen 08.12. mit nRF als Empfaenger: 40 us gaben SFD +135,2 us,
                                              Streuung 0,3 us, bei 0/5/14/17 dBm gleich) */
#define SFD_CALC_US  180u
#define TX_POST_TICKS (700u * 4u)         /* Sendebefehl 700 us vor der Slotgrenze an den Treiber (Empfangsluecke) */
#define CCA_DBM      (-75)
#define TXQ          32
#define PSDU_MAX     125
#define RXQ_N        8
#define RXE_SIZE     ((8 + 1 + 127 + 1 + 1 + 4 + 3 + 3) & ~3u)   /* 148: jeder Eintrag auf 4 Byte ausgerichtet (145 lieess
                                               ab Eintrag 2 den Funkkern nach dem ersten Rahmen verstummen) */
#define HOST_IDLE_MS 30000u

/* Kleiner fester Heap fuer newlib (snprintf); kein malloc im Betrieb */
void *_sbrk(int incr) {
  static uint8_t heap[2048] __attribute__((aligned(8)));
  static uint32_t used;
  if (incr < 0 || used + (uint32_t)incr > sizeof heap) return (void *)-1;
  void *p = heap + used;
  used += (uint32_t)incr;
  return p;
}

/* ---------------------------------------------------------------- Zeit */
static volatile uint32_t ms_ticks;
/* RAT auf 64 Bit erweitert: der 32-Bit-RAT (4 MHz) laeuft alle 1073,7 s ueber. Der Entwurf rechnete hslot und
 * Millisekunden direkt daraus -> Stick-Uhr sprang alle ~18 min auf 0, der Sekundenstatus blieb danach ganz aus
 * (live 09.12., Status haengt bei hslot 214599). rat64() wird mindestens einmal je Sekunde gelesen (Status). */
static uint32_t rat_last, rat_hi;
static uint64_t rat_base;
static inline uint32_t rat_now(void) { return RF_getCurrentTime(); }   /* RAT 4 MHz (TI-Treiber) */
static uint64_t rat64(void) {
  uint32_t r = rat_now();
  if (r < rat_last) rat_hi++;
  rat_last = r;
  return ((uint64_t)rat_hi << 32) | r;
}
static uint64_t rat_ext(uint32_t r) {                         /* 32-Bit-Zeitstempel (+-9 min um jetzt) erweitern */
  uint64_t n = rat64();
  return n + (int64_t)(int32_t)(r - (uint32_t)n);
}
static inline uint32_t hslot_of(uint64_t rat) { return (uint32_t)((rat - rat_base) / SLOT_TICKS); }
static inline uint32_t hslot_now(void) { return hslot_of(rat64()); }
static inline uint32_t slot_start(uint32_t hs) { return (uint32_t)(rat_base + (uint64_t)hs * SLOT_TICKS); }   /* RAT unten 32 Bit */
/* Millisekunden aus der AON-RTC, nicht aus dem RAT: die Hauptschleife fragt die Zeit dauernd ab, und jeder RAT-Zugriff
 * geht ueber den Bus des Funkkerns, den dessen CPE fuer die Rahmenverarbeitung braucht (live 09.12.: Dauerabfrage ->
 * ~45 % CRC-Fehler bei allen Pegeln, gebremst 37 %). RAT nur noch bei anstehendem Senden und einmal je Sekunde. */
static uint32_t millis(void) {
  uint64_t v = AONRTCCurrent64BitValueGet();                  /* Sekunden.32-Bit-Bruch */
  return (uint32_t)((v >> 32) * 1000u + (((v & 0xFFFFFFFFu) * 1000u) >> 32));
}

/* ---------------------------------------------------------------- UART (Host) */
static uint8_t txring[4096]; static volatile uint16_t txw, txr;
static void uart_pump(void) {
  while (txr != txw && UARTSpaceAvail(UART0_BASE)) { UARTCharPutNonBlocking(UART0_BASE, txring[txr]); txr = (txr + 1) % sizeof txring; }
}
static uint16_t tx_free(void) { return (uint16_t)((txr + sizeof txring - txw - 1) % sizeof txring); }
static void put_bytes(const uint8_t *p, uint16_t n) {
  for (uint16_t i = 0; i < n; i++) { txring[txw] = p[i]; txw = (txw + 1) % sizeof txring; }
}
static void put_rec(uint8_t typ, const uint8_t *a, uint8_t na, const uint8_t *b, uint8_t nb) {
  if (tx_free() < (uint16_t)(3 + na + nb)) return;            /* Host zu langsam: verwerfen statt blockieren */
  uint8_t h[3] = { 0xA5, typ, (uint8_t)(na + nb) };
  put_bytes(h, 3); if (na) put_bytes(a, na); if (nb) put_bytes(b, nb);
}
static void put_text(const char *s) { put_rec(0x5B, (const uint8_t *)s, (uint8_t)strlen(s), NULL, 0); }
static void put_result(uint8_t id, uint8_t res, uint32_t hs) { uint8_t b[6] = { id, res }; memcpy(b + 2, &hs, 4); put_rec(0x5E, b, 6, NULL, 0); }

/* ---------------------------------------------------------------- RF-Kern */
/* Einstellungen wie TI SysConfig "IEEE 802.15.4-2006, 250 kbps, OQPSK, DSSS = 1:8" fuer CC2652P (radioconfig
 * cc2652p_ieee_15_4_pg21, SDK lpf2-8.33): CMD_RADIO_SETUP_PA mit getrennten Listen fuer Standard-PA und 20-dBm-PA.
 * Ohne die Listen (Entwurf 0.4) lief der Empfang nie an (live 08.12.). Coex/HPOSC entfallen (Quarz, kein Coex). */
static uint32_t ov_common[] = {
  0x000F8883,                                                 /* Rx: LNA-Bias-Offset +15 (Trim auf Maximum) */
  0x00F388D3,                                                 /* Tx: DCDC IPEAK=3, Dither aus */
  0xFFFFFFFF };
static uint32_t ov_txstd[] = {
  0x00000000,                                                 /* TX_STD_POWER_OVERRIDE (rf_power_set) */
  0x00000000,                                                 /* ANADIV (rf_init) */
  0x00008783,                                                 /* RTIM-Offset Standard-PA */
  0x050206C3,                                                 /* Synth-Mux Standard-PA */
  HW_REG_OVERRIDE(0x60A8, 0x0401),                            /* TXRX-Pin: 0 in RX, hochohmig in Ruhe/TX */
  0xFFFFFFFF };
static uint32_t ov_tx20[] = {
  0x00000000,                                                 /* TX20_POWER_OVERRIDE (rf_power_set) */
  0x00000000,                                                 /* ANADIV (rf_init) */
  0x00038783,                                                 /* RTIM-Offset 20-dBm-PA */
  0x010206C3,                                                 /* Synth-Mux 20-dBm-PA */
  HW_REG_OVERRIDE(0x60A8, 0x0001),                            /* TXRX-Pin: 0 in RX/TX, hochohmig in Ruhe */
  0xFFFFFFFF };
/* PA-Tabelle 2,4 GHz (TI pasettings cc13x2_cc26x2_r3, LAUNCHXL-CC1352P2 / _20dBm): Standard-PA bis +5 dBm,
 * darueber der 20-dBm-PA (Wert 0xFFFF im Setup = 20-dBm-PA, Rohwert in TX20_POWER_OVERRIDE). */
typedef struct { int8_t dbm; uint32_t raw; uint8_t high; } pa_t;
static const pa_t pa_table[] = {
  { -20, 0x04C6, 0 }, { -15, 0x06CA, 0 }, { -10, 0x0ACF, 0 }, { -5, 0x12D6, 0 }, { -3, 0x1893, 0 },
  { 0, 0x2853, 0 }, { 1, 0x2856, 0 }, { 2, 0x3259, 0 }, { 3, 0x385D, 0 }, { 4, 0x4E63, 0 }, { 5, 0x7217, 0 },
  { 14, 0x1B27D6, 1 }, { 15, 0x1B2FDA, 1 }, { 16, 0x1B39DE, 1 }, { 17, 0x1B4FE5, 1 }, { 18, 0x3047E0, 1 },
  { 19, 0x3F61E2, 1 }, { 20, 0x3F75F5, 1 } };
static uint8_t channel = 22;
static int8_t tx_dbm = 0;
static uint16_t tx_power_raw = 0x2853;                       /* Setup-Feld: Standard-PA-Rohwert oder 0xFFFF */
static uint8_t rxbuf[RXQ_N][RXE_SIZE] __attribute__((aligned(4)));
static dataQueue_t rxq;
static rfc_CMD_IEEE_RX_t cmd_rx;
static rfc_ieeeRxOutput_t rx_out;
static rfc_CMD_IEEE_TX_t cmd_tx;
static uint8_t txbuf[PSDU_MAX] __attribute__((aligned(4)));
static uint32_t n_ok, n_crc, n_ovf, n_tx, n_late, n_busy, n_rx_restart;

/* Funkkern ueber den TI-RF-Treiber (RFCC26X2_multiMode, NoRTOS): Einschalten,
 * Patch, Bus-Anforderung, RAT-Synchronisation, Setup und Leistung macht der Treiber. Die Eigenansteuerung des
 * Entwurfs 0.4 (Doorbell direkt) lief live 08.12. nie stabil (Befehle hingen, Empfang zaehlte nichts). */
const PowerCC26X2_Config PowerCC26X2_config = {
  .policyInitFxn = NULL, .policyFxn = NULL, .calibrateFxn = &PowerCC26XX_calibrate,
  .enablePolicy = false,                                      /* nie Standby: Takt und UART laufen durch */
  .calibrateRCOSC_LF = true, .calibrateRCOSC_HF = true, .enableTCXOFxn = NULL };
const RFCC26XX_HWAttrsV2 RFCC26XX_hwAttrs = {
  .hwiPriority = (uint8_t)~0, .swiPriority = 0, .xoscHfAlwaysNeeded = true, .globalCallback = NULL, .globalEventMask = 0 };
static RF_Mode rf_mode = { .rfMode = RF_MODE_AUTO, .cpePatchFxn = &rf_patch_cpe_ieee_802_15_4, .mcePatchFxn = 0, .rfePatchFxn = 0 };
static RF_Object rf_obj;
static RF_Handle rfh;
static RF_CmdHandle rx_ch = -1, tx_ch = -1;
/* Eigener Lesezeiger: der Funkkern setzt rxq.pCurrEntry nach jedem fertigen Eintrag selbst weiter - wer darueber
 * liest, sieht den fertigen Eintrag nie (Entwurf 0.4; TI-Beispiele nutzen dafuer RFQueue "readEntry") */
static uint8_t *rx_rd;
static uint32_t d_rx_post, d_open;                            /* Diagnose "D" */

static void rxq_init(void) {
  for (int i = 0; i < RXQ_N; i++) {
    rfc_dataEntryGeneral_t *e = (rfc_dataEntryGeneral_t *)rxbuf[i];
    e->pNextEntry = rxbuf[(i + 1) % RXQ_N];
    e->status = DATA_ENTRY_PENDING;
    e->config.type = DATA_ENTRY_TYPE_GEN;
    e->config.lenSz = 1;
    e->length = RXE_SIZE - 8;
  }
  rxq.pCurrEntry = rxbuf[0];
  rxq.pLastEntry = NULL;
  rx_rd = rxbuf[0];
}

/* Pruefung Frequenzversatz (live 09.12.): FS per CMD_FS mit Versatz in kHz einstellen, dann Empfang mit Kanal 0 (nutzt
 * diesen FS; Senden ebenso). Befehl F<+|-><kHz 3-stellig>, F+000 = Kanal wie normal. */
static int16_t fs_off_khz;
static rfc_CMD_FS_t cmd_fs;
static uint32_t d_fs;
static void fs_apply(void) {
  int32_t khz = (int32_t)(2405 + 5 * (channel - 11)) * 1000 + fs_off_khz;
  memset(&cmd_fs, 0, sizeof cmd_fs);
  cmd_fs.commandNo = CMD_FS;
  cmd_fs.startTrigger.triggerType = TRIG_NOW;
  cmd_fs.condition.rule = COND_NEVER;
  cmd_fs.frequency = (uint16_t)(khz / 1000);
  cmd_fs.fractFreq = (uint16_t)(((khz % 1000) * 65536) / 1000);
  cmd_fs.synthConf.bTxMode = 0;
  d_fs = RF_runCmd(rfh, (RF_Op *)&cmd_fs, RF_PriorityNormal, NULL, 0);
}

static void rx_start(void) {
  memset(&cmd_rx, 0, sizeof cmd_rx);
  cmd_rx.commandNo = CMD_IEEE_RX;
  cmd_rx.startTrigger.triggerType = TRIG_NOW;
  cmd_rx.condition.rule = COND_NEVER;
  cmd_rx.channel = fs_off_khz ? 0 : channel;                 /* 11..26: FS zu Beginn einstellen; 0: FS aus CMD_FS */
  cmd_rx.rxConfig.bIncludeCrc = 1;                           /* PSDU inkl. FCS wie der nRF-Stick */
  cmd_rx.rxConfig.bAppendRssi = 1;
  cmd_rx.rxConfig.bAppendCorrCrc = 1;
  cmd_rx.rxConfig.bAppendTimestamp = 1;
  cmd_rx.pRxQ = &rxq;
  cmd_rx.pOutput = &rx_out;
  cmd_rx.frameFiltOpt.frameFiltEn = 0;                       /* alles empfangen, nie automatisch quittieren */
  cmd_rx.ccaRssiThr = CCA_DBM;
  cmd_rx.endTrigger.triggerType = TRIG_NEVER;
  rx_ch = RF_postCmd(rfh, (RF_Op *)&cmd_rx, RF_PriorityNormal, NULL, 0);
  d_rx_post = (uint32_t)rx_ch;
}

static rfc_CMD_RADIO_SETUP_PA_t setup;

/* dBm -> naechster Tabellenwert darunter */
/* HF-Schalter des ZBDongle-P: Standard-PA und Empfang ueber den Grundweg (DIO29 low); beim 20-dBm-PA folgt DIO29 dem
 * PA-Signal des Funkkerns (RFC_GPO3, nur waehrend des Sendens high) - wie TIs P-Referenzdesign. Gemessen 08.12.:
 * 14/17 dBm ohne Schalter -91 dBm bzw. nichts am nRF, mit -53/-52 dBm; Standard-PA mit Schalter am GPO3 -22 dB. */
static void rf_switch(uint8_t high) {
  if (high) IOCPortConfigureSet(BOARD_RF_PA20, IOC_PORT_RFC_GPO3, IOC_STD_OUTPUT);
  else { IOCPinTypeGpioOutput(BOARD_RF_PA20); GPIO_writeDio(BOARD_RF_PA20, 0); }
}

static const pa_t *pa_find(int8_t dbm) {
  const pa_t *e = &pa_table[0];
  for (unsigned i = 0; i < sizeof pa_table / sizeof pa_table[0]; i++) if (pa_table[i].dbm <= dbm) e = &pa_table[i];
  return e;
}

static void rf_init(void) {
  const pa_t *e = pa_find(tx_dbm);
  ov_txstd[0] = TX_STD_POWER_OVERRIDE(e->high ? 0x2853 : e->raw);
  ov_txstd[1] = 0x05320703;                                   /* ANADIV Standard-PA (RFCAnaDivTxOverride(0,0)) */
  ov_tx20[0] = TX20_POWER_OVERRIDE(e->high ? e->raw : 0x1B27D6);
  ov_tx20[1] = 0x01C20703;                                    /* ANADIV 20-dBm-PA (RFCAnaDivTxOverride(0,255)) */
  tx_power_raw = e->high ? 0xFFFF : (uint16_t)e->raw;
  rf_switch(e->high);
  memset(&setup, 0, sizeof setup);
  setup.commandNo = CMD_RADIO_SETUP;
  setup.condition.rule = COND_NEVER;
  setup.mode = 0x01;                                         /* IEEE 802.15.4 */
  setup.loDivider = 0;
  setup.config.frontEndMode = 0;                             /* differentiell */
  setup.config.biasMode = 1;                                 /* externer Bias: so ist diese Platine beschaltet */
  setup.txPower = tx_power_raw;
  setup.pRegOverride = ov_common;
  setup.pRegOverrideTxStd = ov_txstd;
  setup.pRegOverrideTx20 = ov_tx20;
  RF_Params p;
  RF_Params_init(&p);
  rfh = RF_open(&rf_obj, &rf_mode, (RF_RadioSetup *)&setup, &p);
  d_open = rfh != NULL;
  rxq_init();
  rx_start();
  rat_base = rat64();
}

/* Pruefvarianten Empfang (live 09.12.: Modulrahmen bei -85 dBm zu 45 % CRC-Fehler, nRF am selben Platz 19 % bei
 * -93 dBm): Frontend-Modus, Bias und TXRX-Pin-Override zur Laufzeit tauschen (TI: Setup aendern, UPDATE_SETUP,
 * Funkkern freigeben, Empfang neu -> Treiber faehrt mit neuem Setup hoch). Befehl X<fe><bias><pin>. */
static int8_t tx_cur;
static uint8_t v_fe = 0, v_bias = 1, v_pin = 0;
static const uint32_t pin_std[3] = { HW_REG_OVERRIDE(0x60A8, 0x0401), HW_REG_OVERRIDE(0x60A8, 0x0001), 0x000F8883 };
static const uint32_t pin_20[3]  = { HW_REG_OVERRIDE(0x60A8, 0x0001), HW_REG_OVERRIDE(0x60A8, 0x0401), 0x000F8883 };
static int rf_variant(uint8_t fe, uint8_t bias, uint8_t pin) {
  if (fe > 2 || bias > 1 || pin > 2 || tx_cur >= 0) return 0;
  v_fe = fe; v_bias = bias; v_pin = pin;
  setup.config.frontEndMode = fe;
  setup.config.biasMode = bias;
  ov_txstd[4] = pin_std[pin];
  ov_tx20[4] = pin_20[pin];
  RF_control(rfh, RF_CTRL_UPDATE_SETUP_CMD, NULL);
  if (rx_ch >= 0) { RF_cancelCmd(rfh, rx_ch, 0); RF_pendCmd(rfh, rx_ch, 0); rx_ch = -1; }
  RF_yield(rfh);
  rxq_init();
  rx_start();
  return 1;
}

static void rf_set_channel(uint8_t ch) {
  if (ch == channel && cmd_rx.status == ACTIVE) return;      /* schon dort */
  channel = ch;
  if (rx_ch >= 0) { RF_cancelCmd(rfh, rx_ch, 0); RF_pendCmd(rfh, rx_ch, 0); rx_ch = -1; }   /* 0 = sofort abbrechen */
  rxq_init();
  rx_start();
}

static int8_t rf_rssi(void) { return RF_getRssi(rfh); }

/* ---------------------------------------------------------------- Senden */
enum { Q_FREE = 0, Q_PEND, Q_ACTIVE, Q_DONE };
typedef struct { uint32_t hslot, seq; uint8_t state, id, flags, len, result; uint8_t psdu[PSDU_MAX]; } txe_t;
static txe_t txq[TXQ];
static uint32_t txq_seq;
static uint8_t tx_enabled, log_v2, rx_quiet;               /* rx_quiet: Pruefung - Rahmen zaehlen, nicht ausgeben */
static int8_t tx_cur = -1;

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
  if (tx_cur >= 0 && tx_ch >= 0) { RF_cancelCmd(rfh, tx_ch, 0); tx_ch = -1; }
  for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND || txq[i].state == Q_ACTIVE) { txq[i].result = 3; txq[i].state = Q_DONE; }
  tx_cur = -1;
}

static void tx_poll(void) {
  if (tx_cur >= 0) {                                          /* laufendes Senden fertig? */
    txe_t *e = &txq[tx_cur];
    if (cmd_tx.status >= 0x0400 && cmd_tx.status != ACTIVE) {
      e->result = cmd_tx.status == IEEE_DONE_OK ? 0 : 1;
      if (e->result == 0) n_tx++;
      e->state = Q_DONE;
      tx_cur = -1;
    }
    return;
  }
  int any = 0;
  for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND) { any = 1; break; }
  if (!any) return;                                           /* nichts zu senden: den RAT nicht anfassen */
  uint64_t now = rat64(); uint32_t next = hslot_of(now) + 1;
  for (int i = 0; i < TXQ; i++)
    if (txq[i].state == Q_PEND && (int32_t)(txq[i].hslot - next) < 0) { txq[i].result = 1; txq[i].state = Q_DONE; n_late++; }
  int best = -1;
  for (int i = 0; i < TXQ; i++)
    if (txq[i].state == Q_PEND && txq[i].hslot == next && (best < 0 || (int32_t)(txq[i].seq - txq[best].seq) < 0)) best = i;
  if (best < 0) return;
  txe_t *e = &txq[best];
  /* Erst kurz vor dem Sendeschlitz uebergeben: ein Vordergrund-Sendebefehl haelt den Hintergrund-Empfang an, solange
   * er auf seinen Trigger wartet. Uebergeben im ganzen Schlitz davor (bis 5 ms) schnitt dort ankommende Modulrahmen
   * ab (live 09.12.: 45 % CRC-Fehler bei -85 dBm; nRF-Stick: 400 us Empfangsluecke). */
  if ((int32_t)(slot_start(e->hslot) - (uint32_t)now) > (int32_t)TX_POST_TICKS) return;
  if (!tx_enabled) { e->result = 3; e->state = Q_DONE; return; }
  if ((e->flags & 1) && rf_rssi() >= CCA_DBM) { e->result = 2; e->state = Q_DONE; n_busy++; return; }
  memcpy(txbuf, e->psdu, e->len);
  memset(&cmd_tx, 0, sizeof cmd_tx);
  cmd_tx.commandNo = CMD_IEEE_TX;
  cmd_tx.startTrigger.triggerType = TRIG_ABSTIME;
  cmd_tx.startTrigger.pastTrig = 0;                           /* zu spaet: Fehlerstatus statt Senden */
  cmd_tx.startTime = slot_start(e->hslot) + TX_LEAD;
  cmd_tx.condition.rule = COND_NEVER;
  cmd_tx.payloadLen = e->len;
  cmd_tx.pPayload = txbuf;
  e->state = Q_ACTIVE;
  tx_cur = (int8_t)best;
  /* Dem Treiber als "jetzt" uebergeben: mit dem ABSTIME aus dem Befehl plant er die Uebergabe sonst selbst ueber einen
   * Timer mit Vorlauf und der Befehl blieb haengen (live 08.12.). Den Slotzeitpunkt haelt der Funkkern ueber den
   * ABSTIME-Trigger im Befehl selbst ein. */
  RF_ScheduleCmdParams sp;
  RF_ScheduleCmdParams_init(&sp);
  sp.startType = RF_StartAbs;
  sp.startTime = rat_now();
  sp.allowDelay = RF_AllowDelayAny;
  tx_ch = RF_scheduleCmd(rfh, (RF_Op *)&cmd_tx, &sp, NULL, 0);   /* Vordergrund neben dem Empfang */
  if (tx_ch < 0) { e->result = 1; e->state = Q_DONE; tx_cur = -1; }
}

/* ---------------------------------------------------------------- Empfang */
static void rx_poll(void) {
  for (int k = 0; k < RXQ_N; k++) {
    volatile rfc_dataEntryGeneral_t *e = (volatile rfc_dataEntryGeneral_t *)rx_rd;
    if (e->status != DATA_ENTRY_FINISHED) break;
    uint8_t *d = (uint8_t *)&e->data;
    uint8_t n = d[0];                                         /* Laenge der folgenden Daten */
    if (n >= 1 + 1 + 4 && n <= 127 + 6) {
      uint8_t plen = (uint8_t)(n - 6);                        /* PSDU inkl. FCS */
      int8_t rssi = (int8_t)d[1 + plen];
      uint8_t cc = d[2 + plen];
      uint32_t ts; memcpy(&ts, d + 3 + plen, 4);
      uint8_t crc_ok = (cc & 0x80) ? 0 : 1;
      if (crc_ok) n_ok++; else n_crc++;
      uint8_t h[9];
      if (rx_quiet) goto next_entry;
      if (log_v2) {
        uint64_t t64 = rat_ext(ts);
        uint32_t hs = hslot_of(t64); uint16_t su = (uint16_t)(((t64 - rat_base) % SLOT_TICKS) / 4u);
        memcpy(h, &hs, 4); memcpy(h + 4, &su, 2); h[6] = (uint8_t)rssi; h[7] = crc_ok; h[8] = channel;
        put_rec(0x5D, h, 9, d + 1, plen);
      } else {
        uint32_t t = (uint32_t)(rat_ext(ts) / 4u);
        memcpy(h, &t, 4); h[4] = (uint8_t)rssi; h[5] = crc_ok; h[6] = channel;
        put_rec(0x5A, h, 7, d + 1, plen);
      }
    } else n_ovf++;
  next_entry:
    e->status = DATA_ENTRY_PENDING;
    rx_rd = e->pNextEntry;
  }
  if (cmd_rx.status >= 0x0400 && tx_cur < 0) { n_rx_restart++; rxq_init(); rx_start(); }   /* Waechter: beendet */
}

/* ---------------------------------------------------------------- Befehle */
static void set_power(int8_t dbm) {
  if (dbm > BOARD_TX_DBM_MAX) dbm = BOARD_TX_DBM_MAX;
  const pa_t *e = pa_find(dbm);
  RF_TxPowerTable_Value v;
  v.rawValue = e->raw;
  v.paType = e->high ? RF_TxPowerTable_HighPA : RF_TxPowerTable_DefaultPA;
  if (RF_setTxPower(rfh, v) == RF_StatSuccess) {
    tx_dbm = e->dbm; tx_power_raw = e->high ? 0xFFFF : (uint16_t)e->raw;
    rf_switch(e->high);
  }
}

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
    uint64_t now = rat64();
    rat_base = now - (uint64_t)v * SLOT_TICKS - ((now - rat_base) % SLOT_TICKS);   /* Phase bleibt */
    tx_flush();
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
    rat_base += (int64_t)((int32_t)v * 4);
    snprintf(b, sizeof b, "OK PH%d", v); put_text(b);
  }
}

static char cmd[32]; static uint8_t ncmd;
static void handle_cmd(void) {
  char b[160];
  if (cmd[0] == 'C') {
    int ch = 0; for (uint8_t i = 1; i < ncmd && cmd[i] >= '0' && cmd[i] <= '9'; i++) ch = ch * 10 + (cmd[i] - '0');
    if (ch >= 11 && ch <= 26) { rf_set_channel((uint8_t)ch); snprintf(b, sizeof b, "OK C%d", ch); }
    else snprintf(b, sizeof b, "ERR Kanal 11..26");
    put_text(b);
  } else if (cmd[0] == 'V') put_text(FW_VERSION);
  else if (cmd[0] == 'F' && ncmd == 5 && (cmd[1] == '+' || cmd[1] == '-') && tx_cur < 0) {
    int v = (cmd[2] - '0') * 100 + (cmd[3] - '0') * 10 + (cmd[4] - '0');
    if (v > 200) v = 200;
    if (rx_ch >= 0) { RF_cancelCmd(rfh, rx_ch, 0); RF_pendCmd(rfh, rx_ch, 0); rx_ch = -1; }
    fs_off_khz = (int16_t)(cmd[1] == '-' ? -v : v);
    if (fs_off_khz) fs_apply();
    rxq_init(); rx_start();
    snprintf(b, sizeof b, "OK F%+d kHz fs=%lX", fs_off_khz, (unsigned long)d_fs); put_text(b);
  }
  else if (cmd[0] == 'Q' && (cmd[1] == '0' || cmd[1] == '1')) {   /* Pruefung: Rahmenausgabe aus/an */
    rx_quiet = cmd[1] == '1'; put_text(rx_quiet ? "OK Q1" : "OK Q0");
  }
  else if (cmd[0] == 'X' && ncmd == 4) {
    int ok = rf_variant((uint8_t)(cmd[1] - '0'), (uint8_t)(cmd[2] - '0'), (uint8_t)(cmd[3] - '0'));
    snprintf(b, sizeof b, "%s X fe=%u bias=%u pin=%u", ok ? "OK" : "ERR", v_fe, v_bias, v_pin); put_text(b);
  }
  else if (cmd[0] == 'B') put_text("ERR ROM-Bootloader nur ueber DTR/RTS (Pharos flasht selbst)");
  else if (cmd[0] == 'L' && (cmd[1] == '1' || cmd[1] == '2')) { log_v2 = cmd[1] == '2'; put_text(log_v2 ? "OK L2" : "OK L1"); }
  else if (cmd[0] == 'D') {
    snprintf(b, sizeof b, "D h=%lu tx=%lu spaet=%lu belegt=%lu frei=%u P=%d rx=%04X neu=%lu ok=%lu crc=%lu ovf=%lu",
             (unsigned long)hslot_now(), (unsigned long)n_tx, (unsigned long)n_late, (unsigned long)n_busy, tx_enabled,
             tx_dbm, cmd_rx.status, (unsigned long)n_rx_restart, (unsigned long)n_ok, (unsigned long)n_crc,
             (unsigned long)n_ovf);
    put_text(b);
    snprintf(b, sizeof b, "D3 beacon=%u data=%u ack=%u mac=%u nok=%u ign=%u voll=%u last=%d max=%d qstat=%u",
             rx_out.nRxBeacon, rx_out.nRxData, rx_out.nRxAck, rx_out.nRxMacCmd, rx_out.nRxNok, rx_out.nRxIgnored,
             rx_out.nRxBufFull, rx_out.lastRssi, rx_out.maxRssi, ((rfc_dataEntryGeneral_t *)rx_rd)->status);
    put_text(b);
    snprintf(b, sizeof b, "D2 open=%lu rxpost=%ld rx=%04X ch=%u pwr=%04X rat=%lu txch=%ld txst=%04X X%u%u%u", (unsigned long)d_open,
             (long)(int32_t)d_rx_post, cmd_rx.status, channel, tx_power_raw, (unsigned long)rat_now(), (long)tx_ch,
             cmd_tx.status, v_fe, v_bias, v_pin);
  } else if (cmd[0] == 'R') {
    int rmin = 127, rmax = -128;
    for (int i = 0; i < 10; i++) { int r = rf_rssi(); if (r < rmin) rmin = r; if (r > rmax) rmax = r; for (volatile int k = 0; k < 20000; k++) {} }
    snprintf(b, sizeof b, "R rssi=%d..%d", rmin, rmax);
    put_text(b);
  }
}

/* ---------------------------------------------------------------- Start */
static void board_init(void) {
  PRCMPowerDomainOn(PRCM_DOMAIN_PERIPH | PRCM_DOMAIN_SERIAL);
  while (PRCMPowerDomainsAllOn(PRCM_DOMAIN_PERIPH | PRCM_DOMAIN_SERIAL) != PRCM_DOMAIN_POWER_ON) {}
  PRCMPeripheralRunEnable(PRCM_PERIPH_GPIO);
  PRCMPeripheralRunEnable(PRCM_PERIPH_UART0);
  PRCMLoadSet();
  while (!PRCMLoadGet()) {}
  IOCPinTypeGpioOutput(BOARD_LED);
  IOCPinTypeUart(UART0_BASE, BOARD_UART_RX, BOARD_UART_TX, IOID_UNUSED, IOID_UNUSED);
  UARTConfigSetExpClk(UART0_BASE, SysCtrlClockGet(), BOARD_UART_BAUD,
                      UART_CONFIG_WLEN_8 | UART_CONFIG_STOP_ONE | UART_CONFIG_PAR_NONE);
  UARTFIFOEnable(UART0_BASE);
  UARTEnable(UART0_BASE);
}

int main(void) {
  Power_init();                                               /* TI-Power-Treiber (Uhren, XOSC fuer den Funk) */
  NoRTOS_start();                                             /* Interrupts an (RF-Treiber) */
  board_init();
  tx_enabled = 0;                                             /* nach jedem Start gesperrt */
  rf_init();
  uint32_t next_stat = 0, last_host = millis(), bin_t0 = 0, blink = 0;
  uint8_t bin[2 + 250]; uint16_t nbin = 0; uint8_t in_bin = 0;
  while (1) {
    uint32_t now = millis();
    while (UARTCharsAvail(UART0_BASE)) {
      uint8_t c = (uint8_t)UARTCharGetNonBlocking(UART0_BASE);
      last_host = now;
      if (in_bin) {
        bin[nbin++] = c;
        if (nbin == 2 && bin[1] > 250) { in_bin = 0; continue; }
        if (nbin >= 2 && nbin == 2u + bin[1]) { in_bin = 0; handle_bin(bin[0], bin + 2, bin[1]); }
      } else if (c == 0xA5) { in_bin = 1; nbin = 0; bin_t0 = now; ncmd = 0; }
      else if (c == '\n' || c == '\r') { if (ncmd) { cmd[ncmd] = 0; handle_cmd(); } ncmd = 0; }
      else if (ncmd < sizeof cmd - 1) cmd[ncmd++] = (char)c;
    }
    if (in_bin && now - bin_t0 > 200) in_bin = 0;
    if (tx_enabled && now - last_host > HOST_IDLE_MS) { tx_enabled = 0; tx_flush(); log_v2 = 0; }   /* Host weg */
    rx_poll();
    tx_poll();
    for (int i = 0; i < TXQ; i++) {
      if (txq[i].state != Q_DONE) continue;
      if (tx_free() < 9) break;
      put_result(txq[i].id, txq[i].result, txq[i].hslot);
      txq[i].state = Q_FREE;
    }
    if ((int32_t)(now - next_stat) >= 0) {
      next_stat = now + 1000;
      blink = now;
      if (log_v2) {
        uint8_t s[26]; uint32_t v[5] = { (uint32_t)(rat64() / 4u), hslot_now(), n_ok, n_crc, n_ovf };
        uint8_t q = 0; for (int i = 0; i < TXQ; i++) if (txq[i].state == Q_PEND || txq[i].state == Q_ACTIVE) q++;
        uint16_t so = SFD_CALC_US;
        memcpy(s, v, 20); s[20] = channel; s[21] = tx_enabled; s[22] = q; s[23] = (uint8_t)tx_dbm; memcpy(s + 24, &so, 2);
        put_rec(0x5F, s, 26, NULL, 0);
      } else {
        uint8_t s[17]; uint32_t v[4] = { (uint32_t)(rat64() / 4u), n_ok, n_crc, n_ovf };
        memcpy(s, v, 16); s[16] = channel;
        put_rec(0x5C, s, 17, NULL, 0);
      }
    }
    GPIO_writeDio(BOARD_LED, (now - blink) < 30);
    uart_pump();
    /* Schleife bremsen (~50 us): sonst liest sie den RAT millionenfach je Sekunde ueber den Bus des Funkkerns
     * (RF_getCurrentTime), den dessen CPE fuer die Rahmenverarbeitung braucht (Verdacht live 09.12.: ~45 % CRC-
     * Fehler bei allen Pegeln). Senden (Uebergabe 700 us vorher), UART-FIFO (32 B ~ 0,7 ms) bleiben unkritisch. */
    CPUdelay(800);
  }
}
