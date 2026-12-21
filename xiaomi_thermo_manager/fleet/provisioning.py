"""New thermometers: find stock ones that are in the user's Mi Home, flash, configure, name and lock them.

Locking means setting the shared PIN as the very last step on the same connection: from then on pvvx accepts
commands and firmware only from a host paired with that PIN. The shared PIN must exist before anything is
flashed, so a thermometer is never left open by accident (`leave_unprotected` is the explicit opt-out).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from bleak import BleakClient

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.gatt import has_service
from xiaomi_thermo_manager.bluetooth.scanning import looks_like_mac, normalize_mac, scan_for_thermometers
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_SERVICE
from xiaomi_thermo_manager.firmware.flashing import FlashOutcome, FlashSafety, flash_thermometer
from xiaomi_thermo_manager.fleet.history import EVENT_CONFIG, EVENT_NAME, EVENT_PIN, record_event
from xiaomi_thermo_manager.fleet.pairing_state import forget_pairing
from xiaomi_thermo_manager.fleet.registry import remember_mac, remember_name, update_owned_device
from xiaomi_thermo_manager.fleet.settings_file import desired_settings_for
from xiaomi_thermo_manager.pvvx.config import apply_settings
from xiaomi_thermo_manager.pvvx.identity import ble_name_from_cloud, read_mac, set_name
from xiaomi_thermo_manager.pvvx.pin import FleetPin, PinVault, SetPinOutcome, change_pin_on_device
from xiaomi_thermo_manager.safe_text import error_text, quoted
from xiaomi_thermo_manager.xiaomi.cloud import CloudDevice, XiaomiCloud

FLASHED_NAME_PREFIX = "ATC_"
MAC_SUFFIX_LENGTH = 6
REBOOT_INTO_PVVX_SECONDS = 20.0
CONFIGURE_ATTEMPTS = 4
PAUSE_BETWEEN_CONFIGURE_ATTEMPTS_SECONDS = 15.0
FAILED = "failed"
PIN_SET_OUTCOMES = (SetPinOutcome.SAVED, SetPinOutcome.UNCHANGED)


@dataclass(frozen=True)
class ProvisioningRequest:
    scan_seconds: float
    firmware: Path
    name_prefix: str
    keep_name: bool
    allow_unknown_hardware: bool
    leave_unprotected: bool = False
    allow_unverified_firmware: bool = False


@dataclass(frozen=True)
class ProvisioningResult:
    address: str
    mac: str
    outcome: str
    error: str | None
    cloud_name: str | None


def load_cloud_devices() -> dict[str, CloudDevice]:
    try:
        devices = XiaomiCloud().ble_devices()
        log(f"cloud: {len(devices)} BLE device(s) in Mi Home")
    except Exception as error:
        log(f"cloud unavailable ({error_text(error)}) - only devices with older stock fw can be flashed")
        devices = []
    return {normalize_mac(device.mac): device for device in devices if device.mac}


def placeholder_name(mac: str) -> str:
    return FLASHED_NAME_PREFIX + mac.replace(":", "")[-MAC_SUFFIX_LENGTH:]


def pin_for_new_thermometers(*, leave_unprotected: bool) -> int | None:
    """The shared PIN, required before flashing; None only on explicit opt-out."""
    if leave_unprotected:
        log("WARNING: --no-pin - new thermometers stay open: anyone in range can reflash or reconfigure them")
        return None
    return FleetPin().require()


async def lock_with_pin(client: BleakClient, address: str, mac: str | None, pin: int) -> SetPinOutcome:
    """Set the shared PIN on a freshly flashed thermometer (on the connection that configured it)."""
    known_mac = mac or await read_mac(client)
    if not known_mac:
        log("  WARNING: MAC unknown - PIN NOT SET, this thermometer is still open (run macs, then pin --shared)")
        return SetPinOutcome.NO_REPLY
    remember_mac(address, known_mac)
    outcome = await change_pin_on_device(client, PinVault(), known_mac, pin)
    forget_pairing(address)  # pvvx erases its pairings when the PIN changes
    record_event(EVENT_PIN, address=address, mac=known_mac, outcome=outcome.value, enabled=True)
    if outcome in PIN_SET_OUTCOMES:
        log("  PIN set - from now on only computers paired with the PIN can change or reflash it")
    else:
        log(f"  WARNING: PIN NOT CONFIRMED ({outcome.value}) - check it: ./thermo pin --shared")
    return outcome


async def provision_new_thermometers(request: ProvisioningRequest) -> list[ProvisioningResult]:
    pin = pin_for_new_thermometers(leave_unprotected=request.leave_unprotected)
    cloud_devices = load_cloud_devices()
    log(f"scanning {request.scan_seconds:.0f}s...")
    found = await scan_for_thermometers(request.scan_seconds)
    stock = {address: result for address, result in found.items() if result.is_stock_xiaomi}
    log(f"stock thermometers nearby: {len(stock)}")
    results: list[ProvisioningResult] = []
    for address, scan in sorted(stock.items(), key=lambda item: -item[1].rssi):
        mac = scan.mac or (address.upper() if looks_like_mac(address) else None)
        cloud_device = cloud_devices.get(normalize_mac(mac))
        if cloud_device is None:
            log(f"=== {address} mac={mac or '?'} - not in your Mi Home account, not touching it")
            continue
        log(f"=== {address} mac={mac} rssi={scan.rssi} cloud: {quoted(cloud_device.name)}")
        normalized = normalize_mac(mac)
        try:
            outcome = await flash_thermometer(
                address,
                request.firmware,
                cloud_device.token,
                normalized or None,
                FlashSafety(request.allow_unknown_hardware, request.allow_unverified_firmware),
            )
            results.append(ProvisioningResult(address, normalized, outcome.value, None, cloud_device.name))
            update_owned_device(address, mac=normalized, name=placeholder_name(normalized))
        except Exception as error:
            log(f"  FAILED: {error_text(error)}")
            results.append(ProvisioningResult(address, normalized, FAILED, error_text(error), cloud_device.name))
    if any(result.outcome == FlashOutcome.FLASHED.value for result in results):
        log(f"waiting {REBOOT_INTO_PVVX_SECONDS:.0f}s for devices to reboot into pvvx...")
        await asyncio.sleep(REBOOT_INTO_PVVX_SECONDS)
    for result in results:
        if result.outcome != FAILED:
            new_name = None if request.keep_name else ble_name_from_cloud(result.cloud_name, request.name_prefix)
            await configure_new_thermometer(result, new_name, pin)
    log("=== summary")
    for result in results:
        suffix = f" - {result.error}" if result.error else ""
        log(f"  {result.mac or result.address} ({quoted(result.cloud_name)}): {result.outcome}{suffix}")
    if not results:
        log("  nothing to do")
    return results


async def configure_new_thermometer(result: ProvisioningResult, new_name: str | None, pin: int | None) -> None:
    for attempt in range(CONFIGURE_ATTEMPTS):
        try:
            client = await connect(result.address)
            try:
                if not has_service(client, PVVX_SERVICE):
                    raise RuntimeError("pvvx service not visible yet")
                config = await apply_settings(client, desired_settings_for(new_name or ""))
                record_event(EVENT_CONFIG, address=result.address, mac=result.mac, cfg=config.summary())
                if new_name:
                    reported = await set_name(client, new_name)
                    log(f"  name: {quoted(reported or '?')}")
                    if reported == new_name:
                        remember_name(result.address, new_name)
                        record_event(EVENT_NAME, address=result.address, mac=result.mac, name=new_name)
                if pin is not None:
                    await lock_with_pin(client, result.address, result.mac or None, pin)
            finally:
                await disconnect_quietly(client)
            return
        except Exception as error:
            log(f"  config {result.address} attempt {attempt + 1} failed: {error_text(error)}")
            await asyncio.sleep(PAUSE_BETWEEN_CONFIGURE_ATTEMPTS_SECONDS)
    if pin is not None:
        log(f"  WARNING: {result.address} could not be configured - it has NO PIN yet (run ./thermo pin --shared)")
