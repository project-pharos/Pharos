/* The stick's own page and what Pharos uses to update it.

   Everything that changes something is signed: X-Answer = HMAC-SHA256(access code, nonce \n path \n SHA-256 of the body).
   The access code itself crosses the network only when it is set. */
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "app.h"
#include "esp_app_desc.h"
#include "esp_http_server.h"
#include "esp_image_format.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "mbedtls/md.h"
#include "mbedtls/sha256.h"

#define CODE_MIN   8
#define NONCES     8
#define NONCE_MS   60000

extern const char page_start[] asm("_binary_page_html_start");
static struct { char text[33]; int64_t until; } s_nonce[NONCES];
static int s_next;

static void hex(char *out, const uint8_t *in, size_t n) { for (size_t i = 0; i < n; i++) sprintf(out + 2 * i, "%02x", in[i]); }

void random_hex(char *out, size_t bytes) {
  uint8_t b[32];
  if (bytes > sizeof b) bytes = sizeof b;
  esp_fill_random(b, bytes);
  hex(out, b, bytes);
}

bool same_text(const char *a, const char *b) {
  size_t n = strlen(a);
  if (n != strlen(b)) return false;
  uint8_t d = 0;
  for (size_t i = 0; i < n; i++) d |= a[i] ^ b[i];
  return !d;
}

bool code_answer(const char *text, char out[65]) {
  uint8_t mac[32];
  if (!g_config.code[0]) return false;
  if (mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const uint8_t *)g_config.code, strlen(g_config.code),
                      (const uint8_t *)text, strlen(text), mac)) return false;
  hex(out, mac, 32);
  return true;
}

static esp_err_t fail(httpd_req_t *q, const char *status, const char *why) {
  char b[128];
  httpd_resp_set_status(q, status);
  httpd_resp_set_type(q, "application/json");
  httpd_resp_set_hdr(q, "Connection", "close");
  snprintf(b, sizeof b, "{\"ok\":false,\"error\":\"%s\"}", why);
  httpd_resp_sendstr(q, b);
  return ESP_FAIL;                               /* closes the connection: a body may still be on its way */
}

static esp_err_t fine(httpd_req_t *q) {
  httpd_resp_set_type(q, "application/json");
  return httpd_resp_sendstr(q, "{\"ok\":true}");
}

/* Checks the signature over the announced digest.  The caller compares the digest with the body it receives. */
static bool signed_request(httpd_req_t *q, char digest[65]) {
  char nonce[33], answer[65], want[65], text[200];
  if (httpd_req_get_hdr_value_str(q, "X-Nonce", nonce, sizeof nonce) || strlen(nonce) != 32 ||
      httpd_req_get_hdr_value_str(q, "X-Digest", digest, 65) || strlen(digest) != 64 ||
      httpd_req_get_hdr_value_str(q, "X-Answer", answer, sizeof answer)) return false;
  bool known = false;
  for (int i = 0; i < NONCES; i++)
    if (s_nonce[i].text[0] && same_text(s_nonce[i].text, nonce)) {
      known = esp_timer_get_time() / 1000 < s_nonce[i].until;
      s_nonce[i].text[0] = 0;                    /* good for one request */
    }
  snprintf(text, sizeof text, "%s\n%.60s\n%s", nonce, q->uri, digest);
  bool ok = known && code_answer(text, want) && same_text(want, answer);
  if (!ok) vTaskDelay(pdMS_TO_TICKS(500));
  else esp_ota_mark_app_valid_cancel_rollback();   /* whoever gets here can also update again: a restart now is no failure */
  return ok;
}

static bool digest_is(mbedtls_sha256_context *c, const char *digest) {
  uint8_t h[32]; char t[65];
  mbedtls_sha256_finish(c, h);
  hex(t, h, 32);
  return same_text(t, digest);
}

static void restart_task(void *arg) { vTaskDelay(pdMS_TO_TICKS(1200)); esp_restart(); }
static void restart_soon(void) { xTaskCreate(restart_task, "restart", 2048, NULL, 5, NULL); }

static esp_err_t get_page(httpd_req_t *q) {
  httpd_resp_set_type(q, "text/html; charset=utf-8");
  httpd_resp_set_hdr(q, "Content-Security-Policy", "default-src 'self' 'unsafe-inline'; frame-ancestors 'none'");
  return httpd_resp_sendstr(q, page_start);
}

static esp_err_t get_status(httpd_req_t *q) {
  char net[420], link[200], out[900];
  net_status(net, sizeof net); bridge_status(link, sizeof link);
  const esp_app_desc_t *a = esp_app_get_description();
  snprintf(out, sizeof out, "{\"device\":\"pharos-link\",\"board\":\"sonoff_dongle_m\",\"name\":\"%s\",\"version\":\"%s\",\"set_up\":%s,"
           "\"uptime_s\":%lld,\"free_memory\":%lu,%s,\"link\":{\"port\":%d,%s}}", g_config.name, a->version,
           g_config.code[0] ? "true" : "false", esp_timer_get_time() / 1000000, (unsigned long)esp_get_free_heap_size(),
           net, LINK_PORT, link);
  httpd_resp_set_type(q, "application/json");
  httpd_resp_set_hdr(q, "Cache-Control", "no-store");
  return httpd_resp_sendstr(q, out);
}

