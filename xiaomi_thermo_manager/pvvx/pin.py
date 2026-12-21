"""Connection PIN for pvvx thermometers.

With a PIN set, pvvx accepts commands and firmware updates only over an
authenticated (LE Secure Connections, passkey) link: the host has to pair once
and type the PIN. Advertisements (BTHome readings) are not affected.
Source: pvvx/ATC_MiThermometer src/cmd_parser.c (CMD_ID_PINCODE) and src/app_att.c
(`my_att_init`: with a PIN the command and OTA characteristics need ATT_PERMISSIONS_SECURE_CONN_RDWR).

By default every thermometer gets the same PIN, chosen by the user so it can be remembered and typed into the
OS pairing dialog (the PIN is never put on the clipboard). It is kept in the keyring so new thermometers get it
right after flashing. Trivial PINs are refused. One PIN for all is a deliberate trade-off: whoever learns it can
pair with every thermometer - the random-per-device mode stays available.
"""

from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Final, Protocol

from xiaomi_thermo_manager.bluetooth.gatt import GattClient
from xiaomi_thermo_manager.pvvx.commands import Command, send_command
from xiaomi_thermo_manager.secret_store import SERVICE_PREFIX, read_secret, write_secret

PIN_DIGIT_COUNT = 6
DISABLED_PIN = 0
LOWEST_PIN = 1
HIGHEST_PIN = 999_999

FLEET_PIN_ENTRY = "fleet"
# A few PINs that people pick most often and that the pattern checks below do not catch.
COMMON_PINS = frozenset(
    {"112233", "111222", "123321", "123654", "147258", "147852", "159357", "159753", "258369", "741852", "789456"}
)
REPEATING_PERIODS = (2, 3)
DIGIT_BASE = 10

COMMAND_SET_PIN = Command.SET_PIN
PIN_BYTE_ORDER: Final = "little"
PIN_FIELD_SIZE_BYTES = 4
SET_PIN_REPLY_TIMEOUT_SECONDS = 8.0

SET_PIN_REPLY_LENGTH = 2
PIN_KEYRING_SERVICE = SERVICE_PREFIX + "-pin"


class SetPinOutcome(Enum):
    SAVED = "saved"
    UNCHANGED = "unchanged"
    FLASH_ERROR = "flash_error"
    NO_REPLY = "no_reply"
    UNKNOWN_REPLY = "unknown_reply"


SET_PIN_REPLY_CODES: dict[int, SetPinOutcome] = {
    0x00: SetPinOutcome.UNCHANGED,
    0x01: SetPinOutcome.SAVED,
    0x03: SetPinOutcome.FLASH_ERROR,
}


class PinWeakness(Enum):
    DISABLES_PIN = "disables_pin"
    SAME_DIGITS = "same_digits"
    SEQUENCE = "sequence"
    REPEATING = "repeating"
    COMMON = "common"


class WeakPinError(ValueError):
    def __init__(self, weakness: PinWeakness) -> None:
        super().__init__(f"PIN too easy to guess ({weakness.value})")
        self.weakness = weakness


class MissingFleetPinError(LookupError):
    pass


