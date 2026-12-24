/* Pharos link: network, USB and update side of the Sonoff Dongle Max, both kinds.  The radio chip has its own firmware. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "board.h"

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
void radio_lines(bool reset, bool bootloader);   /* both lines at once, as they are now */
int  radio_read(uint8_t *data, int size, int wait_ms);
void radio_write(const uint8_t *data, int size);

/* Not usb_write and the like: the ESP32-S3 has functions of these names in its ROM, and the linker takes those. */
void usb_port_start(void (*received)(const uint8_t *data, int size));
void usb_port_write(const uint8_t *data, int size);   /* drops the data when nobody reads it */

void bridge_start(void);
void bridge_status(char *out, size_t size);
bool bridge_busy(void);          /* Pharos is connected over the network */

void web_start(void);
bool code_answer(const char *nonce, char out[65]);  /* HMAC-SHA256 of the nonce with the access code, as hex */
void random_hex(char *out, size_t bytes);
bool same_text(const char *a, const char *b);       /* takes equally long whatever differs */
