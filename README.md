# xiaomi-thermo-pvvx

Automates what pvvx's TelinkMiFlasher does by hand for Xiaomi LYWSD03MMC thermometers,
from a Mac, for a whole batch at once:

- flash pvvx firmware (`firmware/ATC_v59.bin`), including stock fw **2.1.1_0159**:
  token from Xiaomi cloud → login → signed original `0159c` → pvvx + signature;
- one config for all thermometers (`config.json`, per-device overrides);
- show numbers on the LCDs to tell them apart, then set BLE names.

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install bleak cryptography requests keyring
./firmware/download.sh                  # pvvx + signed original firmware (from pvvx repo)
.venv/bin/python xiaomi_cloud.py login   # once: scan the QR with the Mi Home app
```
The Xiaomi session (passToken, not the password) is stored in the macOS Keychain.
Terminal.app needs the Bluetooth permission (System Settings → Privacy → Bluetooth).

## Menu (no Claude needed)
Double-click `menu.command` in Finder (opens Terminal), or run `.venv/bin/python menu.py` in Terminal:
list, flash new thermometers, change settings for all/selected, numbers on displays + naming,
rename, clear numbers, MACs for Home Assistant, Xiaomi QR login.

## Usage (CLI)
```bash
./thermo list
./thermo batch                     # after adding new thermometers in Mi Home
./thermo identify                  # numbers on displays
./thermo name 1="Temp Sypialnia"
./thermo config-all
./thermo config-all --only "Sypialnia,Biuro"    # or --skip "Kuchnia"
```
Per-thermometer settings go to `per_device` in `config.json`, keyed by name:
`"per_device": {"Temp Kuchnia": {"adv_interval_ms": 10000}}`.

Files: `my_devices.json` – allowlist of own devices (nothing else is ever touched),
`devices.jsonl` – event log, `logs/` – run logs, `secrets/` – cloud device cache (gitignored).

Credits: protocol ported from [pvvx/ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer)
TelinkMiFlasher; cloud client based on
[PiotrMachowski/Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) (MIT).
