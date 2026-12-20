from __future__ import annotations

from pathlib import Path

import pytest

from xiaomi_thermo_manager.bluetooth.device_information import DeviceInformation
from xiaomi_thermo_manager.firmware import flashing
from xiaomi_thermo_manager.firmware.flashing import FlashingError, check_hardware, needs_signed_update
from xiaomi_thermo_manager.fleet import history, settings_file
from xiaomi_thermo_manager.fleet.history import EVENT_STAGE1_DONE, finished_stage_one, record_event
from xiaomi_thermo_manager.fleet.settings_file import PER_DEVICE_KEY, effective_settings, store_settings
from xiaomi_thermo_manager.pvvx.config import DesiredSettings, DeviceConfig, apply_desired
from xiaomi_thermo_manager.pvvx.identity import is_valid_name, mac_from_reply

SAMPLE_CONFIG = bytes.fromhex("555903100a065006a9313100b400")


def stock_device(hardware: str, firmware: str = "2.1.1_0159") -> DeviceInformation:
    return DeviceInformation(
        name="LYWSD03MMC",
        firmware_revision=firmware,
        hardware_revision=hardware,
        software_revision=None,
        has_ota_service=True,
        has_mi_service=True,
        runs_pvvx=False,
    )


def test_interval_is_clamped_to_one_byte_of_steps() -> None:
    current = DeviceConfig.from_reply(SAMPLE_CONFIG)
    assert apply_desired(current, DesiredSettings(adv_interval_ms=10)).advertising_interval_steps == 1
    assert apply_desired(current, DesiredSettings(adv_interval_ms=100_000)).advertising_interval_steps == 255
    assert apply_desired(current, DesiredSettings(measure_interval=0)).measure_interval == 1


def test_unset_settings_keep_the_device_values() -> None:
    current = DeviceConfig.from_reply(SAMPLE_CONFIG)
    assert apply_desired(current, DesiredSettings()) == current


def test_short_config_reply_is_padded_with_zeros() -> None:
    config = DeviceConfig.from_reply(bytes.fromhex("555903"))
    assert (config.version_byte, config.flags, config.averaging) == (0x59, 0x03, 0)


def test_mac_reply_with_and_without_length_byte() -> None:
    assert mac_from_reply(bytes.fromhex("100656341238c1a4aabb")) == "A4:C1:38:12:34:56"
    assert mac_from_reply(bytes.fromhex("1056341238c1a4aa")) == "A4:C1:38:12:34:56"
    assert mac_from_reply(bytes.fromhex("1006")) is None


def test_name_limit_counts_utf8_bytes() -> None:
    assert is_valid_name("Temp Łazienka")
    assert not is_valid_name("")
    assert not is_valid_name("ŁŁŁŁŁŁŁŁŁŁ")


def test_known_hardware_passes_and_unknown_needs_override() -> None:
    check_hardware(stock_device("B1.4"), allow_unknown_hardware=False)
    with pytest.raises(FlashingError):
        check_hardware(stock_device("B9.9"), allow_unknown_hardware=False)
    check_hardware(stock_device("B9.9"), allow_unknown_hardware=True)


def test_only_211_stock_needs_the_signed_two_stage_update() -> None:
    assert needs_signed_update(stock_device("B1.4", "2.1.1_0159"))
    assert not needs_signed_update(stock_device("B1.4", "1.0.0_0130"))
    assert {"B1.4", "B1.5", "B1.6"} <= flashing.KNOWN_HARDWARE_REVISIONS


def test_stage_one_is_found_by_address_or_mac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history, "HISTORY_FILE", tmp_path / "devices.jsonl")
    assert not finished_stage_one("UUID-1", "A4:C1:38:00:00:01")
    record_event(EVENT_STAGE1_DONE, address="UUID-OLD", mac="A4:C1:38:00:00:01")
    assert finished_stage_one("UUID-1", "A4:C1:38:00:00:01")
    assert not finished_stage_one("UUID-2", "A4:C1:38:00:00:02")


def test_per_device_settings_keep_only_differences(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings_file, "SETTINGS_FILE", tmp_path / "config.json")
    shared: dict[str, object] = {"adv_interval_ms": 2500, "measure_interval": 4}
    updated = store_settings(shared, {"adv_interval_ms": 10000, "measure_interval": 4}, ["Temp Kuchnia"])
    assert updated[PER_DEVICE_KEY] == {"Temp Kuchnia": {"adv_interval_ms": 10000}}
    assert effective_settings(updated, "Temp Kuchnia")["adv_interval_ms"] == 10000
    assert effective_settings(updated, "Temp Biuro")["adv_interval_ms"] == 2500


def test_shared_settings_drop_conflicting_overrides() -> None:
    document: dict[str, object] = {
        "adv_interval_ms": 2500,
        PER_DEVICE_KEY: {"Temp Kuchnia": {"adv_interval_ms": 10000}},
    }
    updated = store_settings(document, {"adv_interval_ms": 5000}, [])
    assert updated["adv_interval_ms"] == 5000
    assert updated[PER_DEVICE_KEY] == {"Temp Kuchnia": {}}
    assert document[PER_DEVICE_KEY] == {"Temp Kuchnia": {"adv_interval_ms": 10000}}
