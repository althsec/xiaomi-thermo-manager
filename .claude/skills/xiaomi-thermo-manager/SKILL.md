---
name: xiaomi-thermo-manager
description: Manage the user's Xiaomi LYWSD03MMC thermometers on pvvx firmware - flash new ones (incl. stock fw 2.1.1_xxxx via Xiaomi cloud token), change settings for all or selected, show numbers on displays to identify them, rename them, read MACs/HW/firmware versions, explain bindkey/PIN/Home Assistant. Use when the user mentions thermometers, termometry, pvvx, LYWSD03MMC, flashing, BTHome, thermometer config/names/interval.
---

# Thermometer fleet (pvvx)

Repo: `~/repositories/xiaomi-thermo-pvvx`. Two ways to do anything here:

1. **The user's own app** (preferred for routine tasks - the goal is that the user does not
   need Claude): full-screen terminal app, EN/PL, live readings.
   `menu.command` (double-click in Finder) or `.venv/bin/python -m xiaomi_thermo_manager` in **Terminal.app**.
   When the user asks "how do I…", answer with the app key, not by running things yourself.
2. **Claude via CLI**: `./thermo <command>` - only when the user asks you to do it, or for
   something the app cannot do (debugging, bulk scripted changes).

## The app (python -m xiaomi_thermo_manager) - what to tell the user
Table of the user's thermometers: name, temp, humidity, battery, signal (live from BTHome
adverts), Hardware (e.g. B1.4), Firmware (green **pvvx** / yellow **Xiaomi (stock)**),
Version, MAC (for Home Assistant), last seen. Status line counts stock Xiaomi devices nearby.

| Key | Action |
|---|---|
| `space` / `a` | select one / all (no selection = all) |
| `s` | settings dialog for selected/all: send interval, measure every N, adv format, comfort, smiley, battery on display, °F, encryption → saved to `config.json` (selected → `per_device`) and sent |
| `i` | show 1,2,3… on displays, dialog asks a name per number, then clears the digits |
| `n` | rename selected (max 18 bytes) |
| `c` | clear digits on displays |
| `v` | read Hardware / Firmware / Version (also refreshed on every connection) |
| `p` | connection PIN for selected/all: random per device, one shared, or remove |
| `Shift+P` | show stored PINs (masked until the switch is flipped) |
| `f` | flash new thermometers (must be in the user's Mi Home first; name prefix asked) |
| `x` | Xiaomi QR login (user scans QR with Mi Home app) |
| `l` / `q` | switch EN/PL / quit |

While an operation runs, live readings pause (one Bluetooth user at a time); the log pane shows progress.

## CLI (`./thermo`, for Claude)
Runs `python -m xiaomi_thermo_manager.cli` **via Terminal.app** (only Terminal has the macOS Bluetooth permission;
python started from Claude aborts with exit 134) and prints the log when done. Bash timeout
up to 600000 ms; `batch` takes ~4 min per thermometer - run in background for several.

| Command | What it does |
|---|---|
| `./thermo list` | My thermometers in range + stock Xiaomi ones nearby |
| `./thermo batch [--name-prefix "Temp "] [--keep-name] [--force-hw]` | Flash all stock LYWSD03MMC nearby **that are in the user's Mi Home** (matched by MAC), then config + name from Mi Home |
| `./thermo config-all` | Apply `config.json` (+ `per_device` overrides keyed by BLE name); unchanged ones skipped |
| `./thermo identify` / `identify --clear` | Numbers on displays; mapping in `logs/identify.json` |
| `./thermo name 1="Temp Sypialnia"` | Set BLE name by identify number or current name |
| `./thermo macs` | Read MACs (cmd `0x10` alone - never send `1000`, that resets the MAC) |
| `./thermo info <uuid>` | Firmware/hardware + current pvvx config |
| `.venv/bin/python -m xiaomi_thermo_manager.cli cloud devices` | Mi Home BLE devices (secrets masked). No Bluetooth, run directly |
| `.venv/bin/python -m xiaomi_thermo_manager.cli cloud login` | QR login, done by the user |

`config-all`, `identify`, `macs` accept `--only "Sypialnia,Biuro"` / `--skip "Kuchnia"`.

## Files
- `config.json` - desired settings for all; `per_device: {"Temp Kuchnia": {...}}` overrides.
- `my_devices.json` (gitignored) - allowlist: address → name, mac, hw, firmware, version.
- `secrets/`, keyring service `xiaomi-thermo-manager` - Xiaomi passToken (never the password).
- `logs/last.log` (CLI), `devices.jsonl` (history), `ui.json` (app language).

## Knowledge for answering questions
- **New thermometers:** add in Mi Home → app `f` (or `./thermo batch`) → `i` to name them →
  suggest removing them from Mi Home afterwards. Stock 2.1.1_xxxx: cloud login + signed
  original 0159c, device reboots, then pvvx. Never disconnect right after OTA - the device
  drops the link itself (~6-10 s). All LYWSD03MMC HW known to pvvx (B1.4/1.5/1.6/1.7/1.9/2.0,
  B1.1-2025) use `ATC_v59.bin`; unknown HW refused unless `--force-hw`.
- **Home Assistant:** BTHome v2 adverts are picked up passively by the BTHome integration;
  `MAC` column identifies them. HA never connects to the thermometers.
- **Bindkey (encryption):** encrypts the adverts only (neighbours can't read/spoof readings).
  NOT a connection lock. HA then needs each device's key; the app's live readings show "-".
  The tool does not yet read/display the key - warn before anyone enables "encrypted".
- **PIN:** implemented. pvvx cmd `0x70` + uint32 LE (reply `70 01` saved, `70 00` unchanged,
  `70 03` flash error); `000000` disables. With a PIN the command and OTA characteristics need an
  authenticated LE Secure Connections link: the OS pairing dialog asks once, the user types the PIN
  (never Claude). Toggling on/off erases the device's bonds and it reboots on disconnect.
  PINs: keyring service `xiaomi-thermo-manager-pin`, one JSON entry per MAC (`pin`, `previous_pin`,
  `is_confirmed`); written before sending, so a lost reply leaves both PINs ("⚠ unconfirmed").
  Claude may run `./thermo pin --random|--disable` (never prints PINs) but must not read or show PINs.
  Lockout fallback: TelinkMiFlasher on an Android phone pairs with the PIN; lost PIN = UART flasher.
- **Platforms:** macOS (Terminal.app only), Linux (BlueZ, `bluetooth` group), Windows 10/11 -
  code is prepared (MAC matching, keyring, QR via browser) but only macOS was tested.
  `thermo`, `run.sh`, `*.command` are macOS-only.
- **GitHub:** public repo https://github.com/quuezy/xiaomi-thermo-manager (MIT), `gh` is logged in,
  plain `git push` works. Push only when the user asks. Secrets/device data are gitignored -
  never commit `my_devices.json`, `secrets/`, `devices.jsonl`, `logs/` or MACs/UUIDs.

## Rules
- Only devices in `my_devices.json` are ever connected to; flashing only for MACs in the
  user's Mi Home. Never connect to or flash anything else (neighbours' devices are in range).
- Never print Mi tokens/bindkeys/PINs or the Xiaomi session; never enter the user's Xiaomi
  password - login is QR only, done by the user.
- "Session expired" from the cloud → user runs the QR login (app `x`).
- 5 s advertising: a device may need a 60-75 s scan to show up; retry before "not in range".
- UI test without Bluetooth: `THERMO_NO_BT=1` + textual `run_test()`;
  live self-test in Terminal: `THERMO_SMOKE=<s>` (dumps `logs/tui_smoke.json`).
