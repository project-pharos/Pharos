/* Pharos link for both Sonoff Dongle Max: start-up, light, button and the watch over a new version. */
#include "app.h"
#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_ota_ops.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define STEP_MS        50
#define HOLD_RESET_MS  10000
#define HOLD_WARN_MS   3000
#define PROVEN_MS      20000      /* a new version stays after this long with a network */
#define GIVE_UP_MS     300000     /* and is taken back when it never got one */

static void light(int r, int g, int b) {
  const int v[3] = { r, g, b };
  for (int i = 0; i < 3; i++) { ledc_set_duty(LEDC_LOW_SPEED_MODE, i, v[i]); ledc_update_duty(LEDC_LOW_SPEED_MODE, i); }
}

static void light_start(void) {
  ledc_timer_config_t t = { .speed_mode = LEDC_LOW_SPEED_MODE, .duty_resolution = LEDC_TIMER_8_BIT, .timer_num = LEDC_TIMER_0,
                            .freq_hz = 5000, .clk_cfg = LEDC_AUTO_CLK };
  ledc_timer_config(&t);
  const int pins[3] = { PIN_LED_R, PIN_LED_G, PIN_LED_B };
  for (int i = 0; i < 3; i++) {
    ledc_channel_config_t c = { .gpio_num = pins[i], .speed_mode = LEDC_LOW_SPEED_MODE, .channel = i, .timer_sel = LEDC_TIMER_0 };
    ledc_channel_config(&c);
  }
}

static bool on_trial(void) {
  esp_ota_img_states_t s;
  return esp_ota_get_state_partition(esp_ota_get_running_partition(), &s) == ESP_OK && s == ESP_OTA_IMG_PENDING_VERIFY;
}

void app_main(void) {
  config_load();
  light_start();
  gpio_config_t in = { .pin_bit_mask = 1ULL << PIN_BUTTON, .mode = GPIO_MODE_INPUT };
  gpio_config(&in);
  radio_start();
  radio_reset(false);
  esp_netif_init();
  esp_event_loop_create_default();
  bridge_start();                      /* USB works without any network */
  net_start();
  web_start();

  bool trial = on_trial();
  int held = 0, up = 0;
  for (int tick = 0;; tick++) {
    vTaskDelay(pdMS_TO_TICKS(STEP_MS));
    bool blink = tick / 10 & 1;

    if (!gpio_get_level(PIN_BUTTON)) held += STEP_MS;
    else {
      if (held >= STEP_MS * 2 && held < HOLD_WARN_MS) net_open_setup();
      held = 0;
    }
    if (held >= HOLD_RESET_MS) config_reset();

    if (held >= HOLD_WARN_MS) light(blink ? 60 : 0, 0, 0);
    else if (bridge_busy()) light(0, 20, 0);
    else if (net_setup_open()) light(blink ? 40 : 0, blink ? 14 : 0, 0);
    else if (net_up()) light(0, 0, 20);
    else light(0, 0, blink ? 20 : 0);

    if (trial) {
      up = net_up() ? up + STEP_MS : 0;
      if (up >= PROVEN_MS) { esp_ota_mark_app_valid_cancel_rollback(); trial = false; }
      else if (esp_timer_get_time() / 1000 > GIVE_UP_MS) esp_ota_mark_app_invalid_rollback_and_reboot();
    }
  }
}
