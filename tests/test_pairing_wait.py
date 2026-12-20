"""The PIN must reach the clipboard only when the OS is really asking for it."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from xiaomi_thermo_manager.fleet import operations
from xiaomi_thermo_manager.fleet.operations import wait_until_paired
from xiaomi_thermo_manager.pvvx.pin import PinStatus

MAC = "A4:C1:38:12:34:56"


@pytest.fixture
def copied(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    secrets_copied: list[str] = []

    @contextmanager
    def fake_clipboard(secret: str) -> Iterator[bool]:
        secrets_copied.append(secret)
        yield True

    class FakeVault:
        def current_pin(self, _: str) -> int:
            return 42

        def status(self, _: str) -> PinStatus:
            return PinStatus.ENABLED

    monkeypatch.setattr(operations, "secret_on_clipboard", fake_clipboard)
    monkeypatch.setattr(operations, "PinVault", FakeVault)
    monkeypatch.setattr(operations, "ALREADY_PAIRED_REPLY_SECONDS", 0.05)
    return secrets_copied


def answer_after(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    async def fake_send(*_: object, **__: object) -> bytes:
        await asyncio.sleep(seconds)
        return b"\x55"

    monkeypatch.setattr(operations, "send_command", fake_send)


async def test_already_paired_thermometer_never_touches_clipboard(
    monkeypatch: pytest.MonkeyPatch, copied: list[str]
) -> None:
    answer_after(monkeypatch, 0)
    await wait_until_paired(object(), MAC)  # type: ignore[arg-type]
    assert copied == []


async def test_pairing_dialog_gets_pin_on_clipboard(monkeypatch: pytest.MonkeyPatch, copied: list[str]) -> None:
    answer_after(monkeypatch, 0.2)
    await wait_until_paired(object(), MAC)  # type: ignore[arg-type]
    assert copied == ["000042"]


async def test_pairing_timeout_is_reported(monkeypatch: pytest.MonkeyPatch, copied: list[str]) -> None:
    async def never_answers(*_: object, **__: object) -> bytes:
        await asyncio.sleep(0.1)
        raise TimeoutError

    monkeypatch.setattr(operations, "send_command", never_answers)
    with pytest.raises(TimeoutError):
        await wait_until_paired(object(), MAC)  # type: ignore[arg-type]
    assert copied == ["000042"]
