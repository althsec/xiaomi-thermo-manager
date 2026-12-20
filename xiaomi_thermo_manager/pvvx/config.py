"""pvvx configuration block (command 0x55), see pvvx src/app.h `cfg_t`.

Reply: 55 <version> <flags> <flags2> <temp offset> <humidity offset> <advertising interval>
       <measure interval> <tx power> <connect latency> <lcd tint> <hardware id> <averaging>
Write: the same without the version byte.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.gatt import GattClient, stop_notifications_quietly, write_characteristic
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_COMMAND_CHARACTERISTIC
from xiaomi_thermo_manager.pvvx.commands import Command, command_only

ADVERTISING_INTERVAL_STEP_MS = 62.5
BYTE_MIN_STEPS = 1
BYTE_MAX_STEPS = 255
BYTE_MASK = 0xFF
NIBBLE_BITS = 4
NIBBLE_MASK = 0x0F

FLAG_ADVERTISING_FORMAT_MASK = 0x03
FLAG_COMFORT = 0x04
FLAG_FAHRENHEIT = 0x10
FLAG_SHOW_BATTERY = 0x20
FLAG2_SMILEY_MASK = 0x07
FLAG2_ENCRYPTED = 0x08

CONFIG_FIELD_COUNT = 12
MINIMUM_REPLY_BYTES = 10
WRITABLE_REPLY_SLICE = slice(2, 13)
READ_ATTEMPTS = 4
READ_REPLY_TIMEOUT_SECONDS = 4.0
PAUSE_AFTER_WRITE_SECONDS = 1.0


class AdvertisingFormat(Enum):
    ATC = 0
    PVVX = 1
    MIJIA = 2
    BTHOME_V2 = 3


ADVERTISING_FORMAT_NAMES: dict[str, AdvertisingFormat] = {
    "atc": AdvertisingFormat.ATC,
    "pvvx": AdvertisingFormat.PVVX,
    "mijia": AdvertisingFormat.MIJIA,
    "bthome2": AdvertisingFormat.BTHOME_V2,
}
ADVERTISING_FORMAT_KEYS = {fmt: name for name, fmt in ADVERTISING_FORMAT_NAMES.items()}


@dataclass(frozen=True)
class DeviceConfig:
    version_byte: int
    flags: int
    flags2: int
    temperature_offset: int
    humidity_offset: int
    advertising_interval_steps: int
    measure_interval: int
    tx_power: int
    connect_latency: int
    lcd_tint: int
    hardware_id: int
    averaging: int

    @classmethod
    def from_reply(cls, reply: bytes) -> DeviceConfig:
        values = list(reply[1 : 1 + CONFIG_FIELD_COUNT]) + [0] * CONFIG_FIELD_COUNT
        return cls(*values[:CONFIG_FIELD_COUNT])

    @property
    def advertising_format(self) -> AdvertisingFormat:
        return AdvertisingFormat(self.flags & FLAG_ADVERTISING_FORMAT_MASK)

    @property
    def advertising_format_key(self) -> str:
        return ADVERTISING_FORMAT_KEYS[self.advertising_format]

    @property
    def advertising_interval_ms(self) -> float:
        return self.advertising_interval_steps * ADVERTISING_INTERVAL_STEP_MS

    @property
    def firmware_version(self) -> str:
        return f"{self.version_byte >> NIBBLE_BITS}.{self.version_byte & NIBBLE_MASK}"

    def write_command(self) -> bytes:
        return bytes(
            [
                Command.CONFIG,
                self.flags,
                self.flags2,
                self.temperature_offset & BYTE_MASK,
                self.humidity_offset & BYTE_MASK,
                self.advertising_interval_steps,
                self.measure_interval,
                self.tx_power,
                self.connect_latency,
                self.lcd_tint,
                self.hardware_id,
                self.averaging,
            ]
        )

    def summary(self) -> dict[str, object]:
        return {
            "adv_type": self.advertising_format_key,
            "adv_interval_ms": self.advertising_interval_ms,
            "measure_interval": self.measure_interval,
            "version": self.firmware_version,
            "hver": self.hardware_id,
        }


@dataclass(frozen=True)
class DesiredSettings:
    """Values left as None keep whatever the thermometer has."""

    adv_type: str | None = None
    adv_interval_ms: float | None = None
    measure_interval: int | None = None
    comfort: bool | None = None
    fahrenheit: bool | None = None
    show_battery: bool | None = None
    encrypted: bool | None = None
    smiley: int | None = None


def with_flag(value: int, mask: int, *, is_set: bool | None) -> int:
    if is_set is None:
        return value
    return value | mask if is_set else value & ~mask


def clamp_to_byte_steps(value: int) -> int:
    return max(BYTE_MIN_STEPS, min(BYTE_MAX_STEPS, value))


def apply_desired(current: DeviceConfig, desired: DesiredSettings) -> DeviceConfig:
    flags, flags2 = current.flags, current.flags2
    if desired.adv_type:
        flags = (flags & ~FLAG_ADVERTISING_FORMAT_MASK) | ADVERTISING_FORMAT_NAMES[desired.adv_type].value
    flags = with_flag(flags, FLAG_COMFORT, is_set=desired.comfort)
    flags = with_flag(flags, FLAG_FAHRENHEIT, is_set=desired.fahrenheit)
    flags = with_flag(flags, FLAG_SHOW_BATTERY, is_set=desired.show_battery)
    flags2 = with_flag(flags2, FLAG2_ENCRYPTED, is_set=desired.encrypted)
    if desired.smiley is not None:
        flags2 = (flags2 & ~FLAG2_SMILEY_MASK) | (desired.smiley & FLAG2_SMILEY_MASK)
    interval_steps = current.advertising_interval_steps
    if desired.adv_interval_ms:
        interval_steps = clamp_to_byte_steps(round(desired.adv_interval_ms / ADVERTISING_INTERVAL_STEP_MS))
    measure_interval = (
        current.measure_interval if desired.measure_interval is None else clamp_to_byte_steps(desired.measure_interval)
    )
    return DeviceConfig(
        version_byte=current.version_byte,
        flags=flags,
        flags2=flags2,
        temperature_offset=current.temperature_offset,
        humidity_offset=current.humidity_offset,
        advertising_interval_steps=interval_steps,
        measure_interval=measure_interval,
        tx_power=current.tx_power,
        connect_latency=current.connect_latency,
        lcd_tint=current.lcd_tint,
        hardware_id=current.hardware_id,
        averaging=current.averaging,
    )


async def read_config_reply(client: GattClient) -> bytes:
    reply: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    def on_notification(_: object, data: bytearray) -> None:
        received = bytes(data)
        if received and received[0] == Command.CONFIG and len(received) >= MINIMUM_REPLY_BYTES and not reply.done():
            reply.set_result(received)

    await client.start_notify(PVVX_COMMAND_CHARACTERISTIC, on_notification)
    try:
        for attempt in range(READ_ATTEMPTS):
            await write_characteristic(client, PVVX_COMMAND_CHARACTERISTIC, command_only(Command.CONFIG))
            try:
                return await asyncio.wait_for(asyncio.shield(reply), READ_REPLY_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                log(f"  no config reply (attempt {attempt + 1}), retrying...")
        raise TimeoutError("device did not return its config")
    finally:
        await stop_notifications_quietly(client, PVVX_COMMAND_CHARACTERISTIC)


async def read_config(client: GattClient) -> DeviceConfig:
    return DeviceConfig.from_reply(await read_config_reply(client))


def describe(config: DeviceConfig) -> str:
    return (
        f"adv={config.advertising_format_key} interval={config.advertising_interval_ms}ms"
        f" meas=x{config.measure_interval}"
    )


async def apply_settings(client: GattClient, desired: DesiredSettings) -> DeviceConfig:
    """Read-modify-write; nothing is written when the thermometer already matches."""
    reply = await read_config_reply(client)
    current = DeviceConfig.from_reply(reply)
    log(f"  current cfg: {reply.hex()} -> {describe(current)}")
    wanted = apply_desired(current, desired)
    command = wanted.write_command()
    if command[1:] == reply[WRITABLE_REPLY_SLICE]:
        log("  config already as requested")
        return current
    log(f"  write cfg: {command.hex()}")
    await write_characteristic(client, PVVX_COMMAND_CHARACTERISTIC, command)
    await asyncio.sleep(PAUSE_AFTER_WRITE_SECONDS)
    written = await read_config(client)
    log(f"  new cfg: {describe(written)}")
    return written
