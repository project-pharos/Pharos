/* CCFG des Pharos-Funksticks (TI CC2674P10, SONOFF Dongle-MP10): ROM-Bootloader BLEIBT AN, Backdoor DIO15 aktiv low,
 * damit Pharos die Firmware jederzeit ueber den ESP32-S3 wieder aufspielen kann. */
#define SET_CCFG_BL_CONFIG_BOOTLOADER_ENABLE  0xC5
#define SET_CCFG_BL_CONFIG_BL_LEVEL           0x0
#define SET_CCFG_BL_CONFIG_BL_PIN_NUMBER      0x0F
#define SET_CCFG_BL_CONFIG_BL_ENABLE          0xC5
#include <startup_files/ccfg.c>
