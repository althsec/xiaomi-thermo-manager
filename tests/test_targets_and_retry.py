"""Bug 2026-12-20: of three selected thermometers only two got the PIN, with no message about the third."""

from __future__ import annotations

import pytest
from bleak import BleakClient

from xiaomi_thermo_manager.fleet import operations
from xiaomi_thermo_manager.fleet.operations import OperationResult, OperationStatus, Target, run_on_each
from xiaomi_thermo_manager.fleet.registry import OwnedDevice
from xiaomi_thermo_manager.ui.live_readings import TARGET_SEEN_WITHIN_SECONDS, LiveReading, select_targets

NOW = 1_000_000.0
OWNED = {
    address: OwnedDevice(address, name, None, None, None, None)
    for address, name in [("A", "Temp Biuro"), ("B", "Temp Kuchnia"), ("C", "Temp Salon")]
}


def heard(seconds_ago: float, rssi: int) -> LiveReading:
    return LiveReading(rssi=rssi, seen_at=NOW - seconds_ago)


def test_selected_thermometer_not_heard_recently_is_reported_not_dropped() -> None:
    live = {"A": heard(5, -60), "B": heard(10, -70), "C": heard(TARGET_SEEN_WITHIN_SECONDS + 1, -81)}
    selection = select_targets(OWNED, {"A", "B", "C"}, live, NOW)
    assert [target.name for target in selection.in_range] == ["Temp Biuro", "Temp Kuchnia"]
    assert selection.out_of_range_names == ["Temp Salon"]


def test_never_heard_and_unselected_thermometers() -> None:
    selection = select_targets(OWNED, {"A", "C"}, {"A": heard(5, -60)}, NOW)
    assert [target.address for target in selection.in_range] == ["A"]
    assert selection.out_of_range_names == ["Temp Salon"]


def test_nothing_selected_means_all_strongest_first() -> None:
    live = {"A": heard(5, -80), "B": heard(5, -50), "C": heard(5, -65)}
    selection = select_targets(OWNED, set(), live, NOW)
    assert [target.address for target in selection.in_range] == ["B", "C", "A"]
    assert selection.out_of_range_names == []


async def test_unreachable_thermometer_gets_one_more_try(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[str] = []

    async def flaky_run_on_one(target: Target, _: operations.DeviceAction) -> OperationResult:
        attempts.append(target.name)
        if target.name == "Temp Salon" and attempts.count("Temp Salon") == 1:
            return OperationResult(target.name, OperationStatus.UNREACHABLE, "timeout")
        return OperationResult(target.name, OperationStatus.DONE, "ok")

    async def unused_action(_: BleakClient, __: Target) -> str:
        return "ok"

    monkeypatch.setattr(operations, "run_on_one", flaky_run_on_one)
    targets = [Target("A", "Temp Biuro", -60), Target("C", "Temp Salon", -81)]
    results = await run_on_each(targets, unused_action)
    assert attempts == ["Temp Biuro", "Temp Salon", "Temp Salon"]
    assert [result.status for result in results] == [OperationStatus.DONE, OperationStatus.DONE]


async def test_failed_action_is_not_repeated(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[str] = []

    async def failing_run_on_one(target: Target, _: operations.DeviceAction) -> OperationResult:
        attempts.append(target.name)
        return OperationResult(target.name, OperationStatus.FAILED, "error")

    async def unused_action(_: BleakClient, __: Target) -> str:
        return "ok"

    monkeypatch.setattr(operations, "run_on_one", failing_run_on_one)
    results = await run_on_each([Target("A", "Temp Biuro", -60)], unused_action)
    assert attempts == ["Temp Biuro"]
    assert results[0].status == OperationStatus.FAILED
