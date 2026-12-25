#include <string.h>
#include "app.h"
#include "esp_mac.h"
#include "esp_system.h"
#include "nvs.h"
#include "nvs_flash.h"
#include <stdio.h>

config_t_ g_config;

static void get(nvs_handle_t h, const char *key, char *out, size_t size) {
  size_t n = size;
  if (nvs_get_str(h, key, out, &n) != ESP_OK) out[0] = 0;
}

void config_load(void) {
  esp_err_t e = nvs_flash_init();
  if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) { nvs_flash_erase(); nvs_flash_init(); }
  nvs_handle_t h;
  if (nvs_open("pharos", NVS_READONLY, &h) == ESP_OK) {
    get(h, "ssid", g_config.ssid, sizeof g_config.ssid);
    get(h, "wpass", g_config.wifi_pass, sizeof g_config.wifi_pass);
    get(h, "code", g_config.code, sizeof g_config.code);
    get(h, "name", g_config.name, sizeof g_config.name);
    nvs_close(h);
  }
  if (!g_config.name[0]) {
    uint8_t mac[6]; esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(g_config.name, sizeof g_config.name, "pharos-stick-%02x%02x", mac[4], mac[5]);
  }
}

bool config_save(void) {
  nvs_handle_t h;
  if (nvs_open("pharos", NVS_READWRITE, &h) != ESP_OK) return false;
  bool ok = nvs_set_str(h, "ssid", g_config.ssid) == ESP_OK && nvs_set_str(h, "wpass", g_config.wifi_pass) == ESP_OK &&
            nvs_set_str(h, "code", g_config.code) == ESP_OK && nvs_set_str(h, "name", g_config.name) == ESP_OK &&
            nvs_commit(h) == ESP_OK;
  nvs_close(h);
  return ok;
}

void config_reset(void) {
  nvs_handle_t h;
  if (nvs_open("pharos", NVS_READWRITE, &h) == ESP_OK) { nvs_erase_all(h); nvs_commit(h); nvs_close(h); }
  esp_restart();
}
