#!/bin/zsh
# Downloads the firmware files used by xiaomi_thermo_manager from pvvx/ATC_MiThermometer.
cd "$(dirname "$0")"
BASE=https://raw.githubusercontent.com/pvvx/ATC_MiThermometer/master
curl -fsSL -o ATC_v59.bin "$BASE/bin/ATC_v59.bin"
curl -fsSL -o Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin "$BASE/bin/Original/Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin"
curl -fsSL -o sign_2.1.1_0159c.bin "$BASE/signfiles/sign_2.1.1_0159c.bin"
ls -la
