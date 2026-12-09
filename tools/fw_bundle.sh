#!/bin/sh
# Build the firmware and place it as a bundle in the HA integration (custom_components/enet_bridge/bridge_fw/<chip>/).
#
#   tools/fw_bundle.sh
#
# The integration uses it to flash a bridge itself (update entity; automatically if the bridge is older).
# Version = kFwVersion from src/main.cpp. One bundle per chip:
#   esp32    ESP32-DevKit      (env esp32dev,     Arduino 2.x)
#   esp32c6  XIAO ESP32-C6     (env xiao_esp32c6, Arduino 3.x/pioarduino)
#   zwa2     Home Assistant Connect ZWA-2 (env zwa2, pioarduino) plus the radio modem firmware modem.gbl for its
#            EFR32ZG23 (zwa2/modem/, version from FW_MAJOR/MINOR/PATCH in zwa2/modem/app.c). The modem is built
#            only with ZWA2_SFB=<silabs-firmware-builder checkout> (Docker, tools/zwa2_modem_build.sh); otherwise
#            the modem.gbl already in the bundle stays.
# The C6 builds in its own PlatformIO directory: both platforms are called "espressif32" and would otherwise swap
# tool-esptoolpy on every switch (the first run afterwards fails).
set -e
cd "$(dirname "$0")/.."
OUT=custom_components/enet_bridge/bridge_fw

PIO=~/.platformio/penv/bin/pio
[ -x "$PIO" ] || PIO=pio  # e.g. Homebrew installation
C6_CORE=~/.platformio-pioarduino

bundle() {  # <env> <chip> <core directory> [no boot_app0]
  PLATFORMIO_CORE_DIR="$3" "$PIO" run -e "$1"
  mkdir -p "$OUT/$2"
  B=.pio/build/$1
  cp "$B/bootloader.bin" "$B/partitions.bin" "$B/firmware.bin" "$OUT/$2/"
  [ -n "${4:-}" ] || cp "$3/packages/framework-arduinoespressif32/tools/partitions/boot_app0.bin" "$OUT/$2/"
}

bundle esp32dev esp32 ~/.platformio
bundle xiao_esp32c6 esp32c6 "$C6_CORE"
bundle zwa2 zwa2 "$C6_CORE" no-ota
if [ -n "${ZWA2_SFB:-}" ]; then
  tools/zwa2_modem_build.sh "$ZWA2_SFB"
  cp "$ZWA2_SFB/artifacts/zwa2_enet_modem.gbl" "$OUT/zwa2/modem.gbl"
  awk '/^#define FW_(MAJOR|MINOR|PATCH) /{v[$2]=$3} END{print v["FW_MAJOR"] "." v["FW_MINOR"] "." v["FW_PATCH"]}' \
    zwa2/modem/app.c > "$OUT/zwa2/modem_version.txt"
fi
[ -f "$OUT/zwa2/modem.gbl" ] || echo "Hinweis: keine Modem-Firmware im ZWA-2-Bündel (ZWA2_SFB setzen)" >&2
sed -n 's/^static const char\* kFwVersion = "\(.*\)";/\1/p' src/main.cpp > "$OUT/version.txt"
echo "Bündel $(cat "$OUT/version.txt") in $OUT: $(cd "$OUT" && echo */)"
