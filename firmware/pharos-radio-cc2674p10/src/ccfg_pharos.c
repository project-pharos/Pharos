/* CCFG des Pharos-Funksticks (TI CC2674P10, SONOFF Dongle-MP10): ROM-Bootloader BLEIBT AN, Backdoor DIO15 aktiv low,
 * damit Pharos die Firmware jederzeit ueber den ESP32-S3 wieder aufspielen kann. */
#define SET_CCFG_BL_CONFIG_BOOTLOADER_ENABLE  0xC5
#define SET_CCFG_BL_CONFIG_BL_LEVEL           0x0
#define SET_CCFG_BL_CONFIG_BL_PIN_NUMBER      0x0F
#define SET_CCFG_BL_CONFIG_BL_ENABLE          0xC5
/* Quarz und Speicherschutz wie in der Firmware des Herstellers. */
#define SET_CCFG_MODE_CONF_XOSC_CAP_MOD           0x0
#define SET_CCFG_MODE_CONF_XOSC_CAPARRAY_DELTA    0xD5
#define SET_CCFG_TRUSTZONE_FLASH_CFG_NSADDR_BOUNDARY  0x1
#include <startup_files/ccfg.c>
