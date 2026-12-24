/* The USB port.  On the Dongle-M a CP2102N sits between it and a serial line of the ESP32; on the Dongle-MP10 the
   ESP32-S3 is the USB device itself. */
#include "app.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static void (*s_received)(const uint8_t *, int);

#if CONFIG_IDF_TARGET_ESP32
#include "driver/uart.h"
#define PORT UART_NUM_0

static void reader(void *arg) {
  static uint8_t buf[512];
  for (;;) {
    int n = uart_read_bytes(PORT, buf, 1, portMAX_DELAY);
    if (n <= 0) continue;
    size_t more = 0;
    uart_get_buffered_data_len(PORT, &more);
    if (more > sizeof buf - 1) more = sizeof buf - 1;
    if (more) { int m = uart_read_bytes(PORT, buf + 1, more, 0); if (m > 0) n += m; }
    s_received(buf, n);
  }
}

void usb_port_start(void (*received)(const uint8_t *, int)) {
  s_received = received;
  uart_config_t u = { .baud_rate = 115200, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
                      .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT };
  uart_driver_install(PORT, 8192, 8192, 0, NULL, 0);
  uart_param_config(PORT, &u);
  uart_set_rx_timeout(PORT, 2);
  xTaskCreatePinnedToCore(reader, "from_usb", 3072, NULL, 12, NULL, 1);
}

void usb_port_write(const uint8_t *data, int size) {
  size_t room = 0;
  uart_get_tx_buffer_free_size(PORT, &room);
  if (room >= (size_t)size) uart_write_bytes(PORT, data, size);
}

#else
#include <stdio.h>
#include "esp_mac.h"
#include "esp_system.h"
#include "soc/rtc_cntl_reg.h"
#include "tinyusb.h"
#include "tinyusb_cdc_acm.h"
#include "tinyusb_default_config.h"

#define PORT TINYUSB_CDC_ACM_0

static char s_serial[13];
static uint32_t s_baud;

/* Into the bootloader of the ESP32-S3 itself, where esptool can reach it without the button. */
static void to_bootloader(void *arg) {
  vTaskDelay(pdMS_TO_TICKS(50));
  tud_disconnect();
  vTaskDelay(pdMS_TO_TICKS(200));
  CLEAR_PERI_REG_MASK(RTC_CNTL_USB_CONF_REG, RTC_CNTL_SW_HW_USB_PHY_SEL | RTC_CNTL_SW_USB_PHY_SEL | RTC_CNTL_USB_PAD_ENABLE);
  REG_WRITE(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
  esp_restart();
}

static void on_data(int itf, cdcacm_event_t *e) {
  static uint8_t buf[CONFIG_TINYUSB_CDC_RX_BUFSIZE];
  size_t n = 0;
  while (tinyusb_cdcacm_read(itf, buf, sizeof buf, &n) == ESP_OK && n) s_received(buf, n);
}

static void on_coding(int itf, cdcacm_event_t *e) { s_baud = e->line_coding_changed_data.p_line_coding->bit_rate; }

/* RTS alone holds the radio chip in reset; DTR decides what starts when that ends: on = its bootloader, off = its
   program.  Opening and closing the port (both lines at once) leaves it alone.  Closing the port at 1200 baud starts
   the bootloader of the ESP32-S3. */
static void on_lines(int itf, cdcacm_event_t *e) {
  static bool held;
  bool dtr = e->line_state_changed_data.dtr, rts = e->line_state_changed_data.rts;
  if (bridge_busy()) return;                     /* Pharos works over the network: USB must not disturb it */
  if (s_baud == 1200) {
    if (!dtr) { s_baud = 0; xTaskCreate(to_bootloader, "to_boot", 3072, NULL, 5, NULL); }
    return;
  }
  if (rts && !dtr) { held = true; radio_lines(true, false); }
  else if (held) { held = false; radio_reset(dtr); }
}

void usb_port_start(void (*received)(const uint8_t *, int)) {
  static const char language[] = { 0x09, 0x04, 0 };
  static const char *text[] = { language, "Pharos", "SONOFF Dongle Max CC2674P10", s_serial, "Pharos" };
  uint8_t mac[6];
  s_received = received;
  esp_read_mac(mac, ESP_MAC_WIFI_STA);
  snprintf(s_serial, sizeof s_serial, "%02X%02X%02X%02X%02X%02X", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
  tinyusb_config_t c = TINYUSB_DEFAULT_CONFIG();
  c.descriptor.string = text; c.descriptor.string_count = sizeof text / sizeof text[0];
  if (tinyusb_driver_install(&c) != ESP_OK) return;
  const tinyusb_config_cdcacm_t acm = { .cdc_port = PORT, .callback_rx = on_data, .callback_line_state_changed = on_lines,
                                        .callback_line_coding_changed = on_coding };
  tinyusb_cdcacm_init(&acm);
}

void usb_port_write(const uint8_t *data, int size) {
  if (!tud_cdc_n_connected(PORT)) return;
  tinyusb_cdcacm_write_queue(PORT, data, size);
  tinyusb_cdcacm_write_flush(PORT, 0);
}
#endif
