/* Pharos link: network, USB and update side of the Sonoff Dongle Max.  The radio chip has its own firmware. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PIN_RADIO_RX   13        /* from the radio chip */
#define PIN_RADIO_TX   17
#define PIN_RADIO_RESET 15       /* low = the radio chip is held in reset */
#define PIN_RADIO_BOOT 12        /* high at reset = its bootloader stays */
#define PIN_LED_R      4
#define PIN_LED_G      14
#define PIN_LED_B      2
#define PIN_BUTTON     34        /* low = pressed */
#define PIN_ETH_MDC    23
#define PIN_ETH_MDIO   18
#define PIN_ETH_POWER  5
#define ETH_PHY_ADDR   1

#define LINK_PORT      6638
#define SETUP_ADDRESS  "192.168.4.1"

typedef struct {
  char ssid[33], wifi_pass[65], code[65], name[33];
} config_t_;
extern config_t_ g_config;

void config_load(void);
bool config_save(void);
void config_reset(void);         /* forgets everything and restarts */

void net_start(void);
void net_open_setup(void);       /* the button: opens the setup network for ten minutes */
bool net_up(void);
bool net_setup_open(void);
void net_wifi_changed(void);
void net_status(char *out, size_t size);         /* JSON members */
int  net_scan(char *out, size_t size);           /* JSON array */

void radio_start(void);
void radio_reset(bool bootloader);
int  radio_read(uint8_t *data, int size, int wait_ms);
void radio_write(const uint8_t *data, int size);

void bridge_start(void);
void bridge_status(char *out, size_t size);
bool bridge_busy(void);          /* Pharos is connected over the network */

void web_start(void);
bool code_answer(const char *nonce, char out[65]);  /* HMAC-SHA256 of the nonce with the access code, as hex */
void random_hex(char *out, size_t bytes);
bool same_text(const char *a, const char *b);       /* takes equally long whatever differs */
