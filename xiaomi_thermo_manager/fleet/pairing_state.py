"""Which PIN-protected thermometers this computer has already paired with (pairing.json, one per machine).

A thermometer that answered this computer over its authenticated link never asks for the PIN again - unless its
PIN was just changed (pvvx then erases its pairings, so this file is updated too) or the user removed the pairing
in the system's Bluetooth settings. A pairing request at any other moment may come from a device impersonating
the thermometer to learn the PIN, so the app stops and tells the user not to type it.
"""

from __future__ import annotations

import json
from typing import cast

from xiaomi_thermo_manager.paths import PAIRING_STATE_FILE
from xiaomi_thermo_manager.private_files import read_text, write_private_text


def load_paired() -> set[str]:
    if not PAIRING_STATE_FILE.exists():
        return set()
    return set(cast(list[str], json.loads(read_text(PAIRING_STATE_FILE))))


def save_paired(addresses: set[str]) -> None:
    write_private_text(PAIRING_STATE_FILE, json.dumps(sorted(addresses), indent=2) + "\n")


def is_paired(address: str) -> bool:
    return address in load_paired()


def mark_paired(address: str) -> None:
    paired = load_paired()
    if address not in paired:
        save_paired(paired | {address})


def forget_pairing(address: str) -> None:
    paired = load_paired()
    if address in paired:
        save_paired(paired - {address})
