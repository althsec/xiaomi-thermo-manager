"""The command line refuses foreign thermometers, never prints secrets into captured output, and asks for the
shared PIN only in a real terminal."""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path

import pytest

from xiaomi_thermo_manager import cli
from xiaomi_thermo_manager.firmware.flashing import FlashOutcome, FlashSafety
from xiaomi_thermo_manager.xiaomi.cloud import CloudDevice
from xiaomi_thermo_manager.xiaomi.cloud_cli import CloudAction, run_cloud_action

FOREIGN = "FOREIGN-UUID"
MAC = "A4:C1:38:00:00:09"


async def must_not_connect(*_: object, **__: object) -> None:
    raise AssertionError("connected to a thermometer that is not mine")


def flash_args(**overrides: object) -> Namespace:
    values: dict[str, object] = {
        "address": FOREIGN,
        "token": None,
        "not_in_mi_home": False,
        "force_hw": False,
        "firmware": "firmware/ATC_v59.bin",
        "allow_unverified_firmware": False,
        "no_pin": True,
    }
    values.update(overrides)
    return Namespace(**values)


@pytest.fixture
def nothing_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "is_owned", lambda _: False)
    monkeypatch.setattr(cli, "connect", must_not_connect)
    monkeypatch.setattr(cli, "flash_thermometer", must_not_connect)


async def test_info_refuses_a_foreign_thermometer(nothing_owned: None) -> None:
    with pytest.raises(SystemExit):
        await cli.command_info(Namespace(address=FOREIGN, not_mine=False))


async def test_flash_refuses_a_thermometer_outside_my_devices_and_mi_home(
    nothing_owned: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def advertised_mac(_: str) -> str:
        return MAC

    monkeypatch.setattr(cli, "flash_target_mac", advertised_mac)
    monkeypatch.setattr(cli, "load_cloud_devices", dict)
    with pytest.raises(SystemExit):
        await cli.command_flash(flash_args())


async def test_override_still_needs_a_person_at_a_terminal(
    nothing_owned: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def advertised_mac(_: str) -> str:
        return MAC

    monkeypatch.setattr(cli, "flash_target_mac", advertised_mac)
    monkeypatch.setattr(cli, "load_cloud_devices", dict)
    with pytest.raises(SystemExit, match="terminal"):
        await cli.command_flash(flash_args(not_in_mi_home=True))  # stdin is not a TTY under pytest


async def test_thermometer_from_my_mi_home_is_flashed_with_the_cloud_token(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str | None, FlashSafety]] = []

    async def advertised_mac(_: str) -> str:
        return MAC

    async def fake_flash(_: str, __: Path, token: str | None, ___: str | None, safety: FlashSafety) -> FlashOutcome:
        calls.append((token, safety))
        return FlashOutcome.ALREADY_PVVX

    cloud_device = CloudDevice("de", "kuchnia", None, "blt.3.x", MAC, "aa" * 12, None)
    monkeypatch.setattr(cli, "is_owned", lambda _: False)
    monkeypatch.setattr(cli, "flash_target_mac", advertised_mac)
    monkeypatch.setattr(cli, "load_cloud_devices", lambda: {MAC: cloud_device})
    monkeypatch.setattr(cli, "flash_thermometer", fake_flash)
    await cli.command_flash(flash_args())
    assert calls == [("aa" * 12, FlashSafety())]


def test_secrets_are_not_printed_into_captured_output() -> None:
    with pytest.raises(SystemExit, match="interactive terminal"):
        run_cloud_action(CloudAction.DEVICES, show_secrets=True)


def test_shared_pin_is_never_read_without_a_terminal() -> None:
    with pytest.raises(SystemExit, match="terminal"):
        cli.prompt_new_shared_pin()


def test_no_argument_can_carry_the_shared_pin() -> None:
    parsed = cli.build_parser().parse_args(["pin", "--new-shared"])
    assert parsed.new_shared is True  # a flag only: the PIN itself is typed at the prompt
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["pin", "--new-shared", "482915"])
