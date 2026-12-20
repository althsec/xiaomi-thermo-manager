"""Flashing one thermometer from stock Xiaomi firmware to pvvx.

Stock 2.1.1_xxxx accepts only signed images and only after a Mi login with the cloud token, so it
takes two passes: (1) the signed original 0159c, after which the device reboots by itself, then
(2) pvvx with Xiaomi's signature block appended. Older stock firmware is activated locally instead.
"""

from __future__ import annotations

import asyncio
from enum import Enum
from pathlib import Path

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.device_information import DeviceInformation, read_device_information
from xiaomi_thermo_manager.firmware.ota import run_ota
from xiaomi_thermo_manager.firmware.signature import append_xiaomi_signature
from xiaomi_thermo_manager.firmware.telink_image import validate_telink_image
from xiaomi_thermo_manager.fleet.history import (
    EVENT_ACTIVATED,
    EVENT_FLASHED,
    EVENT_LOGGED_IN,
    EVENT_STAGE1_DONE,
    finished_stage_one,
    record_event,
)
from xiaomi_thermo_manager.paths import SIGNED_ORIGINAL_FIRMWARE, XIAOMI_SIGNATURE_BLOCK
from xiaomi_thermo_manager.xiaomi.mi_auth import MiAuthSession

STOCK_THERMOMETER_NAME = "LYWSD03MMC"
SIGNED_STOCK_FIRMWARE_PREFIX = "2.1.1_"
KNOWN_HARDWARE_REVISIONS = frozenset({"B1.4", "0000", "B1.5", "B1.6", "B1.9", "B1.7", "B2.0", "B1.1"})
HARDWARE_WITH_BLANK_SCREEN_BETWEEN_STAGES = frozenset({"B1.5", "B1.6", "B1.1"})
AUTH_TIMEOUT_SECONDS = 40.0
REBOOT_BETWEEN_STAGES_SECONDS = 15.0


class FlashOutcome(Enum):
    FLASHED = "flashed"
    ALREADY_PVVX = "already_custom"


class FlashingError(RuntimeError):
    pass


def check_hardware(information: DeviceInformation, *, allow_unknown_hardware: bool) -> None:
    if not (information.name or "").startswith(STOCK_THERMOMETER_NAME):
        return
    family = information.hardware_family
    if family not in KNOWN_HARDWARE_REVISIONS:
        message = f"unknown hardware revision '{information.hardware_revision}'"
        if not allow_unknown_hardware:
            raise FlashingError(message + " - not flashing (use --force-hw if you know what you are doing)")
        log(f"  WARNING: {message}, continuing (--force-hw)")
    if family in HARDWARE_WITH_BLANK_SCREEN_BETWEEN_STAGES:
        log(f"  note: HW {family} - the screen may stay blank after stage 1 until pvvx is on")


def needs_signed_update(information: DeviceInformation) -> bool:
    return (information.firmware_revision or "").startswith(SIGNED_STOCK_FIRMWARE_PREFIX)


async def flash_thermometer(
    address: str,
    pvvx_firmware: Path,
    token: str | None,
    mac: str | None = None,
    *,
    allow_unknown_hardware: bool = False,
) -> FlashOutcome:
    """Runs both stages when needed; the second pass reconnects after the device rebooted."""
    while True:
        outcome = await flash_pass(address, pvvx_firmware, token, mac, allow_unknown_hardware=allow_unknown_hardware)
        if outcome is not None:
            return outcome
        log(f"stage 1 done, waiting {REBOOT_BETWEEN_STAGES_SECONDS:.0f}s for reboot before stage 2...")
        log(">>> if the thermometer does not come back within ~1 min, take the battery out and put it back <<<")
        await asyncio.sleep(REBOOT_BETWEEN_STAGES_SECONDS)


async def flash_pass(
    address: str, pvvx_firmware: Path, token: str | None, mac: str | None, *, allow_unknown_hardware: bool
) -> FlashOutcome | None:
    """One connection, one OTA. Returns None after stage 1 (another pass is needed)."""
    image = pvvx_firmware.read_bytes()
    validate_telink_image(image)
    client = await connect(address)
    try:
        information = await read_device_information(client, getattr(client, "name", None))
        log(f"device: {information}")
        if information.runs_pvvx:
            log("already running custom firmware - skipping flash")
            return FlashOutcome.ALREADY_PVVX
        if not information.has_ota_service:
            raise FlashingError("no Telink OTA service on this device")
        check_hardware(information, allow_unknown_hardware=allow_unknown_hardware)
        is_stage_one = False
        if needs_signed_update(information):
            if not token:
                raise FlashingError("stock fw 2.1.1_xxxx: needs cloud token (add device in Mi Home first)")
            is_stage_one = not finished_stage_one(address, mac)
            if is_stage_one:
                image = SIGNED_ORIGINAL_FIRMWARE.read_bytes()
                log(f"stage 1/2: flashing signed original 0159c ({len(image)} bytes)")
            else:
                image = append_xiaomi_signature(image, XIAOMI_SIGNATURE_BLOCK.read_bytes())
                log(f"stage 2/2: pvvx with signature appended, OTA image {len(image)} bytes")
            session = MiAuthSession(client, token=bytes.fromhex(token))
            await session.start()
            log("login with cloud token...")
            await session.login()
            await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
            await session.stop()
            record_event(
                EVENT_LOGGED_IN, address=address, hw=information.hardware_revision, fw=information.firmware_revision
            )
        elif information.has_mi_service:
            session = MiAuthSession(client)
            await session.start()
            log("activation (local, no Xiaomi account)...")
            await session.register()
            await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
            await session.stop()
            record_event(
                EVENT_ACTIVATED, address=address, hw=information.hardware_revision, fw=information.firmware_revision
            )
        log("starting OTA...")
        await run_ota(client, image)
        if is_stage_one:
            record_event(EVENT_STAGE1_DONE, address=address, mac=mac)
            return None
        record_event(EVENT_FLASHED, address=address, mac=mac, firmware=pvvx_firmware.name)
        return FlashOutcome.FLASHED
    finally:
        await disconnect_quietly(client)
