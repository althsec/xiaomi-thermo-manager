---
name: termometry
description: Manage the user's Xiaomi LYWSD03MMC thermometers on pvvx firmware - flash new ones (incl. stock fw 2.1.1_0159 via Xiaomi cloud token), push one config to all, show numbers on displays to identify them, rename them. Use when the user mentions new thermometers, termometry, pvvx, flashing, thermometer config/names/interval.
---

# Thermometer fleet (pvvx)

Everything goes through `./thermo <command>` in the repo root. It runs `pvvx_tool.py`
**via Terminal.app** (only Terminal has the macOS Bluetooth permission; running python
directly from Claude aborts with exit 134) and prints the log when done. Run it with
the Bash tool, timeout up to 600000 ms; `batch` can take ~4 min per thermometer, so run
it in the background when flashing several.

The user can also do everything alone in the full-screen app (EN/PL, live readings):
`menu.command` (double-click) / `.venv/bin/python tui.py` in Terminal.app. Point them to it
for routine tasks. UI test without Bluetooth: `THERMO_NO_BT=1` + textual `run_test()`.

## Commands
| Command | What it does |
|---|---|
| `./thermo list` | My thermometers in range + stock Xiaomi ones nearby |
| `./thermo batch` | Flash all stock LYWSD03MMC nearby **that are in the user's Mi Home account** (matched by MAC to cloud tokens), apply config and set the BLE name to "Temp " + Mi Home name (`--keep-name` to skip) |
| `./thermo config-all` | Apply `config.json` (+ `per_device` overrides keyed by BLE name) to all my thermometers in range; unchanged ones are skipped |
| `./thermo identify` | Show 1, 2, 3... on displays until cleared (`identify --clear` or `name`); mapping saved in `logs/identify.json` |
| `./thermo name 1="Temp Sypialnia" 2="Temp Balkon"` | Set BLE names (max 18 bytes) by identify number or current name; clears the number |
| `./thermo macs` | Read each thermometer's MAC (read-only cmd 0x10), saved to my_devices.json |
| `./thermo info <uuid>` | Firmware/hardware + current pvvx config |
| `.venv/bin/python xiaomi_cloud.py devices` | BLE devices in Mi Home (tokens masked). No Bluetooth, run directly |
| `.venv/bin/python xiaomi_cloud.py login` | QR login (user scans with Mi Home). Only when the session has expired |

`config-all` and `identify` accept `--only "Sypialnia,Biuro"` / `--skip "Kuchnia"`
(comma-separated, case-insensitive substrings of the BLE name).

## Flows
- **New thermometers:** user adds them in Mi Home and says so → `./thermo batch` → `./thermo identify` → ask the user which number is which room → `./thermo name ...`. Suggest removing them from Mi Home afterwards.
- **Change settings for all:** edit `config.json` → `./thermo config-all`.
- **Change settings for some:** put the values under `per_device` in `config.json` (so they stay applied on later runs), then `./thermo config-all --only "<names>"`. Example: `"per_device": {"Temp Kuchnia": {"adv_interval_ms": 10000}}`.
- Stock fw 2.1.1_0159 is flashed in two stages automatically (signed original 0159c, then pvvx + signature). Never disconnect right after OTA - the device must drop the link itself.

## Rules
- Only devices in `my_devices.json` are ever connected to; `batch` only flashes devices whose MAC is in the user's Mi Home. Never connect to or flash anything else (neighbours' devices are in range).
- Never print Mi tokens/bindkeys or the Xiaomi session; never enter the user's Xiaomi password - login is QR only, done by the user.
- If cloud says "session expired", ask the user to run the QR login (start it, it opens the QR on screen).
- Devices with 5 s advertising may need a 60-75 s scan to show up; if one is "not in range", retry before concluding.
