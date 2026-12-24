/* SONOFF Zigbee 3.0 USB Dongle Plus (ZBDongle-P): TI CC2652P1F, CP2102N als USB-UART. Pinbelegung wie die
 * Z-Stack-Builds fuer diesen Stick (CC1352P2/CC2652P "other"): UART RX DIO12, TX DIO13; BSL-Backdoor DIO15.
 * Ungeprueft bis zum ersten Stick: LED-Pins und ob RTS/CTS verdrahtet sind. */
#pragma once
#define BOARD_UART_RX     IOID_12
#define BOARD_UART_TX     IOID_13
#define BOARD_BSL_PIN     IOID_15
#define BOARD_LED         IOID_7           /* ungeprueft */
#define BOARD_RF_PA20     IOID_29          /* HF-Schalter 20-dBm-Pfad (gemessen 08.12.: high -> Empfang -25 dB) */
#define BOARD_UART_BAUD   460800u
#define BOARD_TX_DBM_MAX  17               /* EU: 20 dBm EIRP mit ~3 dBi Antenne */

/* Funk: Patch und Einstellungen wie TI SysConfig (radioconfig cc2652p_ieee_15_4_pg21), Standard-PA bis 5 dBm */
#include <rf_patches/rf_patch_cpe_ieee_802_15_4.h>
#define BOARD_CHIP        "CC2652P"
#define BOARD_RF_PATCH    rf_patch_cpe_ieee_802_15_4
#define BOARD_TX_LEAD_US  85u              /* gemessen 08.12. mit nRF als Empfaenger: 40 us gaben SFD +135,2 us,
                                              Streuung 0,3 us, bei 0/5/14/17 dBm gleich */
#define BOARD_RF_COMMON \
  0x000F8883,                              /* Rx: LNA-Bias-Offset +15 (Trim auf Maximum) */ \
  0x00F388D3                               /* Tx: DCDC IPEAK=3, Dither aus */
#define BOARD_RF_TXSTD_MORE
#define BOARD_RF_TX20_RTIM 0x00038783
#define BOARD_PA_0DBM     0x2853
#define BOARD_PA_STANDARD \
  { -20, 0x04C6, 0 }, { -15, 0x06CA, 0 }, { -10, 0x0ACF, 0 }, { -5, 0x12D6, 0 }, { -3, 0x1893, 0 }, \
  { 0, 0x2853, 0 }, { 1, 0x2856, 0 }, { 2, 0x3259, 0 }, { 3, 0x385D, 0 }, { 4, 0x4E63, 0 }, { 5, 0x7217, 0 }
