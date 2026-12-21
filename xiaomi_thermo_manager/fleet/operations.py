"""Run one action on many of the user's thermometers: scan, connect one by one, pair if needed, act, disconnect."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum

from bleak import BleakClient

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.device_information import DeviceInformation, read_device_information
from xiaomi_thermo_manager.bluetooth.scanning import scan_for_thermometers
from xiaomi_thermo_manager.fleet.pairing_state import is_paired, mark_paired
from xiaomi_thermo_manager.fleet.registry import (
    FIRMWARE_PVVX,
    FIRMWARE_XIAOMI,
    is_owned,
    load_owned_devices,
    remember_firmware,
)
from xiaomi_thermo_manager.fleet.selection import select_by_name
from xiaomi_thermo_manager.host_system import HostSystem, current_host_system
from xiaomi_thermo_manager.pvvx.commands import Command, command_only, send_command
from xiaomi_thermo_manager.pvvx.config import read_config
from xiaomi_thermo_manager.pvvx.pin import PinStatus, PinVault
from xiaomi_thermo_manager.safe_text import clean, error_text, quoted

OPERATION_CONNECT_ATTEMPTS = 2
PAIRING_WAIT_SECONDS = 90.0
# A thermometer this computer is already paired with answers at once; silence means the OS is asking for the PIN.
ALREADY_PAIRED_REPLY_SECONDS = 3.0
PAIRING_INSTRUCTIONS = {
    HostSystem.MACOS: "macOS asks for a pairing code - type your thermometer PIN (the app shows it: Shift+P)",
    HostSystem.WINDOWS: "Windows does not ask by itself: pair it first in Settings > Bluetooth & devices > Add device "
    "and type its PIN",
    HostSystem.LINUX: "type its PIN when the system asks; without a desktop pair it first (bluetoothctl, pair <MAC>)",
}
UNEXPECTED_PAIRING_WARNING = (
    "it was already paired with this computer, so it should not ask for the PIN again. Someone may be "
    "impersonating it to learn the PIN: cancel the system pairing dialog and do NOT type the PIN. If you removed "
    "the pairing in the Bluetooth settings yourself, choose 'pair again' (app: p; ./thermo pin --forget-pairing)"
)
PIN_GUARDED_STATUSES = (PinStatus.ENABLED, PinStatus.UNCONFIRMED)
ADDRESS_PREVIEW_LENGTH = 8


@dataclass(frozen=True)
class Target:
    address: str
    name: str
    rssi: int


class OperationStatus(Enum):
    DONE = "done"
    UNREACHABLE = "unreachable"
    NOT_PVVX = "not_pvvx"
    FAILED = "failed"


@dataclass(frozen=True)
class OperationResult:
    name: str
    status: OperationStatus
    detail: str


DeviceAction = Callable[[BleakClient, Target], Awaitable[str]]


class NoMatchingThermometerError(LookupError):
    pass


class UnexpectedPairingError(RuntimeError):
    pass


async def find_targets(scan_seconds: float, only: str | None = None, skip: str | None = None) -> list[Target]:
    owned = select_by_name(load_owned_devices(), only, skip)
    if not owned:
        raise NoMatchingThermometerError("no thermometer matches --only/--skip")
    log(f"targets: {', '.join(quoted(device.name) for device in owned.values())}")
    log(f"scanning {scan_seconds:.0f}s...")
    found = await scan_for_thermometers(scan_seconds)
    targets = [
        Target(address, result.name, result.rssi) for address, result in found.items() if is_owned(address, owned)
    ]
    seen = {target.address.upper() for target in targets}
    missing = [
        device.name
        for device in owned.values()
        if device.address.upper() not in seen and (device.mac or "").upper() not in seen
    ]
    if missing:
        log(f"not in range: {', '.join(quoted(name) for name in missing)}")
    return sorted(targets, key=lambda target: -target.rssi)


def protected_mac(address: str) -> str | None:
    """MAC of the thermometer if it has a PIN, else None."""
    device = load_owned_devices().get(address)
    if device is None or not device.mac:
        return None
    return device.mac if PinVault().status(device.mac) in PIN_GUARDED_STATUSES else None


def is_pin_protected(address: str) -> bool:
    return protected_mac(address) is not None


async def wait_until_paired(client: BleakClient, address: str) -> None:
    """The first protected command makes the OS show its pairing dialog when this computer is not paired yet.

    Expected only on the first connection from this computer or after a PIN change; at any other time the
    request is treated as a possible impersonation and the operation on this thermometer stops.
    """
    reply = asyncio.create_task(
        send_command(
            client, command_only(Command.CONFIG), reply_to=Command.CONFIG, timeout_seconds=PAIRING_WAIT_SECONDS
        )
    )
    try:
        answered, _ = await asyncio.wait({reply}, timeout=ALREADY_PAIRED_REPLY_SECONDS)
        if not answered:
            if is_paired(address):
                log("  WARNING: " + UNEXPECTED_PAIRING_WARNING)
                raise UnexpectedPairingError("unexpected pairing request - PIN not to be typed, operation stopped")
            log("  PIN protected - " + PAIRING_INSTRUCTIONS[current_host_system()])
        await reply
        mark_paired(address)
    finally:
        reply.cancel()


async def remember_versions(client: BleakClient, target: Target, information: DeviceInformation) -> None:
    """Store hardware/firmware while connected anyway."""
    try:
        version: str | None
        if information.runs_pvvx:
            # pvvx's Device Information says only "github.com/pvvx"; the real version is in its config block.
            firmware, version = FIRMWARE_PVVX, (await read_config(client)).firmware_version
        else:
            firmware, version = FIRMWARE_XIAOMI, clean(information.firmware_revision) or None
        hardware = clean(information.hardware_revision) or None
        remember_firmware(target.address, hardware, firmware, version)
        log(f"  hardware {quoted(hardware)} · firmware {firmware} {quoted(version)}")
    except Exception as error:
        log(f"  version read failed (ignored): {error_text(error)}")


async def run_on_each(targets: list[Target], action: DeviceAction) -> list[OperationResult]:
    """Unreachable thermometers get one more try at the end: nothing was done to them, so a retry is safe."""
    results = {target.address: await run_on_one(target, action) for target in targets}
    unreachable = [target for target in targets if results[target.address].status == OperationStatus.UNREACHABLE]
    if unreachable:
        log(f"=== retrying unreachable: {', '.join(quoted(target.name) for target in unreachable)}")
        for target in unreachable:
            results[target.address] = await run_on_one(target, action)
    log("=== summary")
    for result in results.values():
        outcome = clean(result.detail, 120) if result.status == OperationStatus.DONE else result.status.value
        log(f"  {quoted(result.name)}: {outcome}")
    return list(results.values())


async def run_on_one(target: Target, action: DeviceAction) -> OperationResult:
    log(f"=== {quoted(target.name)} ({target.address[:ADDRESS_PREVIEW_LENGTH]}, rssi {target.rssi})")
    try:
        client = await connect(target.address, attempts=OPERATION_CONNECT_ATTEMPTS)
    except Exception as error:
        log(f"  cannot connect: {error_text(error)}")
        return OperationResult(target.name, OperationStatus.UNREACHABLE, error_text(error))
    try:
        return await act_on_connected(client, target, action)
    except Exception as error:
        log(f"  FAILED: {error_text(error)}")
        return OperationResult(target.name, OperationStatus.FAILED, error_text(error))
    finally:
        await disconnect_quietly(client)


async def act_on_connected(client: BleakClient, target: Target, action: DeviceAction) -> OperationResult:
    information = await read_device_information(client, target.name)
    if information.runs_pvvx and is_pin_protected(target.address):
        await wait_until_paired(client, target.address)
    await remember_versions(client, target, information)
    if not information.runs_pvvx:
        log("  not pvvx firmware - skipped")
        return OperationResult(target.name, OperationStatus.NOT_PVVX, "")
    return OperationResult(target.name, OperationStatus.DONE, await action(client, target))
