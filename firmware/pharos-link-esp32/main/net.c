/* Ethernet first, Wi-Fi only without it (it shares the band with the modules), and a network of our own for the setup. */
#include <stdio.h>
#include <string.h>
#include "app.h"
#include "driver/gpio.h"
#include "esp_eth.h"
#include "esp_event.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "mdns.h"
#if CONFIG_IDF_TARGET_ESP32S3
#include "driver/spi_master.h"
#include "esp_eth_mac_ch390.h"
#include "esp_eth_phy_ch390.h"
#endif

#define SETUP_MS     600000      /* after the button */
#define LOST_MS      120000      /* without any network the setup network opens by itself */

static esp_netif_t *s_eth, *s_sta, *s_ap;
static volatile bool s_eth_ip, s_sta_ip, s_reload, s_scanning;
static volatile int64_t s_setup_until;
static bool s_ap_on, s_sta_on;

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }
bool net_up(void) { return s_eth_ip || s_sta_ip; }
bool net_setup_open(void) { return s_ap_on; }
void net_open_setup(void) { s_setup_until = now_ms() + SETUP_MS; }
void net_wifi_changed(void) { s_reload = true; }

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
  if (base == IP_EVENT) {
    if (id == IP_EVENT_ETH_GOT_IP) s_eth_ip = true;
    if (id == IP_EVENT_ETH_LOST_IP) s_eth_ip = false;
    if (id == IP_EVENT_STA_GOT_IP) s_sta_ip = true;
    if (id == IP_EVENT_STA_LOST_IP) s_sta_ip = false;
  } else if (base == ETH_EVENT && id == ETHERNET_EVENT_DISCONNECTED) s_eth_ip = false;
  else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) s_sta_ip = false;
}

#if CONFIG_IDF_TARGET_ESP32
static esp_eth_handle_t ethernet_chip(void) {    /* IP101 behind the MAC of the ESP32 */
  gpio_config_t p = { .pin_bit_mask = 1ULL << PIN_ETH_POWER, .mode = GPIO_MODE_OUTPUT };
  gpio_config(&p); gpio_set_level(PIN_ETH_POWER, 1); vTaskDelay(pdMS_TO_TICKS(50));
  eth_mac_config_t mc = ETH_MAC_DEFAULT_CONFIG();
  eth_phy_config_t pc = ETH_PHY_DEFAULT_CONFIG();
  eth_esp32_emac_config_t ec = ETH_ESP32_EMAC_DEFAULT_CONFIG();
  ec.smi_gpio.mdc_num = PIN_ETH_MDC; ec.smi_gpio.mdio_num = PIN_ETH_MDIO;
  ec.clock_config.rmii.clock_mode = EMAC_CLK_EXT_IN; ec.clock_config.rmii.clock_gpio = EMAC_CLK_IN_GPIO;
  pc.phy_addr = ETH_PHY_ADDR; pc.reset_gpio_num = -1;
  esp_eth_config_t cfg = ETH_DEFAULT_CONFIG(esp_eth_mac_new_esp32(&ec, &mc), esp_eth_phy_new_ip101(&pc));
  esp_eth_handle_t h = NULL;
  return esp_eth_driver_install(&cfg, &h) == ESP_OK ? h : NULL;
}
#else
static esp_eth_handle_t ethernet_chip(void) {    /* CH390 with its own MAC, on SPI */
  gpio_config_t p = { .pin_bit_mask = 1ULL << PIN_ETH_RESET, .mode = GPIO_MODE_OUTPUT };
  gpio_config(&p); gpio_set_level(PIN_ETH_RESET, 0); vTaskDelay(pdMS_TO_TICKS(10));
  gpio_set_level(PIN_ETH_RESET, 1); vTaskDelay(pdMS_TO_TICKS(50));
  spi_bus_config_t bus = { .sclk_io_num = PIN_ETH_SCLK, .mosi_io_num = PIN_ETH_MOSI, .miso_io_num = PIN_ETH_MISO,
                           .quadwp_io_num = -1, .quadhd_io_num = -1 };
  if (spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO) != ESP_OK || gpio_install_isr_service(0) != ESP_OK) return NULL;
  spi_device_interface_config_t dev = { .mode = 0, .clock_speed_hz = ETH_SPI_HZ, .queue_size = 16, .spics_io_num = PIN_ETH_CS };
  eth_ch390_config_t ec = ETH_CH390_DEFAULT_CONFIG(SPI2_HOST, &dev);
  ec.int_gpio_num = PIN_ETH_INT;
  eth_mac_config_t mc = ETH_MAC_DEFAULT_CONFIG();
  mc.rx_task_stack_size = 4096;
  eth_phy_config_t pc = ETH_PHY_DEFAULT_CONFIG();
  pc.reset_gpio_num = -1;
  esp_eth_config_t cfg = ETH_DEFAULT_CONFIG(esp_eth_mac_new_ch390(&ec, &mc), esp_eth_phy_new_ch390(&pc));
  esp_eth_handle_t h = NULL;
  if (esp_eth_driver_install(&cfg, &h) != ESP_OK) return NULL;
  uint8_t mac[6];                                /* the address the ESP32 reserves for a network cable */
  if (esp_read_mac(mac, ESP_MAC_ETH) == ESP_OK) esp_eth_ioctl(h, ETH_CMD_S_MAC_ADDR, mac);
  return h;
}
#endif

