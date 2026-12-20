from __future__ import annotations

from xiaomi_thermo_manager.fleet.registry import OwnedDevice

NAME_LIST_SEPARATOR = ","


def matches_any(name: str, name_list: str) -> bool:
    """'sypial,biuro' matches 'Temp Sypialnia' and 'Temp Biuro' (case-insensitive substrings)."""
    wanted = [part.strip().lower() for part in name_list.split(NAME_LIST_SEPARATOR) if part.strip()]
    return any(part in name.lower() for part in wanted)


def select_by_name(devices: dict[str, OwnedDevice], only: str | None, skip: str | None) -> dict[str, OwnedDevice]:
    selected: dict[str, OwnedDevice] = {}
    for address, device in devices.items():
        if only and not matches_any(device.name, only):
            continue
        if skip and matches_any(device.name, skip):
            continue
        selected[address] = device
    return selected
