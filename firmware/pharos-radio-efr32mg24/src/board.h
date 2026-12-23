/* SONOFF Dongle Max (Dongle-M): EFR32MG24A420F1536IM48. Belegung aus dem Schaltplan des Herstellers (Dongle-M V1.1):
 * der ESP32 reicht USB (CP2102N) an diesen UART durch; Antenne direkt am Chip, kein externer Verstaerker/Schalter. */
#pragma once
#define BOARD_UART_PORT   gpioPortC
#define BOARD_UART_TX     1
#define BOARD_UART_RX     2
#define BOARD_UART_BAUD   115200u          /* fest: so ist die Bruecke im ESP32 eingestellt */
#define BOARD_HFXO_HZ     38400000u
#define BOARD_HFXO_CTUNE  100              /* wie die Hersteller-Firmware fuer diesen Stick */
#define BOARD_PA_MV       3300
#define BOARD_TX_DBM_MAX  17               /* EU: 20 dBm EIRP mit ~3 dBi Antenne; der Chip kann 19,5 */
