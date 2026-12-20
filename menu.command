#!/bin/zsh
# Double-click in Finder to open the thermometer app in Terminal (Bluetooth permission).
cd "$(dirname "$0")"
.venv/bin/python -m xiaomi_thermo_manager
