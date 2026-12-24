/* SONOFF Dongle Max CC2674P10 (Dongle-MP10): TI CC2674P10 hinter einem ESP32-S3. Pins nach dem Schaltplan des Herstellers
 * (V1.1): UART RX DIO12, TX DIO13, Bootloader DIO15, Antennenschalter DIO29 (low = Empfang und Standard-PA, high =
 * 20-dBm-PA). Der Funkchip hat keine eigene LED; DIO7 ist frei. */
#pragma once
#define BOARD_UART_RX     IOID_12
#define BOARD_UART_TX     IOID_13
#define BOARD_BSL_PIN     IOID_15
#define BOARD_LED         IOID_7           /* nicht verbunden */
#define BOARD_RF_PA20     IOID_29
#define BOARD_UART_BAUD   115200u          /* wie der ESP32-S3 die Leitung betreibt, auch im ROM-Bootloader */
#define BOARD_TX_DBM_MAX  17               /* EU: 20 dBm EIRP mit ~3 dBi Antenne */

/* Funk: Patch und Einstellungen wie TI SysConfig (radioconfig cc2674p10_ieee_15_4_pg20, ohne Coex; PA-Tabelle
 * cc13x4_cc27x4_r10, LP-CC2674P10 7x7). 14 bis 20 dBm haben dieselben Werte wie beim CC2652P. */
#include <rf_patches/rf_patch_cpe_multi_protocol.h>
#define BOARD_CHIP        "CC2674P10"
#define BOARD_RF_PATCH    rf_patch_cpe_multi_protocol
#define BOARD_TX_LEAD_US  85u
#define BOARD_RF_COMMON \
  0x00C188C3,                              /* Rx: DCDC-Treiberstaerke und Totzeit */ \
  HW_REG_OVERRIDE(0x5334, 0x0690),         /* Pilotton 35 us */ \
  HW_REG_OVERRIDE(0x6024, 0x5B20), \
  0x10108413,                              /* schnelles Einschwingen im Pilotton */ \
  0x037B02A3                               /* Ausgleich fuer die Laenge des Pilottons */
#define BOARD_RF_TXSTD_MORE 0x00F388D3,    /* Tx: DCDC IPEAK=3, Dither aus */
#define BOARD_RF_TX20_RTIM 0x00030783
#define BOARD_PA_0DBM     0x3861
#define BOARD_PA_STANDARD \
  { -20, 0x08C8, 0 }, { -15, 0x08CD, 0 }, { -10, 0x0ED3, 0 }, { -5, 0x1896, 0 }, { -3, 0x2656, 0 }, \
  { 0, 0x3861, 0 }, { 1, 0x4E15, 0 }, { 2, 0x601B, 0 }, { 3, 0x8024, 0 }, { 4, 0x7834, 0 }, { 5, 0x003F, 0 }
