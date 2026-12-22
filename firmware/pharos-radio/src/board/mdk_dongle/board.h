// Makerdiary nRF52840 MDK USB Dongle (UF2-Bootloader 0.7.1, MBR + S132 5.1.0, Anwendung ab 0x23000)
#ifndef BOARD_H_
#define BOARD_H_
#define _PINNUM(port, pin)    ((port)*32 + (pin))
#define LED_PIN               22      // gruen, low-aktiv (rot 23, blau 24)
#define LED_STATE_ON          0
#define BUTTON_PIN            _PINNUM(1, 15)   // Knopf ist RESET; ungenutzter Pin, damit board_button_read nichts tut
#define BUTTON_STATE_ACTIVE   0
#define UART_RX_PIN           _PINNUM(1, 13)   // nicht herausgefuehrt
#define UART_TX_PIN           _PINNUM(1, 14)
#endif
