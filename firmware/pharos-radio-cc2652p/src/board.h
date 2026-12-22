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