class PinStatus(Enum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    UNCONFIRMED = "unconfirmed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class StoredPin:
    pin: int
    previous_pin: int
    is_confirmed: bool

    @property
    def status(self) -> PinStatus:
        if not self.is_confirmed:
            return PinStatus.UNCONFIRMED
        return PinStatus.DISABLED if self.pin == DISABLED_PIN else PinStatus.ENABLED


class CommandSender(Protocol):
    async def __call__(self, command: bytes, reply_id: int, timeout_seconds: float) -> bytes | None: ...


def format_pin(pin: int) -> str:
    return str(pin).zfill(PIN_DIGIT_COUNT)


def parse_pin(text: str) -> int | None:
    """Exactly six digits; 000000 means 'disable'."""
    cleaned = text.strip()
    if len(cleaned) != PIN_DIGIT_COUNT or not cleaned.isdigit():
        return None
    return int(cleaned)


def generate_pin() -> int:
    return LOWEST_PIN + secrets.randbelow(HIGHEST_PIN - LOWEST_PIN + 1)


def pin_weakness(pin: int) -> PinWeakness | None:
    """Why a PIN the user typed is too easy to guess, or None. Cannot catch birthdays - it says so in the UI."""
    digits = format_pin(pin)
    steps = {(int(after) - int(before)) % DIGIT_BASE for before, after in zip(digits, digits[1:], strict=False)}
    if pin == DISABLED_PIN:
        return PinWeakness.DISABLES_PIN
    if len(set(digits)) == 1:
        return PinWeakness.SAME_DIGITS
    if steps in ({1}, {DIGIT_BASE - 1}):
        return PinWeakness.SEQUENCE
    if any(digits == digits[:period] * (PIN_DIGIT_COUNT // period) for period in REPEATING_PERIODS):
        return PinWeakness.REPEATING
    if digits in COMMON_PINS:
        return PinWeakness.COMMON
    return None


def build_set_pin_command(pin: int) -> bytes:
    if not DISABLED_PIN <= pin <= HIGHEST_PIN:
        raise ValueError("PIN must be 000000..999999")
    return bytes([COMMAND_SET_PIN]) + pin.to_bytes(PIN_FIELD_SIZE_BYTES, PIN_BYTE_ORDER)


def interpret_set_pin_reply(reply: bytes | None) -> SetPinOutcome:
    if reply is None:
        return SetPinOutcome.NO_REPLY
    if len(reply) < SET_PIN_REPLY_LENGTH or reply[0] != COMMAND_SET_PIN:
        return SetPinOutcome.UNKNOWN_REPLY
    return SET_PIN_REPLY_CODES.get(reply[1], SetPinOutcome.UNKNOWN_REPLY)


def normalize_mac(mac: str) -> str:
    return mac.strip().upper()


class PinVault:
    """PINs in the OS keyring (macOS Keychain), one entry per thermometer MAC.

    The new PIN is written *before* it is sent, so a lost reply never leaves the
    user with a PIN that exists only on the device.
    """

    def __init__(self, service: str = PIN_KEYRING_SERVICE) -> None:
        self.service = service

    def load(self, mac: str) -> StoredPin | None:
        raw = read_secret(self.service, normalize_mac(mac))
        if raw is None:
            return None
        fields = json.loads(raw)
        return StoredPin(
            pin=int(fields["pin"]), previous_pin=int(fields["previous_pin"]), is_confirmed=bool(fields["is_confirmed"])
        )

    def status(self, mac: str) -> PinStatus:
        stored = self.load(mac)
        return stored.status if stored else PinStatus.UNKNOWN

    def current_pin(self, mac: str) -> int:
        stored = self.load(mac)
        return stored.pin if stored else DISABLED_PIN

    def save(self, mac: str, stored: StoredPin) -> None:
        write_secret(self.service, normalize_mac(mac), json.dumps(asdict(stored)))

    def begin_change(self, mac: str, new_pin: int) -> None:
        self.save(mac, StoredPin(pin=new_pin, previous_pin=self.current_pin(mac), is_confirmed=False))

    def confirm(self, mac: str) -> None:
        stored = self.load(mac)
        if stored:
            self.save(mac, StoredPin(pin=stored.pin, previous_pin=stored.previous_pin, is_confirmed=True))

    def roll_back(self, mac: str) -> None:
        stored = self.load(mac)
        if stored:
            self.save(mac, StoredPin(pin=stored.previous_pin, previous_pin=stored.previous_pin, is_confirmed=True))


class FleetPin:
    """The one PIN shared by all thermometers, in the keyring next to the per-device entries."""

    def __init__(self, service: str = PIN_KEYRING_SERVICE) -> None:
        self.service = service

    def load(self) -> int | None:
        raw = read_secret(self.service, FLEET_PIN_ENTRY)
        return int(json.loads(raw)["pin"]) if raw else None

    def require(self) -> int:
        pin = self.load()
        if pin is None:
            raise MissingFleetPinError(
                "no shared PIN yet - set it first (app: p; command line, typed by you in Terminal: "
                "./thermo pin --new-shared)"
            )
        return pin

    def save(self, pin: int) -> None:
        weakness = pin_weakness(pin)
        if weakness is not None:
            raise WeakPinError(weakness)
        write_secret(self.service, FLEET_PIN_ENTRY, json.dumps({"pin": pin}))


async def change_pin(send_command: CommandSender, vault: PinVault, mac: str, new_pin: int) -> SetPinOutcome:
    """Store, send, then confirm or roll back depending on the device's answer."""
    vault.begin_change(mac, new_pin)
    try:
        reply = await send_command(build_set_pin_command(new_pin), COMMAND_SET_PIN, SET_PIN_REPLY_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        reply = None
    outcome = interpret_set_pin_reply(reply)
    match outcome:
        case SetPinOutcome.SAVED | SetPinOutcome.UNCHANGED:
            vault.confirm(mac)
        case SetPinOutcome.FLASH_ERROR:
            vault.roll_back(mac)
        case SetPinOutcome.NO_REPLY | SetPinOutcome.UNKNOWN_REPLY:
            pass  # both PINs stay in the keyring until the user checks which one the device has
    return outcome


async def change_pin_on_device(client: GattClient, vault: PinVault, mac: str, new_pin: int) -> SetPinOutcome:
    async def send(command: bytes, reply_id: int, timeout_seconds: float) -> bytes | None:
        return await send_command(client, command, reply_to=Command(reply_id), timeout_seconds=timeout_seconds)

    return await change_pin(send, vault, mac, new_pin)
