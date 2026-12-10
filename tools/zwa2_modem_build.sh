#!/bin/sh
# Builds the eNet radio modem firmware for the EFR32ZG23 of the Home Assistant Connect ZWA-2 (zwa2/modem/).
#
# Needs Docker and a clone of NabuCasa/silabs-firmware-builder, whose ZWA-2 bootloader keys sign and encrypt the
# image (published by Nabu Casa; they are referenced there, never copied into this repository).
# The builder image is NabuCasa's plus the radio configurator dependencies (zwa2/builder/Dockerfile).
#
# Usage: tools/zwa2_modem_build.sh <silabs-firmware-builder checkout> [image]
# Result: <checkout>/artifacts/zwa2_enet_modem.gbl; the build directory is kept for the license check.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
sfb=$(cd "${1:?path to the silabs-firmware-builder checkout}" && pwd)
image=${2:-enet-silabs-builder:1}

rm -rf "$sfb/src/enet_modem"
cp -R "$repo/zwa2/modem" "$sfb/src/enet_modem"
rm "$sfb/src/enet_modem/zwa2_enet_modem.yaml"
cp "$repo/src/modem_proto.h" "$sfb/src/enet_modem/"   # one protocol definition for both sides
mkdir -p "$sfb/manifests/enet"
cp "$repo/zwa2/modem/zwa2_enet_modem.yaml" "$sfb/manifests/enet/"
ln -sfn ../nabucasa/zwa2/config "$sfb/manifests/enet/config"

build=build/enet_modem
rm -rf "${sfb:?}/$build"
docker run --rm -v "$sfb":/repo "$image" --manifest manifests/enet/zwa2_enet_modem.yaml \
  --output gbl --output-dir artifacts --build-dir "$build" --no-clean-build-dir
"$repo/tools/zwa2_check_licenses.sh" "$sfb/$build"
