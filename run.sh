#!/bin/zsh
# Runs pvvx_tool.py through Terminal.app (which holds the macOS Bluetooth permission)
# and mirrors output to logs/last.log so it can be read afterwards.
cd "$(dirname "$0")"
mkdir -p logs
.venv/bin/python -u pvvx_tool.py "$@" 2>&1 | tee logs/last.log
echo "EXIT=${pipestatus[1]}" >> logs/last.log
