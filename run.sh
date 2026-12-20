#!/bin/zsh
# Runs the command line (python -m xiaomi_thermo_manager.cli) through Terminal.app (which holds the macOS Bluetooth permission)
# and mirrors output to logs/last.log so it can be read afterwards.
cd "$(dirname "$0")"
mkdir -p logs
.venv/bin/python -u -m xiaomi_thermo_manager.cli "$@" 2>&1 | tee logs/last.log
echo "EXIT=${pipestatus[1]}" >> logs/last.log