static void ethernet_start(void) {
  esp_netif_inherent_config_t base = ESP_NETIF_INHERENT_DEFAULT_ETH();
  base.route_prio = 128;                         /* above Wi-Fi */
  esp_netif_config_t nc = { .base = &base, .stack = ESP_NETIF_NETSTACK_DEFAULT_ETH };
  s_eth = esp_netif_new(&nc);
  esp_netif_set_hostname(s_eth, g_config.name);
  esp_eth_handle_t h = ethernet_chip();
  if (!h) return;
  esp_netif_attach(s_eth, esp_eth_new_netif_glue(h));
  esp_eth_start(h);
}

static void wifi_apply(bool sta, bool ap) {
  wifi_mode_t mode = sta && ap ? WIFI_MODE_APSTA : sta ? WIFI_MODE_STA : ap ? WIFI_MODE_AP : WIFI_MODE_NULL;
  esp_wifi_stop();
  s_sta_ip = false; s_sta_on = sta; s_ap_on = ap;
  if (mode == WIFI_MODE_NULL) return;
  esp_wifi_set_mode(mode);
  if (ap) {                                      /* open until an access code exists, protected with it afterwards */
    wifi_config_t c = { .ap = { .channel = 1, .max_connection = 3 } };
    snprintf((char *)c.ap.ssid, sizeof c.ap.ssid, "%.31s", g_config.name);
    c.ap.ssid_len = strlen((char *)c.ap.ssid);
    c.ap.authmode = g_config.code[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    strlcpy((char *)c.ap.password, g_config.code, sizeof c.ap.password);
    esp_wifi_set_config(WIFI_IF_AP, &c);
  }
  if (sta) {
    wifi_config_t c = { 0 };
    memcpy(c.sta.ssid, g_config.ssid, strnlen(g_config.ssid, 32));
    memcpy(c.sta.password, g_config.wifi_pass, strnlen(g_config.wifi_pass, 64));
    c.sta.threshold.authmode = g_config.wifi_pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    c.sta.pmf_cfg.capable = true;
    esp_wifi_set_config(WIFI_IF_STA, &c);
  }
  esp_wifi_start();
  esp_wifi_set_ps(WIFI_PS_NONE);                 /* the radio protocol needs short ways */
  if (sta) esp_wifi_connect();
}

/* Every name leads to the setup page, so that phones open it by themselves. */
static void setup_names(void *arg) {
  static uint8_t m[512];
  int s = socket(AF_INET, SOCK_DGRAM, 0);
  struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(53), .sin_addr.s_addr = inet_addr(SETUP_ADDRESS) };
  while (s >= 0 && bind(s, (struct sockaddr *)&a, sizeof a)) vTaskDelay(pdMS_TO_TICKS(2000));
  for (;;) {
    struct sockaddr_in from; socklen_t fl = sizeof from;
    int n = recvfrom(s, m, sizeof m - 16, 0, (struct sockaddr *)&from, &fl);
    if (n < 17) { if (n < 0) vTaskDelay(pdMS_TO_TICKS(500)); continue; }
    if (!s_ap_on || m[2] & 0x80 || m[4] || m[5] != 1) continue;
    int q = 12;
    while (q < n && m[q]) q += m[q] + 1;
    if (q + 5 > n) continue;
    bool v4 = m[q + 1] == 0 && m[q + 2] == 1;
    int end = q + 5;
    m[2] = 0x84; m[3] = 0; m[6] = 0; m[7] = v4; memset(m + 8, 0, 4);
    if (v4) {
      static const uint8_t r[12] = { 0xC0, 12, 0, 1, 0, 1, 0, 0, 0, 10, 0, 4 };
      memcpy(m + end, r, 12); uint32_t ip = inet_addr(SETUP_ADDRESS); memcpy(m + end + 12, &ip, 4); end += 16;
    }
    sendto(s, m, end, 0, (struct sockaddr *)&from, fl);
  }
}

