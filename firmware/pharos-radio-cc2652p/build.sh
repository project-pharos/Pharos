#!/usr/bin/env bash
# Baut die Pharos-Funkstick-Firmware fuer TI CC2652P (SONOFF ZBDongle-P) mit dem TI-RF-Treiber (NoRTOS):
#   firmware/pharos-radio-cc2652p/build.sh [ARBEITSORDNER] [AUSGABEORDNER]
# Braucht: git, gcc-arm-none-eabi, libnewlib-arm-none-eabi, python3. Holt aus dem TI SimpleLink Low Power F2 SDK
# (GitHub, Tag unten) nur die noetigen Teile: devices/cc13x2_cc26x2, drivers/{rf,power,dpl,utils,temperature},
# kernel/nortos. Ergebnis: pharos_radio_cc2652p.bin (volles Flash-Abbild inkl. CCFG mit eingeschaltetem ROM-Bootloader)
# + manifest.json. Pharos (pharos.radio.tibsl) prueft vor dem Flashen, dass der Bootloader erreichbar bleibt.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:-$HOME/.cache/pharos-cc26}"
OUTDIR="${2:-$HERE}"
TAG=lpf2-8.33.00.16
SDK_REV=3615ad5d3f4f271258d18a2f5ce1785064ff9a58
PARTS="source/ti/devices/cc13x2_cc26x2 source/ti/drivers/rf source/ti/drivers/power source/ti/drivers/dpl
 source/ti/drivers/utils source/ti/drivers/temperature source/ti/log kernel/nortos"
mkdir -p "$WORK"
if [ ! -d "$WORK/sdk" ]; then
    git clone -q --depth 1 --branch "$TAG" --filter=blob:none --sparse \
        https://github.com/TexasInstruments/simplelink-lowpower-f2-sdk.git "$WORK/sdk"
fi
# shellcheck disable=SC2086
(cd "$WORK/sdk" && git sparse-checkout add $PARTS && \
    git checkout HEAD -- source/ti/devices/DeviceFamily.h source/ti/drivers/Power.h source/ti/drivers/Temperature.h \
                         source/ti/drivers/RF.h 2>/dev/null || true)
SDK="$WORK/sdk"
[ "$(git -C "$SDK" rev-parse HEAD)" = "$SDK_REV" ] || {
    echo "Falscher SDK-Stand im Cache: erwartet $SDK_REV; separaten Arbeitsordner verwenden." >&2
    exit 1
}
DEV="$SDK/source/ti/devices/cc13x2_cc26x2"
OUT="$WORK/build_ti"
mkdir -p "$OUT"
CFLAGS="-mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16 -Os -g -ffunction-sections -fdata-sections \
 -Wall -Wno-unused-function -std=gnu99 -DDeviceFamily_CC26X2 -I$HERE/src -I$SDK/source -I$SDK/kernel/nortos \
 -I$SDK/kernel/nortos/posix -I$DEV"
SRCS="$HERE/src/main.c $HERE/src/ccfg_pharos.c $DEV/rf_patches/rf_patch_cpe_ieee_802_15_4.c
 $SDK/kernel/nortos/startup/startup_cc13x2_cc26x2_gcc.c $SDK/kernel/nortos/NoRTOS.c
 $SDK/source/ti/drivers/rf/RFCC26X2_multiMode.c $SDK/source/ti/drivers/utils/List.c"
for f in ClockPTimer_nortos.c DebugP_nortos.c HwiPCC26XX_nortos.c PowerCC26X2_nortos.c QueueP_nortos.c \
         SemaphoreP_nortos.c SwiP_nortos.c SystemP_nortos.c TimerPCC26XX_nortos.c TimestampPCC26XX_nortos.c \
         MutexP_nortos.c; do SRCS="$SRCS $SDK/kernel/nortos/dpl/$f"; done
for f in PowerCC26X2.c PowerCC26X2_calibrateRCOSC.c PowerCC26X2_calibrateRCOSC_helpers.c PowerCC26X2_helpers.c; do
    [ -f "$SDK/source/ti/drivers/power/$f" ] && SRCS="$SRCS $SDK/source/ti/drivers/power/$f"; done
for f in "$SDK"/source/ti/drivers/temperature/TemperatureCC26X2.c; do [ -f "$f" ] && SRCS="$SRCS $f"; done
# driverlib aus den Quellen (die fertige driverlib.lib liegt nicht im GitHub-SDK); --gc-sections wirft Ungenutztes weg
LIBS=""
for f in "$DEV"/driverlib/*.c; do SRCS="$SRCS $f"; done
# shellcheck disable=SC2086
arm-none-eabi-gcc $CFLAGS $SRCS $LIBS -nostartfiles -Wl,--gc-sections -Wl,-T,"$HERE/src/pharos_nortos.lds" \
    -Wl,-Map,"$OUT/pharos_radio_cc2652p.map" --specs=nano.specs -lc -lgcc -lnosys -o "$OUT/pharos_radio_cc2652p.elf"
arm-none-eabi-size "$OUT/pharos_radio_cc2652p.elf"
arm-none-eabi-objcopy -O binary --gap-fill 0xff --pad-to 0x58000 "$OUT/pharos_radio_cc2652p.elf" "$OUTDIR/pharos_radio_cc2652p.bin"
python3 - "$OUTDIR" <<'PY'
import hashlib, json, struct, sys
p = sys.argv[1] + "/"
b = bytearray(open(p + "pharos_radio_cc2652p.bin", "rb").read())
assert len(b) == 0x58000, len(b)
# CCFG MODE_CONF.VDDR_CAP (Bits 7:0) wie im Auslieferungszustand des Sticks (0x3A); TIs ccfg.c setzt das Feld nicht
mc = 0x58000 - 0x58 + 0x0C
assert b[mc] == 0xFF, "VDDR_CAP schon gesetzt (%02X)" % b[mc]
b[mc] = 0x3A
assert struct.unpack_from("<I", b, mc)[0] == 0xFDB9C13A, "MODE_CONF %08X" % struct.unpack_from("<I", b, mc)[0]
assert struct.unpack_from("<I", b, mc - 0x08)[0] == 0xFFC00010, "MODE_CONF_1"
b = bytes(b)
open(p + "pharos_radio_cc2652p.bin", "wb").write(b)
bl = struct.unpack_from("<I", b, 0x58000 - 0x58 + 0x30)[0]
assert (bl >> 24) == 0xC5 and (bl & 0xFF) == 0xC5 and ((bl >> 8) & 0xFF) == 15, "CCFG: Bootloader nicht an (%08X)" % bl
m = {"file": "pharos_radio_cc2652p.bin", "version": "0.5.1", "name": "Leuchtfeuer", "board": "sonoff_zbdongle_p",
     "chip": "CC2652P", "format": "bin", "flash_size": "0x58000", "bl_config": "%08X" % bl,
     "sha256": hashlib.sha256(b).hexdigest(), "tested": True}
json.dump(m, open(p + "manifest.json", "w"), indent=1)
print("ok", m["file"], m["sha256"], "BL_CONFIG", m["bl_config"])
PY
