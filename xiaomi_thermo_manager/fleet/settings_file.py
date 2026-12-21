"""config.json: the settings every thermometer should have, plus per-device overrides keyed by name."""

from __future__ import annotations

import json
from dataclasses import fields
from typing import cast

from xiaomi_thermo_manager.paths import SETTINGS_FILE
from xiaomi_thermo_manager.private_files import read_text, write_private_text
from xiaomi_thermo_manager.pvvx.config import DesiredSettings

PER_DEVICE_KEY = "per_device"
SETTING_KEYS = tuple(field.name for field in fields(DesiredSettings))
JSON_INDENT = 2

SettingsDocument = dict[str, object]


def load_settings_document() -> SettingsDocument:
    if not SETTINGS_FILE.exists():
        return {}
    return cast(SettingsDocument, json.loads(read_text(SETTINGS_FILE)))


def save_settings_document(document: SettingsDocument) -> None:
    write_private_text(SETTINGS_FILE, json.dumps(document, indent=JSON_INDENT, ensure_ascii=False) + "\n")


def per_device_overrides(document: SettingsDocument) -> dict[str, dict[str, object]]:
    overrides = document.get(PER_DEVICE_KEY)
    return cast(dict[str, dict[str, object]], overrides) if isinstance(overrides, dict) else {}


def effective_settings(document: SettingsDocument, device_name: str) -> dict[str, object]:
    merged = {key: document.get(key) for key in SETTING_KEYS}
    for key, value in (per_device_overrides(document).get(device_name) or {}).items():
        if key in SETTING_KEYS:
            merged[key] = value
    return merged


def desired_settings_for(device_name: str) -> DesiredSettings:
    return desired_settings_from(effective_settings(load_settings_document(), device_name))


def desired_settings_from(values: dict[str, object]) -> DesiredSettings:
    def optional_bool(key: str) -> bool | None:
        value = values.get(key)
        return bool(value) if value is not None else None

    def optional_int(key: str) -> int | None:
        value = values.get(key)
        return int(cast(int, value)) if value is not None else None

    interval = values.get("adv_interval_ms")
    adv_type = values.get("adv_type")
    return DesiredSettings(
        adv_type=str(adv_type) if adv_type else None,
        adv_interval_ms=float(cast(float, interval)) if interval is not None else None,
        measure_interval=optional_int("measure_interval"),
        comfort=optional_bool("comfort"),
        fahrenheit=optional_bool("fahrenheit"),
        show_battery=optional_bool("show_battery"),
        encrypted=optional_bool("encrypted"),
        smiley=optional_int("smiley"),
    )


def store_settings(
    document: SettingsDocument, new_values: dict[str, object], device_names: list[str]
) -> SettingsDocument:
    """For named devices, keep only what differs from the shared settings; otherwise change the shared settings."""
    updated: SettingsDocument = json.loads(json.dumps(document))
    overrides = per_device_overrides(updated)
    if device_names:
        for name in device_names:
            device_overrides = overrides.setdefault(name, {})
            for key, value in new_values.items():
                if updated.get(key) == value:
                    device_overrides.pop(key, None)
                else:
                    device_overrides[key] = value
        updated[PER_DEVICE_KEY] = overrides
    else:
        updated.update(new_values)
        for device_overrides in overrides.values():
            for key in new_values:
                device_overrides.pop(key, None)
    return updated
