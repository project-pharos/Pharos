#!/usr/bin/env bash
# Baut die Pharos-Funkstick-Firmware fuer TI CC2674P10 (SONOFF Dongle-MP10) mit dem TI-RF-Treiber (NoRTOS):
#   firmware/pharos-radio-cc2674p10/build.sh [ARBEITSORDNER] [AUSGABEORDNER]
# Die Quelle ist dieselbe wie beim ZBDongle-P (../pharos-radio-cc2652p/src/main.c), nur board.h ist eine andere.
# Braucht: git, gcc-arm-none-eabi, libnewlib-arm-none-eabi, python3. Holt aus dem TI SimpleLink Low Power F2 SDK
# (GitHub, Tag unten) nur die noetigen Teile: devices/cc13x4_cc26x4, drivers/{rf,power,dpl,utils,temperature},
# kernel/nortos. Ergebnis: pharos_radio_cc2674p10.bin (belegte Seiten des Flash, die letzten
# 2048 Byte sind die CCFG-Seite ab 0x50000000 mit eingeschaltetem ROM-Bootloader)
# + manifest.json. Pharos (pharos.air.tibsl) prueft vor dem Flashen, dass der Bootloader erreichbar bleibt.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:-$HOME/.cache/pharos-cc26}"
OUTDIR="${2:-$HERE}"
TAG=lpf2-8.33.00.16
SDK_REV=3615ad5d3f4f271258d18a2f5ce1785064ff9a58
PARTS="source/ti/devices/cc13x4_cc26x4 source/ti/drivers/rf source/ti/drivers/power source/ti/drivers/dpl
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
DEV="$SDK/source/ti/devices/cc13x4_cc26x4"
OUT="$WORK/build_x4"
mkdir -p "$OUT"
CFLAGS="-mcpu=cortex-m33 -mthumb -mfloat-abi=hard -mfpu=fpv5-sp-d16 -Os -g -ffunction-sections -fdata-sections \
 -Wall -Wno-unused-function -std=gnu99 -DDeviceFamily_CC26X4 -I$HERE/src -I$SDK/source -I$SDK/kernel/nortos \
 -I$SDK/kernel/nortos/posix -I$DEV"
SRCS="$HERE/../pharos-radio-cc2652p/src/main.c $HERE/src/ccfg_pharos.c $DEV/rf_patches/rf_patch_cpe_multi_protocol.c
 $SDK/kernel/nortos/startup/startup_cc13x4_cc26x4_gcc.c $SDK/kernel/nortos/NoRTOS.c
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
    -Wl,-Map,"$OUT/pharos_radio_cc2674p10.map" --specs=nano.specs -lc -lgcc -lnosys -o "$OUT/pharos_radio_cc2674p10.elf"
arm-none-eabi-size "$OUT/pharos_radio_cc2674p10.elf"
arm-none-eabi-objcopy -O binary -R .ccfg --gap-fill 0xff --pad-to "$(( ($(arm-none-eabi-objdump -h "$OUT/pharos_radio_cc2674p10.elf" |
    awk '$2==".data"{print "0x"$5" + 0x"$3}') + 2047) / 2048 * 2048 ))" "$OUT/pharos_radio_cc2674p10.elf" "$OUT/app.bin"
arm-none-eabi-objcopy -O binary -j .ccfg "$OUT/pharos_radio_cc2674p10.elf" "$OUT/ccfg.bin"
python3 - "$OUT" "$OUTDIR" <<'PY'
import hashlib, json, struct, sys
out, dest = sys.argv[1] + "/", sys.argv[2] + "/"
app, ccfg = open(out + "app.bin", "rb").read(), open(out + "ccfg.bin", "rb").read()
assert len(app) % 0x800 == 0 and len(app) < 0x40000, len(app)
assert len(ccfg) == 0x7C, len(ccfg)
bl = struct.unpack_from("<I", ccfg, 0x28)[0]
assert (bl >> 24) == 0xC5 and (bl & 0xFF) == 0xC5 and ((bl >> 8) & 0xFF) == 15 and not (bl >> 16) & 1, "CCFG: Bootloader nicht an (%08X)" % bl
assert struct.unpack_from("<I", ccfg, 0x40)[0] == 0, "CCFG: Abbild beginnt nicht bei 0"
b = app + ccfg.ljust(0x800, b"\xff")
name = "pharos_radio_cc2674p10.bin"
open(dest + name, "wb").write(b)
m = {"file": name, "version": "0.5.1", "name": "Leuchtfeuer", "board": "sonoff_dongle_mp10", "chip": "CC2674P10",
     "format": "bin", "bl_config": "%08X" % bl, "sha256": hashlib.sha256(b).hexdigest(), "tested": False}
json.dump(m, open(dest + "manifest.json", "w"), indent=1)
print("ok", m["file"], len(b), m["sha256"], "BL_CONFIG", m["bl_config"], "MODE_CONF %08X" % struct.unpack_from("<I", ccfg, 4)[0])
PY
