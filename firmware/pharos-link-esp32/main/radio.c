/* The serial line to the radio chip and its two control lines. */
#include "app.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define PORT UART_NUM_2

void radio_start(void) {
  /* GPIO12 also chooses the flash voltage when the ESP32 starts; it is low then and only driven here. */
  gpio_config_t io = { .pin_bit_mask = 1ULL << PIN_RADIO_RESET | 1ULL << PIN_RADIO_BOOT, .mode = GPIO_MODE_OUTPUT };
  gpio_set_level(PIN_RADIO_RESET, 1); gpio_set_level(PIN_RADIO_BOOT, 0);
  gpio_config(&io);
  uart_config_t u = { .baud_rate = 115200, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
                      .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE, .source_clk = UART_SCLK_DEFAULT };
  uart_driver_install(PORT, 8192, 8192, 0, NULL, 0);
  uart_param_config(PORT, &u);
  uart_set_pin(PORT, PIN_RADIO_TX, PIN_RADIO_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
  uart_set_rx_timeout(PORT, 2);
}

void radio_reset(bool bootloader) {
  gpio_set_level(PIN_RADIO_BOOT, bootloader);
  vTaskDelay(pdMS_TO_TICKS(20));
  gpio_set_level(PIN_RADIO_RESET, 0);
  vTaskDelay(pdMS_TO_TICKS(50));
  gpio_set_level(PIN_RADIO_RESET, 1);
  vTaskDelay(pdMS_TO_TICKS(300));
  gpio_set_level(PIN_RADIO_BOOT, 0);
}

int radio_read(uint8_t *data, int size, int wait_ms) {
  int n = uart_read_bytes(PORT, data, 1, pdMS_TO_TICKS(wait_ms));
  if (n <= 0) return 0;
  size_t more = 0;
  uart_get_buffered_data_len(PORT, &more);
  if ((int)more > size - 1) more = size - 1;
  if (more) { int m = uart_read_bytes(PORT, data + 1, more, 0); if (m > 0) n += m; }
  return n;
}

void radio_write(const uint8_t *data, int size) { uart_write_bytes(PORT, data, size); }
