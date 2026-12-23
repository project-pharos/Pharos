#!/usr/bin/env bash
# Baut die Pharos-Funkstick-Firmware fuer den SONOFF Dongle Max (Dongle-M, EFR32MG24):
#   firmware/pharos-radio-efr32mg24/build.sh [ARBEITSORDNER] [AUSGABEORDNER]
# Braucht: git, git-lfs, gcc-arm-none-eabi, libnewlib-arm-none-eabi, python3. Holt aus dem Simplicity SDK von Silicon
# Labs (GitHub, Tag unten) nur die noetigen Teile; die Funkbibliothek RAIL liegt dort in git-lfs.
# Ergebnis: pharos_radio_efr32mg24.gbl (Upload-Datei fuer den Gecko-Bootloader) + manifest.json.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${1:-$HOME/.cache/pharos-efr32}"
OUTDIR="${2:-$HERE}"
TAG=v2024.12.2
RAIL=platform/radio/rail_lib/autogen/librail_release/librail_efr32xg24_gcc_release.a
RAIL_SHA=1a9e9c363763421d47773bc58085d7e23b1c53b40198f69292f9f7ce3a8a0ef5
PARTS="platform/Device/SiliconLabs/EFR32MG24 platform/CMSIS platform/common platform/emlib platform/radio/rail_lib"
mkdir -p "$WORK"
SDK="$WORK/sdk"
if [ ! -d "$SDK" ]; then
    GIT_LFS_SKIP_SMUDGE=1 git clone -q --depth 1 --branch "$TAG" --filter=blob:none --sparse \
        https://github.com/SiliconLabs/simplicity_sdk.git "$SDK"
    # shellcheck disable=SC2086
    GIT_LFS_SKIP_SMUDGE=1 git -C "$SDK" sparse-checkout set $PARTS
fi
if ! echo "$RAIL_SHA  $SDK/$RAIL" | sha256sum -c --status; then
    git -C "$SDK" show "HEAD:$RAIL" | (cd "$SDK" && git lfs smudge) > "$WORK/rail.a"
    echo "$RAIL_SHA  $WORK/rail.a" | sha256sum -c --status || { echo "Funkbibliothek: falsche Pruefsumme" >&2; exit 1; }
    mv "$WORK/rail.a" "$SDK/$RAIL"
fi
P="$SDK/platform"
OUT="$WORK/build"
mkdir -p "$OUT"
INC=""
for d in Device/SiliconLabs/EFR32MG24/Include CMSIS/Core/Include common/inc common/config emlib/inc radio/rail_lib/common \
         radio/rail_lib/protocol/ieee802154 radio/rail_lib/chip/efr32/efr32xg2x radio/rail_lib/plugin/pa-conversions \
         radio/rail_lib/plugin/pa-conversions/efr32xg24 radio/rail_lib/plugin/pa-conversions/efr32xg24/config \
         radio/rail_lib/plugin/rail_util_built_in_phys/efr32xg24; do INC="$INC -isystem $P/$d"; done
CPU="-mcpu=cortex-m33 -mthumb -mfpu=fpv5-sp-d16 -mfloat-abi=hard"
CFLAGS="$CPU -mcmse -Os -g -ffunction-sections -fdata-sections -fno-common -std=gnu11 -ffile-prefix-map=$WORK=. \
 -ffile-prefix-map=$HERE=. -DEFR32MG24A420F1536IM48=1 -D__START=main -D__STACK_SIZE=0x4000 \
 -D__HEAP_SIZE=0 -DSL_RAIL_LIB_MULTIPROTOCOL_SUPPORT=0 -DHARDWARE_BOARD_DEFAULT_RF_BAND_2400=1"
OBJS=""
one() {     # Quelle, Zusatzoptionen
    local o; o="$OUT/$(basename "$1" .c).o"
    # shellcheck disable=SC2086
    arm-none-eabi-gcc $CFLAGS $INC $2 -c "$1" -o "$o"
    OBJS="$OBJS $o"
}
for f in main app_properties; do one "$HERE/src/$f.c" "-Wall -Wextra -Wno-main -I$HERE/src"; done
for f in Device/SiliconLabs/EFR32MG24/Source/startup_efr32mg24.c Device/SiliconLabs/EFR32MG24/Source/system_efr32mg24.c \
         emlib/src/em_cmu.c emlib/src/em_emu.c emlib/src/em_core.c emlib/src/em_eusart.c emlib/src/em_gpio.c \
         emlib/src/em_system.c emlib/src/em_wdog.c emlib/src/em_msc.c common/src/sl_assert.c common/src/sl_core_cortexm.c \
         radio/rail_lib/plugin/pa-conversions/pa_conversions_efr32.c \
         radio/rail_lib/plugin/pa-conversions/pa_curves_efr32.c \
         radio/rail_lib/plugin/rail_util_built_in_phys/sl_rail_phy_overrides.c; do
    one "$P/$f" "-w -I$HERE/src"
done
# Funkeinstellungen fuer 38,4-MHz-Quarze (die der Bibliothek gelten fuer 39 MHz)
for f in "$P"/radio/rail_lib/plugin/rail_util_built_in_phys/efr32xg24/*.c; do one "$f" "-w"; done
# shellcheck disable=SC2086
arm-none-eabi-gcc $CPU -nostartfiles -Wl,--gc-sections -Wl,-T,"$HERE/src/pharos_mg24.lds" \
    -Wl,-Map,"$OUT/pharos_radio_efr32mg24.map" $OBJS "$SDK/$RAIL" --specs=nano.specs -lc -lgcc -lnosys -lm \
    -o "$OUT/pharos_radio_efr32mg24.elf"
arm-none-eabi-size "$OUT/pharos_radio_efr32mg24.elf"
arm-none-eabi-objcopy -O binary "$OUT/pharos_radio_efr32mg24.elf" "$OUT/pharos_radio_efr32mg24.bin"
python3 "$HERE/make_gbl.py" "$OUT/pharos_radio_efr32mg24.bin" "$OUTDIR"
