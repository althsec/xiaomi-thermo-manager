"""The allowlist of the user's own thermometers (my_devices.json).

Commands that change or read a thermometer only act on addresses (or MACs) listed here; flashing additionally
requires the MAC to be in the user's Mi Home account. The file is per machine (macOS addresses are per-host
UUIDs), private to the user and replaced atomically.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast

from xiaomi_thermo_manager.paths import OWNED_DEVICES_FILE
from xiaomi_thermo_manager.private_files import read_text, write_private_text

FIELD_NAME = "name"
FIELD_MAC = "mac"
FIELD_HARDWARE = "hw"
FIELD_FIRMWARE = "firmware"
FIELD_VERSION = "version"
FIRMWARE_PVVX = "pvvx"
FIRMWARE_XIAOMI = "xiaomi"
JSON_INDENT = 2


@dataclass(frozen=True)
class OwnedDevice:
    address: str
    name: str
    mac: str | None
    hardware: str | None
    firmware: str | None
    version: str | None


def load_raw() -> dict[str, dict[str, str]]:
    if not OWNED_DEVICES_FILE.exists():
        return {}
    return cast(dict[str, dict[str, str]], json.loads(read_text(OWNED_DEVICES_FILE)))


def load_owned_devices() -> dict[str, OwnedDevice]:
    return {
        address: OwnedDevice(
            address=address,
            name=fields.get(FIELD_NAME, address),
            mac=fields.get(FIELD_MAC),
            hardware=fields.get(FIELD_HARDWARE),
            firmware=fields.get(FIELD_FIRMWARE),
            version=fields.get(FIELD_VERSION),
        )
        for address, fields in load_raw().items()
    }


def is_owned(address: str, owned: dict[str, OwnedDevice] | None = None) -> bool:
    """macOS addresses are UUIDs, Linux/Windows addresses are MACs - accept either."""
    owned = load_owned_devices() if owned is None else owned
    if address in owned:
        return True
    return any((device.mac or "").upper() == address.upper() for device in owned.values())


def update_owned_device(address: str, **fields: str | None) -> None:
    devices = load_raw()
    devices.setdefault(address, {}).update({key: value for key, value in fields.items() if value})
    write_private_text(OWNED_DEVICES_FILE, json.dumps(devices, indent=JSON_INDENT, ensure_ascii=False))


def remember_name(address: str, name: str) -> None:
    update_owned_device(address, **{FIELD_NAME: name})


def remember_mac(address: str, mac: str) -> None:
    update_owned_device(address, **{FIELD_MAC: mac})


def remember_firmware(address: str, hardware: str | None, firmware: str, version: str | None) -> None:
    update_owned_device(address, **{FIELD_HARDWARE: hardware, FIELD_FIRMWARE: firmware, FIELD_VERSION: version})