static esp_err_t get_nonce(httpd_req_t *q) {
  char out[64];
  int i = s_next++ % NONCES;
  random_hex(s_nonce[i].text, 16);
  s_nonce[i].until = esp_timer_get_time() / 1000 + NONCE_MS;
  snprintf(out, sizeof out, "{\"nonce\":\"%s\"}", s_nonce[i].text);
  httpd_resp_set_type(q, "application/json");
  httpd_resp_set_hdr(q, "Cache-Control", "no-store");
  return httpd_resp_sendstr(q, out);
}

static int nibble(char c) { return isdigit((unsigned char)c) ? c - '0' : isxdigit((unsigned char)c) ? tolower((unsigned char)c) - 'a' + 10 : -1; }

/* Takes a form field.  1: there and good, 0: not there, -1: too long or damaged. */
static int field(const char *body, const char *key, char *out, size_t size) {
  size_t kl = strlen(key), n = 0;
  const char *p = body;
  while (p && !(strncmp(p, key, kl) == 0 && p[kl] == '=')) { p = strchr(p, '&'); if (p) p++; }
  if (!p) return 0;
  for (p += kl + 1; *p && *p != '&'; p++) {
    char c = *p;
    if (c == '+') c = ' ';
    else if (c == '%') {
      int a = nibble(p[1]), b = a < 0 ? -1 : nibble(p[2]);
      if (b < 0) return -1;
      c = a << 4 | b; p += 2;
      if (!c) return -1;
    }
    if (n + 1 >= size) return -1;
    out[n++] = c;
  }
  out[n] = 0;
  return 1;
}

static bool good_name(const char *s) {
  size_t n = strlen(s);
  if (!n || n > 31 || s[0] == '-' || s[n - 1] == '-') return false;
  for (; *s; s++) if (!islower((unsigned char)*s) && !isdigit((unsigned char)*s) && *s != '-') return false;
  return true;
}

static bool good_code(const char *s) {           /* it is also the password of the setup network */
  size_t n = strlen(s);
  if (n < CODE_MIN || n > 63) return false;
  for (; *s; s++) if (*s < 32 || *s > 126) return false;
  return true;
}

/* Settings: ssid, wifi_pass, code, name; fields that are missing keep their value. */
static esp_err_t post_settings(httpd_req_t *q) {
  char body[700], digest[65] = "";
  bool fresh = !g_config.code[0];
  if (q->content_len >= sizeof body) return fail(q, "400 Bad Request", "too_long");
  if (!fresh && !signed_request(q, digest)) return fail(q, "403 Forbidden", "wrong_code");
  size_t n = 0;
  while (n < q->content_len) { int k = httpd_req_recv(q, body + n, q->content_len - n); if (k <= 0) return ESP_FAIL; n += k; }
  body[n] = 0;
  if (!fresh) {
    mbedtls_sha256_context c; mbedtls_sha256_init(&c); mbedtls_sha256_starts(&c, 0); mbedtls_sha256_update(&c, (uint8_t *)body, n);
    bool ok = digest_is(&c, digest); mbedtls_sha256_free(&c);
    if (!ok) return fail(q, "403 Forbidden", "wrong_code");
  }
  config_t_ next = g_config;
  int code = field(body, "code", next.code, sizeof next.code), name = field(body, "name", next.name, sizeof next.name);
  int ssid = field(body, "ssid", next.ssid, sizeof next.ssid), pass = field(body, "wifi_pass", next.wifi_pass, sizeof next.wifi_pass);
  if ((fresh && code != 1) || (code && (code < 0 || !good_code(next.code)))) return fail(q, "400 Bad Request", "bad_code");
  if (name && (name < 0 || !good_name(next.name))) return fail(q, "400 Bad Request", "bad_name");
  size_t pl = strlen(next.wifi_pass);
  if (ssid < 0 || pass < 0 || (pl && pl < 8)) return fail(q, "400 Bad Request", "bad_wifi");
  config_t_ before = g_config;
  g_config = next;
  if (!config_save()) { g_config = before; return fail(q, "500 Internal Server Error", "not_saved"); }
  fine(q);
  restart_soon();
  return ESP_OK;
}

static esp_err_t get_scan(httpd_req_t *q) {
  static char out[5400];
  char digest[65];
  if (g_config.code[0] && !signed_request(q, digest)) return fail(q, "403 Forbidden", "wrong_code");
  net_scan(out, sizeof out);
  httpd_resp_set_type(q, "application/json");
  return httpd_resp_sendstr(q, out);
}

/* Only tells whether the access code is right. */
static esp_err_t get_check(httpd_req_t *q) {
  char digest[65];
  return g_config.code[0] && !signed_request(q, digest) ? fail(q, "403 Forbidden", "wrong_code") : fine(q);
}

