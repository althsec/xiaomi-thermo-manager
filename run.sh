#!/bin/zsh
# Runs the command line (python -m xiaomi_thermo_manager.cli) in Terminal.app (which holds the macOS Bluetooth
# permission), mirrors the output to logs/last.log and writes the exit code to logs/last.status for ./thermo.
umask 077
cd "$(dirname "$0")"
mkdir -p logs
chmod 700 logs
.venv/bin/python -u -m xiaomi_thermo_manager.cli "$@" 2>&1 | tee logs/last.log
print -r -- "${pipestatus[1]}" > logs/last.status.tmp && mv -f logs/last.status.tmp logs/last.status
