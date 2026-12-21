"""Pairing with a PIN-protected thermometer: the user types the PIN, and only when a pairing is expected."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from xiaomi_thermo_manager.fleet import operations, pairing_state
from xiaomi_thermo_manager.fleet.operations import UnexpectedPairingError, wait_until_paired
from xiaomi_thermo_manager.fleet.pairing_state import forget_pairing, is_paired, mark_paired

ADDRESS = "8B5C1E2A-0000-4000-8000-000000000001"


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    messages: list[str] = []
    monkeypatch.setattr(pairing_state, "PAIRING_STATE_FILE", tmp_path / "pairing.json")
    monkeypatch.setattr(operations, "ALREADY_PAIRED_REPLY_SECONDS", 0.05)
    monkeypatch.setattr(operations, "log", messages.append)
    return messages


def answer_after(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    async def fake_send(*_: object, **__: object) -> bytes:
        await asyncio.sleep(seconds)
        return b"\x55"

    monkeypatch.setattr(operations, "send_command", fake_send)


def test_pin_never_goes_through_the_clipboard() -> None:
    assert not hasattr(operations, "secret_on_clipboard")
    assert not (Path(operations.__file__).parent.parent / "clipboard.py").exists()


async def test_answering_thermometer_is_remembered_as_paired(
    monkeypatch: pytest.MonkeyPatch, logged: list[str]
) -> None:
    answer_after(monkeypatch, 0)
    await wait_until_paired(object(), ADDRESS)  # type: ignore[arg-type]
    assert is_paired(ADDRESS)
    assert logged == []


async def test_first_pairing_tells_the_user_to_type_the_pin(monkeypatch: pytest.MonkeyPatch, logged: list[str]) -> None:
    answer_after(monkeypatch, 0.2)
    await wait_until_paired(object(), ADDRESS)  # type: ignore[arg-type]
    assert is_paired(ADDRESS)
    assert any("PIN protected" in message and "type" in message for message in logged)
    assert not any("paste" in message.lower() or "clipboard" in message.lower() for message in logged)


async def test_pairing_request_from_an_already_paired_thermometer_stops_everything(
    monkeypatch: pytest.MonkeyPatch, logged: list[str]
) -> None:
    mark_paired(ADDRESS)
    answer_after(monkeypatch, 0.5)
    started = asyncio.get_running_loop().time()
    with pytest.raises(UnexpectedPairingError):
        await wait_until_paired(object(), ADDRESS)  # type: ignore[arg-type]
    assert asyncio.get_running_loop().time() - started < 0.4  # did not keep waiting for a PIN
    assert any("do NOT type the PIN" in message for message in logged)


async def test_after_forgetting_the_pairing_it_is_expected_again(
    monkeypatch: pytest.MonkeyPatch, logged: list[str]
) -> None:
    mark_paired(ADDRESS)
    forget_pairing(ADDRESS)
    answer_after(monkeypatch, 0.2)
    await wait_until_paired(object(), ADDRESS)  # type: ignore[arg-type]
    assert is_paired(ADDRESS)


async def test_pairing_timeout_is_reported(monkeypatch: pytest.MonkeyPatch, logged: list[str]) -> None:
    async def never_answers(*_: object, **__: object) -> bytes:
        await asyncio.sleep(0.1)
        raise TimeoutError

    monkeypatch.setattr(operations, "send_command", never_answers)
    with pytest.raises(TimeoutError):
        await wait_until_paired(object(), ADDRESS)  # type: ignore[arg-type]
    assert not is_paired(ADDRESS)