/* A new version of this program.  Written to the idle half of the memory; started only when it is complete. */
static esp_err_t post_update(httpd_req_t *q) {
  static uint8_t buf[2048];
  char digest[65];
  if (!signed_request(q, digest)) return fail(q, "403 Forbidden", "wrong_code");
  const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
  const size_t head = sizeof(esp_image_header_t) + sizeof(esp_image_segment_header_t) + sizeof(esp_app_desc_t);
  if (!part || q->content_len < 65536 || q->content_len > part->size) return fail(q, "400 Bad Request", "wrong_size");
  esp_ota_handle_t ota = 0;
  mbedtls_sha256_context c; mbedtls_sha256_init(&c); mbedtls_sha256_starts(&c, 0);
  size_t done = 0, fill = 0;
  const char *why = NULL;
  int silent = 0;
  while (done < q->content_len && !why) {
    size_t want = q->content_len - done - fill;
    if (want > sizeof buf - fill) want = sizeof buf - fill;
    int n = httpd_req_recv(q, (char *)buf + fill, want);
    if (n == HTTPD_SOCK_ERR_TIMEOUT && ++silent < 4) continue;
    if (n <= 0) { why = "interrupted"; break; }
    silent = 0; fill += n;
    if (!ota) {
      if (fill < head) continue;
      esp_app_desc_t d; memcpy(&d, buf + head - sizeof d, sizeof d);
      if (buf[0] != ESP_IMAGE_HEADER_MAGIC || d.magic_word != ESP_APP_DESC_MAGIC_WORD ||
          strncmp(d.project_name, esp_app_get_description()->project_name, sizeof d.project_name)) { why = "not_for_this_stick"; break; }
      if (esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &ota) != ESP_OK) { ota = 0; why = "write_failed"; break; }
    }
    mbedtls_sha256_update(&c, buf, fill);
    if (esp_ota_write(ota, buf, fill) != ESP_OK) why = "write_failed";
    done += fill; fill = 0;
  }
  bool same = digest_is(&c, digest);
  mbedtls_sha256_free(&c);
  if (!why && !same) why = "damaged";
  if (why) { if (ota) esp_ota_abort(ota); return fail(q, "400 Bad Request", why); }
  if (esp_ota_end(ota) != ESP_OK) return fail(q, "400 Bad Request", "damaged");
  if (esp_ota_set_boot_partition(part) != ESP_OK) return fail(q, "500 Internal Server Error", "write_failed");
  fine(q);
  restart_soon();
  return ESP_OK;
}

static const char NOTHING[] = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";     /* SHA-256 of an empty body */

static bool signed_empty(httpd_req_t *q) {
  char digest[65];
  return !q->content_len && signed_request(q, digest) && same_text(digest, NOTHING);
}

static esp_err_t post_restart(httpd_req_t *q) {
  if (!signed_empty(q)) return fail(q, "403 Forbidden", "wrong_code");
  fine(q);
  restart_soon();
  return ESP_OK;
}

static esp_err_t post_radio(httpd_req_t *q) {    /* user_ctx: into its bootloader or just start again */
  if (!signed_empty(q)) return fail(q, "403 Forbidden", "wrong_code");
  radio_reset(q->user_ctx != NULL);
  return fine(q);
}

static esp_err_t elsewhere(httpd_req_t *q, httpd_err_code_t e) {
  if (!net_setup_open()) { httpd_resp_set_status(q, "404 Not Found"); return httpd_resp_sendstr(q, "404"); }
  httpd_resp_set_status(q, "302 Found");
  httpd_resp_set_hdr(q, "Location", "http://" SETUP_ADDRESS "/");
  return httpd_resp_send(q, NULL, 0);
}

void web_start(void) {
  httpd_config_t c = HTTPD_DEFAULT_CONFIG();
  c.stack_size = 8192; c.max_uri_handlers = 12; c.lru_purge_enable = true; c.max_open_sockets = 5; c.recv_wait_timeout = 8;
  httpd_handle_t h;
  if (httpd_start(&h, &c) != ESP_OK) return;
  const httpd_uri_t all[] = {
    { "/", HTTP_GET, get_page, NULL }, { "/api/status", HTTP_GET, get_status, NULL }, { "/api/nonce", HTTP_GET, get_nonce, NULL },
    { "/api/scan", HTTP_GET, get_scan, NULL }, { "/api/check", HTTP_GET, get_check, NULL }, { "/api/settings", HTTP_POST, post_settings, NULL },
    { "/api/update", HTTP_POST, post_update, NULL }, { "/api/restart", HTTP_POST, post_restart, NULL },
    { "/api/radio/restart", HTTP_POST, post_radio, NULL }, { "/api/radio/bootloader", HTTP_POST, post_radio, (void *)1 } };
  for (size_t i = 0; i < sizeof all / sizeof all[0]; i++) httpd_register_uri_handler(h, &all[i]);
  httpd_register_err_handler(h, HTTPD_404_NOT_FOUND, elsewhere);
}
