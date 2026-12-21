"""One shared PIN, set on every new thermometer right after flashing - never left open by accident."""

from __future__ import annotations

from pathlib import Path

import keyring
import pytest

from tests.support.fake_gatt import FakeGattClient, make_services
from tests.test_pin import MemoryKeyring
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_SERVICE
from xiaomi_thermo_manager.fleet import pairing_state, provisioning
from xiaomi_thermo_manager.fleet.pairing_state import is_paired, mark_paired
from xiaomi_thermo_manager.fleet.provisioning import (
    ProvisioningRequest,
    ProvisioningResult,
    configure_new_thermometer,
    provision_new_thermometers,
)
from xiaomi_thermo_manager.pvvx.config import DeviceConfig
from xiaomi_thermo_manager.pvvx.pin import (
    FleetPin,
    MissingFleetPinError,
    PinWeakness,
    SetPinOutcome,
    WeakPinError,
    pin_weakness,
)

ADDRESS = "UUID-NEW"
MAC = "A4:C1:38:00:00:07"
SHARED_PIN = 482_915
SAMPLE_CONFIG = bytes.fromhex("555903100a065006a9313100b400")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MemoryKeyring:
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    monkeypatch.setattr(pairing_state, "PAIRING_STATE_FILE", tmp_path / "pairing.json")
    return backend


@pytest.mark.parametrize(
    ("pin", "weakness"),
    [
        (0, PinWeakness.DISABLES_PIN),
        (111_111, PinWeakness.SAME_DIGITS),
        (123_456, PinWeakness.SEQUENCE),
        (654_321, PinWeakness.SEQUENCE),
        (890_123, PinWeakness.SEQUENCE),
        (121_212, PinWeakness.REPEATING),
        (123_123, PinWeakness.REPEATING),
        (123_321, PinWeakness.COMMON),
        (SHARED_PIN, None),
        (40_791, None),
    ],
)
def test_trivial_pins_are_refused(pin: int, weakness: PinWeakness | None) -> None:
    assert pin_weakness(pin) == weakness


def test_shared_pin_round_trip_and_weak_pin_never_stored(store: MemoryKeyring) -> None:
    with pytest.raises(MissingFleetPinError):
        FleetPin().require()
    with pytest.raises(WeakPinError):
        FleetPin().save(123_456)
    assert FleetPin().load() is None
    FleetPin().save(SHARED_PIN)
    assert FleetPin().require() == SHARED_PIN


async def test_nothing_is_flashed_without_a_shared_pin(store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch) -> None:
    async def must_not_scan(_: float) -> dict[str, object]:
        raise AssertionError("scanned although no PIN was set")

    monkeypatch.setattr(provisioning, "scan_for_thermometers", must_not_scan)
    request = ProvisioningRequest(
        scan_seconds=1, firmware=Path("ATC_v59.bin"), name_prefix="Temp ", keep_name=False, allow_unknown_hardware=False
    )
    with pytest.raises(MissingFleetPinError):
        await provision_new_thermometers(request)


async def test_new_thermometer_is_configured_named_and_then_locked(
    store: MemoryKeyring, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps: list[str] = []
    client = FakeGattClient(services=make_services({}, {PVVX_SERVICE}))

    async def fake_connect(_: str) -> FakeGattClient:
        return client

    async def fake_apply(_: object, __: object) -> DeviceConfig:
        steps.append("config")
        return DeviceConfig.from_reply(SAMPLE_CONFIG)

    async def fake_set_name(_: object, name: str) -> str:
        steps.append("name")
        return name

    async def fake_change_pin(_: object, __: object, mac: str, pin: int) -> SetPinOutcome:
        steps.append(f"pin {mac} {pin}")
        return SetPinOutcome.SAVED

    monkeypatch.setattr(provisioning, "connect", fake_connect)
    monkeypatch.setattr(provisioning, "apply_settings", fake_apply)
    monkeypatch.setattr(provisioning, "set_name", fake_set_name)
    monkeypatch.setattr(provisioning, "change_pin_on_device", fake_change_pin)
    for helper in ("record_event", "remember_name", "remember_mac"):
        monkeypatch.setattr(provisioning, helper, lambda *_, **__: None)
    mark_paired(ADDRESS)  # a stale pairing must be dropped: pvvx erases its pairings when the PIN changes

    await configure_new_thermometer(ProvisioningResult(ADDRESS, MAC, "flashed", None, "kuchnia"), "Temp Kuchnia", 4)

    assert steps == ["config", "name", f"pin {MAC} 4"]
    assert not is_paired(ADDRESS)
