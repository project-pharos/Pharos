/* Kennung der Anwendung fuer den Gecko-Bootloader (Vektor 13 zeigt darauf). Ohne Signatur: der Bootloader dieses
 * Sticks verlangt keine. */
#include <stdint.h>
#include <stddef.h>
typedef struct {
  uint8_t magic[16];
  uint32_t struct_version, signature_type, signature_location;
  uint32_t app_type, app_version, app_capabilities;
  uint8_t product_id[16];
  const void *cert;
  const uint8_t *long_token;
  uint8_t decrypt_key[16];
} app_properties_t;
extern const uint32_t __image_end__;
__attribute__((used)) const app_properties_t sl_app_properties = {
  .magic = { 0x13, 0xb7, 0x79, 0xfa, 0xc9, 0x25, 0xdd, 0xb7, 0xad, 0xf3, 0xcf, 0xe0, 0xf1, 0xb6, 0x14, 0xb8 },
  .struct_version = 0x0201, .signature_type = 0, .signature_location = (uint32_t)&__image_end__,
  .app_type = 1u << 4 /* MCU */, .app_version = 0x000501, .app_capabilities = 0, .product_id = { 0 },
  .cert = NULL, .long_token = NULL, .decrypt_key = { 0 } };
