from __future__ import annotations

import asyncio

import keyring
import pytest
from keyring.backend import KeyringBackend

from xiaomi_thermo_manager.pvvx import pin as pin_code
from xiaomi_thermo_manager.pvvx.pin import (
    DISABLED_PIN,
    PinStatus,
    PinVault,
    SetPinOutcome,
    build_set_pin_command,
    change_pin,
    format_pin,
    generate_pin,
    interpret_set_pin_reply,
    parse_pin,
)

TEST_MAC = "a4:c1:38:00:00:01"
EXAMPLE_PIN = 123456


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.entries.pop((service, username), None)


@pytest.fixture(autouse=True)
def memory_keyring() -> MemoryKeyring:
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    return backend


def replying(reply: bytes | None) -> pin_code.CommandSender:
    async def send(command: bytes, reply_id: int, timeout_seconds: float) -> bytes | None:
        return reply

    return send


def test_command_is_little_endian_uint32() -> None:
    assert build_set_pin_command(EXAMPLE_PIN) == bytes([0x70, 0x40, 0xE2, 0x01, 0x00])
    assert build_set_pin_command(DISABLED_PIN) == bytes([0x70, 0, 0, 0, 0])


def test_command_rejects_out_of_range() -> None:
    with pytest.raises(ValueError):
        build_set_pin_command(1_000_000)


def test_parse_and_format() -> None:
    assert parse_pin("012345") == 12345
    assert parse_pin(" 000000 ") == DISABLED_PIN
    assert parse_pin("12345") is None
    assert parse_pin("12a456") is None
    assert format_pin(42) == "000042"


def test_generated_pin_is_never_disabled() -> None:
    assert all(1 <= generate_pin() <= 999_999 for _ in range(1000))


def test_reply_codes() -> None:
    assert interpret_set_pin_reply(bytes([0x70, 0x01])) == SetPinOutcome.SAVED
    assert interpret_set_pin_reply(bytes([0x70, 0x00])) == SetPinOutcome.UNCHANGED
    assert interpret_set_pin_reply(bytes([0x70, 0x03])) == SetPinOutcome.FLASH_ERROR
    assert interpret_set_pin_reply(None) == SetPinOutcome.NO_REPLY
    assert interpret_set_pin_reply(bytes([0x55, 0x01])) == SetPinOutcome.UNKNOWN_REPLY


def test_saved_pin_is_confirmed() -> None:
    vault = PinVault()
    assert vault.status(TEST_MAC) == PinStatus.UNKNOWN
    assert asyncio.run(change_pin(replying(bytes([0x70, 0x01])), vault, TEST_MAC, EXAMPLE_PIN)) == SetPinOutcome.SAVED
    stored = vault.load(TEST_MAC.upper())
    assert stored is not None and stored.pin == EXAMPLE_PIN and stored.status == PinStatus.ENABLED


def test_lost_reply_keeps_both_pins() -> None:
    vault = PinVault()
    asyncio.run(change_pin(replying(None), vault, TEST_MAC, EXAMPLE_PIN))
    stored = vault.load(TEST_MAC)
    assert stored is not None
    assert stored.status == PinStatus.UNCONFIRMED
    assert (stored.pin, stored.previous_pin) == (EXAMPLE_PIN, DISABLED_PIN)


def test_flash_error_rolls_back() -> None:
    vault = PinVault()
    asyncio.run(change_pin(replying(bytes([0x70, 0x03])), vault, TEST_MAC, EXAMPLE_PIN))
    assert vault.status(TEST_MAC) == PinStatus.DISABLED


def test_disabling_marks_disabled() -> None:
    vault = PinVault()
    asyncio.run(change_pin(replying(bytes([0x70, 0x01])), vault, TEST_MAC, EXAMPLE_PIN))
    asyncio.run(change_pin(replying(bytes([0x70, 0x01])), vault, TEST_MAC, DISABLED_PIN))
    assert vault.status(TEST_MAC) == PinStatus.DISABLED
