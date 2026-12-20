# xiaomi-thermo-pvvx

Automates what pvvx's TelinkMiFlasher does by hand for Xiaomi LYWSD03MMC thermometers,
from a Mac, for a whole batch at once:

- flash pvvx firmware (`firmware/ATC_v59.bin`), including stock fw **2.1.1_0159**:
  token from Xiaomi cloud → login → signed original `0159c` → pvvx + signature;
- one config for all thermometers (`config.json`, per-device overrides);
- show numbers on the LCDs to tell them apart, then set BLE names.

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # + requirements-dev.txt for tests
./firmware/download.sh                  # pvvx + signed original firmware (from pvvx repo)
.venv/bin/python xiaomi_cloud.py login   # once: scan the QR with the Mi Home app
```
The Xiaomi session (passToken, not the password) is stored in the OS keyring
(macOS Keychain / Windows Credential Manager / Linux Secret Service).

## App (EN/PL, no Claude needed)
```bash
.venv/bin/python tui.py        # macOS: double-click menu.command (runs in Terminal.app)
```
Live table of your thermometers (temperature, humidity, battery, signal from BTHome adverts),
`space` select, `a` all, `s` settings for selected/all, `i` digits on displays + naming,
`n` rename, `c` clear digits, `v` versions, `p` PIN, `Shift+P` show PINs, `f` flash new ones,
`x` Xiaomi QR login, `l` EN/PL, `q` quit.

### Connection PIN
`p` sets a 6-digit PIN on the selected (or all) thermometers: a random one for each, one shared PIN,
or removes it. With a PIN, pvvx accepts commands and firmware updates only from a host that paired
with that PIN (LE Secure Connections passkey); BTHome readings for Home Assistant are not affected.
PINs live in the OS keyring (service `xiaomi-thermo-pvvx-pin`, one entry per MAC); `Shift+P` shows them,
masked until revealed. The first connection after setting a PIN makes macOS ask for it once.
**A lost PIN can only be cleared with a wired (UART) flasher.** CLI: `./thermo pin --random | --disable`
(never prints the PIN).

### Platforms
- **macOS** – Bluetooth works only from Terminal.app (it holds the permission); `tui.py`
  relaunches itself there. Device addresses are CoreBluetooth UUIDs, MACs are read from the devices.
- **Linux** – BlueZ; run as a user in the `bluetooth` group. Addresses are real MACs.
  The keyring needs a Secret Service (GNOME Keyring/KWallet) or e.g. `keyrings.alt`.
- **Windows 10/11** – `py -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt`,
  `.venv\Scripts\python tui.py`. The `thermo`/`run.sh`/`*.command` helpers are macOS-only.
- `my_devices.json` is per machine (macOS UUIDs vs MACs); devices are matched by MAC too.

### Hardware / firmware
All LYWSD03MMC revisions known to pvvx (B1.4, B1.5, B1.6, B1.7, B1.9, B2.0, B1.1-2025) get the same
`ATC_v59.bin`. Stock fw **2.1.1_xxxx** (incl. 0159) goes through cloud login → signed original
0159c → pvvx (on B1.5/B1.6 the screen may stay blank between the stages). Older stock fw uses local
activation. Unknown HW revisions are refused unless `batch --force-hw`.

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

License: MIT, see [LICENSE](LICENSE). Flashing custom firmware is at your own risk.
