#!/bin/sh
# Downloads the firmware files flashed by xiaomi_thermo_manager from ONE pinned commit of pvvx/ATC_MiThermometer
# and keeps a file only if its SHA-256 matches. The same commit and hashes are in
# xiaomi_thermo_manager/firmware/integrity.py (a test keeps them identical); the app checks them again before
# every flash. To move to a newer pvvx release, change both places together.
set -eu
cd "$(dirname "$0")"
umask 022

COMMIT=7d8f924f65cb2e22a64743402cb469e9975fec30
BASE="https://raw.githubusercontent.com/pvvx/ATC_MiThermometer/$COMMIT"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# fetch <path in the pvvx repository> <local file name> <expected sha256>
fetch() {
  partial="$2.download"
  rm -f "$partial"
  curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 -o "$partial" "$BASE/$1"
  actual=$(sha256_of "$partial")
  if [ "$actual" != "$3" ]; then
    rm -f "$partial"
    echo "SHA-256 mismatch for $2: got $actual, expected $3 - file NOT saved" >&2
    exit 1
  fi
  mv -f "$partial" "$2"
  echo "ok  $3  $2"
}

fetch bin/ATC_v59.bin ATC_v59.bin \
  f8cc1a68fe71da55cbde2b8ffccad3c3e9be8848b95cf05566b75c6d9fe9b5ba
fetch bin/Original/Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin \
  dae96dacf0ddeb29a02a7ef5ede7ce7b7c76e84eeb89fe53b4603515fbd4381b
fetch signfiles/sign_2.1.1_0159c.bin sign_2.1.1_0159c.bin \
  e6e9f1fb5082373e4700bf511762a4ce25c8d6d33b0f26c2dfc13c7a4b301f77
