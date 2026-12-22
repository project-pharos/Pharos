#include "tusb.h"
#include "nrf.h"
#define USB_VID 0x1209          /* Lokale Entwicklungskennung; Projektzuweisung vor Veroeffentlichung klaeren. */
#define USB_PID 0x7154
tusb_desc_device_t const desc_device = {
  .bLength = sizeof(tusb_desc_device_t), .bDescriptorType = TUSB_DESC_DEVICE, .bcdUSB = 0x0200,
  .bDeviceClass = TUSB_CLASS_MISC, .bDeviceSubClass = MISC_SUBCLASS_COMMON, .bDeviceProtocol = MISC_PROTOCOL_IAD,
  .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE, .idVendor = USB_VID, .idProduct = USB_PID, .bcdDevice = 0x0002,
  .iManufacturer = 1, .iProduct = 2, .iSerialNumber = 3, .bNumConfigurations = 1 };
uint8_t const *tud_descriptor_device_cb(void) { return (uint8_t const *)&desc_device; }

enum { ITF_NUM_CDC = 0, ITF_NUM_CDC_DATA, ITF_NUM_TOTAL };
#define EPNUM_CDC_NOTIF 0x81
#define EPNUM_CDC_OUT   0x02
#define EPNUM_CDC_IN    0x82
#define CONFIG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + TUD_CDC_DESC_LEN)
uint8_t const desc_configuration[] = {
  TUD_CONFIG_DESCRIPTOR(1, ITF_NUM_TOTAL, 0, CONFIG_TOTAL_LEN, 0x00, 100),
  TUD_CDC_DESCRIPTOR(ITF_NUM_CDC, 4, EPNUM_CDC_NOTIF, 8, EPNUM_CDC_OUT, EPNUM_CDC_IN, 64),
};
uint8_t const *tud_descriptor_configuration_cb(uint8_t index) { (void)index; return desc_configuration; }

static char const *string_desc_arr[] = { (const char[]){0x09, 0x04}, "Pharos", "Pharos Radio Sniffer", NULL, "Pharos CDC" };
static uint16_t _desc_str[33];
uint16_t const *tud_descriptor_string_cb(uint8_t index, uint16_t langid) {
  (void)langid; uint8_t n;
  if (index == 0) { memcpy(&_desc_str[1], string_desc_arr[0], 2); n = 1; }
  else if (index == 3) {   /* Seriennummer aus FICR */
    static const char hx[] = "0123456789ABCDEF"; uint32_t id[2] = { NRF_FICR->DEVICEID[1], NRF_FICR->DEVICEID[0] };
    n = 16; for (int i = 0; i < 16; i++) _desc_str[1 + i] = hx[(id[i / 8] >> (28 - 4 * (i % 8))) & 0xF];
  } else {
    if (index >= sizeof(string_desc_arr) / sizeof(string_desc_arr[0]) || !string_desc_arr[index]) return NULL;
    const char *s = string_desc_arr[index]; n = (uint8_t)strlen(s); if (n > 32) n = 32;
    for (uint8_t i = 0; i < n; i++) _desc_str[1 + i] = s[i];
  }
  _desc_str[0] = (uint16_t)((TUSB_DESC_STRING << 8) | (2 * n + 2));
  return _desc_str;
}
