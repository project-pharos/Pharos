/* What differs between the two sticks this firmware runs on. */
#pragma once
#include "sdkconfig.h"

#if CONFIG_IDF_TARGET_ESP32                      /* Sonoff Dongle Max, Dongle-M: EFR32MG24 and ESP32 */
#define BOARD_ID       "sonoff_dongle_m"
#define PIN_RADIO_RX   13        /* from the radio chip */
#define PIN_RADIO_TX   17
#define PIN_RADIO_RESET 15       /* low = the radio chip is held in reset */
#define PIN_RADIO_BOOT 12        /* also chooses the flash voltage when the ESP32 starts; it is low then */
#define RADIO_BOOT_ON  1         /* this level at reset = its bootloader stays */
#define PIN_LED_R      4
#define PIN_LED_G      14
#define PIN_LED_B      2
#define PIN_BUTTON     34        /* low = pressed */
#define PIN_ETH_MDC    23
#define PIN_ETH_MDIO   18
#define PIN_ETH_POWER  5
#define ETH_PHY_ADDR   1

#elif CONFIG_IDF_TARGET_ESP32S3                  /* Sonoff Dongle Max, Dongle-MP10: CC2674P10 and ESP32-S3 */
#define BOARD_ID       "sonoff_dongle_mp10"
#define PIN_RADIO_RX   18
#define PIN_RADIO_TX   17
#define PIN_RADIO_RESET 21
#define PIN_RADIO_BOOT 16        /* DIO15 of the radio chip */
#define RADIO_BOOT_ON  0
#define PIN_LED_R      10
#define PIN_LED_G      11
#define PIN_LED_B      12
#define PIN_BUTTON     0         /* held while the power comes: the ESP32 stays in its own bootloader */
#define PIN_ETH_SCLK   42
#define PIN_ETH_MOSI   41
#define PIN_ETH_MISO   39
#define PIN_ETH_CS     2
#define PIN_ETH_INT    38
#define PIN_ETH_RESET  40        /* low = the CH390 is held in reset */
#define ETH_SPI_HZ     40000000

#else
#error "no stick with this chip"
#endif
