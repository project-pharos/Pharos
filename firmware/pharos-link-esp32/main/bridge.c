/* Carries the bytes of the radio chip either to the network (while Pharos is connected there) or to USB. */
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "app.h"
#include "esp_app_desc.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/sockets.h"

static volatile int s_client = -1;
static volatile bool s_lost;                     /* sending failed: the connection has to go */
static uint32_t s_sessions, s_refused, s_to_radio, s_from_radio;
static SemaphoreHandle_t s_lock;                 /* the socket is not closed while the other task sends */

bool bridge_busy(void) { return s_client >= 0; }

static bool send_all(int fd, const uint8_t *d, int n) {
  while (n > 0) { int k = send(fd, d, n, 0); if (k <= 0) return false; d += k; n -= k; }
  return true;
}

static void from_radio(void *arg) {
  static uint8_t buf[1024];
  for (;;) {
    int n = radio_read(buf, sizeof buf, 100);
    if (n <= 0) continue;
    s_from_radio += n;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (s_client >= 0) { if (!s_lost && !send_all(s_client, buf, n)) s_lost = true; }
    else usb_port_write(buf, n);
    xSemaphoreGive(s_lock);
  }
}

static void from_usb(const uint8_t *data, int n) {
  if (s_client < 0) { s_to_radio += n; radio_write(data, n); }
}

static bool read_line(int fd, char *out, int size) {
  int n = 0;
  while (n < size - 1) {
    char c;
    if (recv(fd, &c, 1, 0) != 1) return false;
    if (c == '\n') { out[n] = 0; return true; }
    out[n++] = c;
  }
  return false;
}

/* "PHAROS-LINK 1 <nonce> <version>" -> HMAC of the nonce -> "OK".  Without an access code nobody gets in. */
static bool admit(int fd) {
  char nonce[33], want[65], line[96];
  struct timeval t = { .tv_sec = 3 };
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &t, sizeof t);
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &t, sizeof t);
  if (!g_config.code[0]) { send(fd, "PHAROS-LINK 1 SETUP\n", 20, 0); return false; }
  random_hex(nonce, 16);
  int n = snprintf(line, sizeof line, "PHAROS-LINK 1 %s %.30s\n", nonce, esp_app_get_description()->version);
  if (!send_all(fd, (uint8_t *)line, n) || !read_line(fd, line, sizeof line)) return false;
  if (!code_answer(nonce, want) || !same_text(want, line)) {
    s_refused++;
    vTaskDelay(pdMS_TO_TICKS(1000));
    send(fd, "NO\n", 3, 0);
    return false;
  }
  return send_all(fd, (const uint8_t *)"OK\n", 3);
}

static void set(int fd, int level, int name, int v) { setsockopt(fd, level, name, &v, sizeof v); }

static void network(void *arg) {
  static uint8_t buf[1024];
  int ls = -1;
  for (;;) {
    if (ls < 0) {
      ls = socket(AF_INET, SOCK_STREAM, 0);
      struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(LINK_PORT), .sin_addr.s_addr = INADDR_ANY };
      if (ls >= 0) set(ls, SOL_SOCKET, SO_REUSEADDR, 1);
      if (ls < 0 || bind(ls, (struct sockaddr *)&a, sizeof a) || listen(ls, 2)) {
        if (ls >= 0) close(ls);
        ls = -1; vTaskDelay(pdMS_TO_TICKS(1000)); continue;
      }
    }
    fd_set r; FD_ZERO(&r); FD_SET(ls, &r);
    int cl = s_client, top = ls;
    if (cl >= 0) { FD_SET(cl, &r); if (cl > top) top = cl; }
    struct timeval t = { .tv_usec = 500000 };
    int got = select(top + 1, &r, NULL, NULL, &t);
    bool gone = s_lost;
    if (got > 0 && cl >= 0 && FD_ISSET(cl, &r)) {
      int n = recv(cl, buf, sizeof buf, 0);
      if (n > 0) { s_to_radio += n; radio_write(buf, n); }
      else if (n == 0 || (errno != EAGAIN && errno != EWOULDBLOCK)) gone = true;
    }
    if (cl >= 0 && gone) {
      xSemaphoreTake(s_lock, portMAX_DELAY);
      s_client = -1; s_lost = false; close(cl);
      xSemaphoreGive(s_lock);
    }
    if (got > 0 && FD_ISSET(ls, &r)) {
      int fd = accept(ls, NULL, NULL);
      if (fd < 0) continue;
      if (s_client >= 0) { send(fd, "PHAROS-LINK 1 BUSY\n", 19, MSG_DONTWAIT); close(fd); continue; }
      set(fd, IPPROTO_TCP, TCP_NODELAY, 1);
      set(fd, SOL_SOCKET, SO_KEEPALIVE, 1);
      set(fd, IPPROTO_TCP, TCP_KEEPIDLE, 5); set(fd, IPPROTO_TCP, TCP_KEEPINTVL, 2); set(fd, IPPROTO_TCP, TCP_KEEPCNT, 3);
      if (!admit(fd)) { close(fd); continue; }
      s_sessions++;
      xSemaphoreTake(s_lock, portMAX_DELAY); s_client = fd; xSemaphoreGive(s_lock);
    }
  }
}

void bridge_start(void) {
  s_lock = xSemaphoreCreateMutex();
  usb_port_start(from_usb);
  xTaskCreatePinnedToCore(from_radio, "from_radio", 4096, NULL, 12, NULL, 1);
  xTaskCreatePinnedToCore(network, "bridge", 6144, NULL, 11, NULL, 1);
}

void bridge_status(char *out, size_t size) {
  snprintf(out, size, "\"connected\":%s,\"sessions\":%lu,\"refused\":%lu,\"to_radio\":%lu,\"from_radio\":%lu",
           bridge_busy() ? "true" : "false", (unsigned long)s_sessions, (unsigned long)s_refused,
           (unsigned long)s_to_radio, (unsigned long)s_from_radio);
}