static void keeper(void *arg) {
  int64_t last_up = now_ms(), last_try = 0;
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(500));
    int64_t t = now_ms();
    if (net_up()) last_up = t;
    if (s_scanning) continue;
    bool have = g_config.ssid[0], fresh = !g_config.code[0];
    bool sta = have && !s_eth_ip;
    bool ap = t < s_setup_until || (fresh && !net_up() && t > 8000) || (t - last_up > LOST_MS);
    if (s_reload || sta != s_sta_on || ap != s_ap_on) {
      if (s_reload) vTaskDelay(pdMS_TO_TICKS(700));        /* let the answer to the browser out first */
      s_reload = false; wifi_apply(sta, ap); last_try = t;
    } else if (sta && !s_sta_ip && t - last_try > 10000) { last_try = t; esp_wifi_connect(); }
  }
}

void net_start(void) {
  s_sta = esp_netif_create_default_wifi_sta();
  s_ap = esp_netif_create_default_wifi_ap();
  esp_netif_set_hostname(s_sta, g_config.name);
  wifi_init_config_t wc = WIFI_INIT_CONFIG_DEFAULT();
  wc.nvs_enable = false;                         /* the settings are kept in one place only */
  esp_wifi_init(&wc);
  esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
  esp_event_handler_register(ETH_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
  esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, on_event, NULL);
  ethernet_start();
  if (mdns_init() == ESP_OK) {
    mdns_hostname_set(g_config.name);
    mdns_service_add(NULL, "_http", "_tcp", 80, NULL, 0);
    mdns_service_add(NULL, "_pharos-link", "_tcp", LINK_PORT, NULL, 0);
  }
  xTaskCreate(keeper, "net", 4096, NULL, 5, NULL);
  xTaskCreate(setup_names, "names", 3072, NULL, 4, NULL);
}

static void quoted(char *out, size_t size, const char *in) {      /* for JSON; everything outside of ASCII stays as it is */
  size_t n = 0;
  for (; *in && n + 7 < size; in++) {
    unsigned char c = *in;
    if (c == '"' || c == '\\') { out[n++] = '\\'; out[n++] = c; }
    else if (c < 32 || c == 127) n += snprintf(out + n, size - n, "\\u%04x", c);
    else out[n++] = c;
  }
  out[n] = 0;
}

void net_status(char *out, size_t size) {
  char eth[16] = "", sta[16] = "", ssid[200];
  esp_netif_ip_info_t ip;
  if (s_eth_ip && esp_netif_get_ip_info(s_eth, &ip) == ESP_OK) esp_ip4addr_ntoa(&ip.ip, eth, sizeof eth);
  if (s_sta_ip && esp_netif_get_ip_info(s_sta, &ip) == ESP_OK) esp_ip4addr_ntoa(&ip.ip, sta, sizeof sta);
  wifi_ap_record_t r = { 0 };
  if (s_sta_ip) esp_wifi_sta_get_ap_info(&r);
  quoted(ssid, sizeof ssid, g_config.ssid);
  snprintf(out, size, "\"ethernet\":\"%s\",\"wifi\":\"%s\",\"ssid\":\"%s\",\"rssi\":%d,\"setup_network\":%s",
           eth, sta, ssid, s_sta_ip ? r.rssi : 0, s_ap_on ? "true" : "false");
}

int net_scan(char *out, size_t size) {
  s_scanning = true;
  bool off = !s_sta_on && !s_ap_on;
  if (off) { esp_wifi_set_mode(WIFI_MODE_STA); esp_wifi_start(); }
  else if (!s_sta_on) esp_wifi_set_mode(WIFI_MODE_APSTA);
  wifi_scan_config_t sc = { 0 };
  static wifi_ap_record_t rec[40];
  uint16_t count = 0;
  size_t n = snprintf(out, size, "[");
  if (esp_wifi_scan_start(&sc, true) == ESP_OK) { count = 40; esp_wifi_scan_get_ap_records(&count, rec); }
  for (int i = 0; i < count && n + 260 < size; i++) {
    char name[200];
    bool shown = !rec[i].ssid[0];                /* the strongest comes first; one entry for each name is enough */
    for (int k = 0; k < i && !shown; k++) shown = !strcmp((char *)rec[k].ssid, (char *)rec[i].ssid);
    if (shown) continue;
    quoted(name, sizeof name, (char *)rec[i].ssid);
    n += snprintf(out + n, size - n, "%s{\"ssid\":\"%s\",\"rssi\":%d,\"channel\":%d,\"open\":%s}", n > 1 ? "," : "",
                  name, rec[i].rssi, rec[i].primary, rec[i].authmode == WIFI_AUTH_OPEN ? "true" : "false");
  }
  n += snprintf(out + n, size - n, "]");
  if (off) esp_wifi_stop(); else if (!s_sta_on) esp_wifi_set_mode(WIFI_MODE_AP);
  s_scanning = false;
  return n;
}
