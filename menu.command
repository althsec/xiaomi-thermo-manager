#!/bin/zsh
# Double-click in Finder to open the thermometer menu in Terminal.
cd "$(dirname "$0")"
.venv/bin/python menu.py
