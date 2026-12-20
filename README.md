# xiaomi-thermo-manager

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
.venv/bin/python -m xiaomi_thermo_manager.cli cloud login   # once: scan the QR with the Mi Home app
```
The Xiaomi session (passToken, not the password) is stored in the OS keyring
(macOS Keychain / Windows Credential Manager / Linux Secret Service).

## App (EN/PL, no Claude needed)
```bash
.venv/bin/python -m xiaomi_thermo_manager        # macOS: double-click menu.command (runs in Terminal.app)
```
Live table of your thermometers (temperature, humidity, battery, signal from BTHome adverts),
`space` select, `a` all, `s` settings for selected/all, `i` digits on displays + naming,
`n` rename, `c` clear digits, `v` versions, `p` PIN, `Shift+P` show PINs, `f` flash new ones,
`x` Xiaomi QR login, `l` EN/PL, `q` quit.

### Connection PIN
`p` sets a 6-digit PIN on the selected (or all) thermometers: a random one for each, one shared PIN,
or removes it. With a PIN, pvvx accepts commands and firmware updates only from a host that paired
with that PIN (LE Secure Connections passkey); BTHome readings for Home Assistant are not affected.
PINs live in the OS keyring (service `xiaomi-thermo-manager-pin`, one entry per MAC); `Shift+P` shows them,
masked until revealed. Setting or changing a PIN erases the thermometer's pairings, so each computer
pairs again once, typing the PIN:

| System | How the PIN gets typed |
|---|---|
| macOS | macOS shows a pairing dialog on the first connection (the app waits 90 s for it and puts that thermometer's PIN on the clipboard if macOS asks - paste it with Cmd+V; what you had copied before is put back afterwards). If it fails, remove the thermometer in System Settings → Bluetooth and try again. |
| Windows | Windows does **not** ask by itself. Pair once in Settings → Bluetooth & devices → Add device → Bluetooth, pick the thermometer and type its PIN (remove an old entry first). |
| Linux (desktop) | GNOME/KDE Bluetooth shows a PIN prompt on the first connection. |
| Linux (no desktop) | Pair once in `bluetoothctl`: `remove <MAC>`, `scan on`, `pair <MAC>`, type the PIN, `trust <MAC>`. The keyring needs a Secret Service (gnome-keyring or KWallet). |

**A lost PIN can only be cleared with a wired (UART) flasher.** CLI: `./thermo pin --random | --disable`
(never prints the PIN).

### Platforms
- **macOS** – Bluetooth works only from Terminal.app (it holds the permission); the app
  relaunches itself there. Device addresses are CoreBluetooth UUIDs, MACs are read from the devices.
- **Linux** – BlueZ; run as a user in the `bluetooth` group. Addresses are real MACs.
  The keyring needs a Secret Service (GNOME Keyring/KWallet) or e.g. `keyrings.alt`.
- **Windows 10/11** – `py -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt`,
  `.venv\Scripts\python -m xiaomi_thermo_manager`. The `thermo`/`run.sh`/`*.command` helpers are macOS-only.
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

## Code layout
Everything lives in the `xiaomi_thermo_manager` package. Start the app with `python -m xiaomi_thermo_manager`, the command line with `python -m xiaomi_thermo_manager.cli`.

| Package | What is in it |
|---|---|
| `bluetooth/` | scanning, connecting, GATT helpers, UUIDs, Device Information |
| `pvvx/` | pvvx commands: config block, display numbers, name/MAC, connection PIN, BTHome adverts |
| `firmware/` | Telink image checks, Xiaomi signature, OTA transfer, the two-stage flash of stock thermometers |
| `xiaomi/` | Mi auth (login/registration with the thermometer) and the Xiaomi cloud client (QR login, tokens) |
| `fleet/` | the user's thermometers: allowlist, settings file, history, selection, run-on-many, new-device provisioning |
| `ui/` | the terminal app: translations, dialogs, main screen |
| `cli.py` | the `./thermo` commands |

## Development
```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy xiaomi_thermo_manager tests && .venv/bin/python -m pytest -q
```
`tests/test_legacy_parity.py` checks that every byte sent to a thermometer (Mi auth, OTA, config, display)
matches what the pre-refactor code sent (`tests/fixtures/legacy_outputs.json`), using a simulated device.
CI runs the same checks on every pull request. Lint, formatting and types also run before every commit
once the hook is enabled: `git config core.hooksPath .githooks`.

Credits: protocol ported from [pvvx/ATC_MiThermometer](https://github.com/pvvx/ATC_MiThermometer)
TelinkMiFlasher; cloud client based on
[PiotrMachowski/Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) (MIT).

License: MIT, see [LICENSE](LICENSE). Flashing custom firmware is at your own risk.
