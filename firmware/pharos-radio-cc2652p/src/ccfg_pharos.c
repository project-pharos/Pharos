/* CCFG des Pharos-Funksticks (TI CC2652P, SONOFF ZBDongle-P): ROM-Bootloader BLEIBT AN, Backdoor DIO15 aktiv low,
 * damit Pharos die Firmware jederzeit ohne Programmiergeraet ueber USB (CP2102N, DTR/RTS) wieder aufspielen kann.
 * Die SDK-Vorlage schaltet den Bootloader ab - pharos/air/tibsl.py lehnt solche Abbilder ab.
 *
 * Takt und Versorgung sind Eigenschaften der Platine, nicht des Programms. Die Werte stehen im Konfigurationsbereich
 * des Chips (CCFG) und sind so gewaehlt, wie der Stick ausgeliefert wird (MODE_CONF FDB9C13A, MODE_CONF_1 FFC00010):
 * Quarz-Kapazitaet um -63 getrimmt (ohne lief die Uhr -126 ppm gegen den nRF-Stick), DC/DC aus (LDO), VDDR erzwungen
 * hoch (TI CCFG_FORCE_VDDR_HH, fuer den 20-dBm-Verstaerker). */
#define SET_CCFG_BL_CONFIG_BOOTLOADER_ENABLE  0xC5
#define SET_CCFG_BL_CONFIG_BL_LEVEL           0x0
#define SET_CCFG_BL_CONFIG_BL_PIN_NUMBER      0x0F
#define SET_CCFG_BL_CONFIG_BL_ENABLE          0xC5
#define CCFG_FORCE_VDDR_HH                    1
#define SET_CCFG_MODE_CONF_DCDC_RECHARGE      0x1
#define SET_CCFG_MODE_CONF_DCDC_ACTIVE        0x1
#define SET_CCFG_MODE_CONF_XOSC_CAP_MOD       0x0
#define SET_CCFG_MODE_CONF_XOSC_CAPARRAY_DELTA 0xC1
#include <startup_files/ccfg.c>
