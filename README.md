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
./firmware/download.sh                  # pinned pvvx release, SHA-256 checked (see SECURITY.md)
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

### Connection PIN (on by default)
Every thermometer gets **one shared 6-digit PIN that you choose** (trivial ones such as 123456 are refused). With
it, pvvx accepts commands and firmware updates only from a computer paired with that PIN (LE Secure Connections);
BTHome readings for Home Assistant are not affected. Without it, anyone in Bluetooth range could reflash or
reconfigure the thermometers.

- `f` / `./thermo batch` asks for the shared PIN before flashing anything and sets it on each new thermometer as
  the last step. `p` / `./thermo pin --shared` puts it on thermometers you already have; `--new-shared` changes it.
  A random PIN per thermometer and removing the PIN stay available (`--random`, `--disable`).
- The PIN is kept in the OS keyring; `Shift+P` shows it (masked until you flip the switch). It is never printed
  by the command line, never passed as an argument and never put on the clipboard - you type it yourself.
- Each computer pairs once per thermometer, on its first connection (and again after a PIN change). If an
  already-paired thermometer suddenly asks for pairing, the app stops and warns you: it may be another device
  impersonating it to learn the PIN. If you removed the pairing yourself, use `p` → "pair again"
  (`./thermo pin --forget-pairing`).

| System | How the PIN gets typed |
|---|---|
| macOS | macOS shows a pairing dialog on the first connection - type the PIN. If it fails, remove the thermometer in System Settings → Bluetooth and choose "pair again". |
| Windows | Windows does **not** ask by itself. Pair once in Settings → Bluetooth & devices → Add device → Bluetooth, pick the thermometer and type its PIN (remove an old entry first). |
| Linux (desktop) | GNOME/KDE Bluetooth shows a PIN prompt on the first connection. |
| Linux (no desktop) | Pair once in `bluetoothctl`: `remove <MAC>`, `scan on`, `pair <MAC>`, type the PIN, `trust <MAC>`. |

**A lost PIN can only be cleared with a wired (UART) flasher.** One PIN for all is a trade-off: whoever learns it
can pair with every thermometer. What the PIN does and does not protect against: [SECURITY.md](SECURITY.md).

### Platforms
- **macOS** – Bluetooth works only from Terminal.app (it holds the permission); the app
  relaunches itself there. Device addresses are CoreBluetooth UUIDs, MACs are read from the devices.
- **Linux** – BlueZ; run as a user in the `bluetooth` group. Addresses are real MACs.
  The keyring needs a Secret Service (GNOME Keyring/KWallet); plain-file backends such as `keyrings.alt` are
  refused, because the keyring holds the Xiaomi session and the PINs.
- **Windows 10/11** – `py -m venv .venv`, `.venv\Scripts\pip install -r requirements.txt`,
  `.venv\Scripts\python -m xiaomi_thermo_manager`. The `thermo`/`run.sh`/`*.command` helpers are macOS-only.
- `my_devices.json` is per machine (macOS UUIDs vs MACs); devices are matched by MAC too.
- **Moving to another computer or system:** copy `my_devices.json` and `config.json` (not `pairing.json`), run
  the Xiaomi QR login again (the session stays in the old keyring), and pair each thermometer once with the PIN.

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

Files: `my_devices.json` – allowlist of own devices (commands refuse anything else; flashing also requires the MAC
to be in your Mi Home), `devices.jsonl` – event log, `logs/` – run logs, `pairing.json` – which thermometers this
computer has paired with. All gitignored and readable by your user only. Mi tokens and bindkeys are never written
to disk (older versions left them in `secrets/cloud_devices.json`; that file is deleted automatically).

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
