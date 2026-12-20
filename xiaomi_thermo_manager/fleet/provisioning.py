"""New thermometers: find stock ones that are in the user's Mi Home, flash, configure and name them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.gatt import has_service
from xiaomi_thermo_manager.bluetooth.scanning import looks_like_mac, normalize_mac, scan_for_thermometers
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_SERVICE
from xiaomi_thermo_manager.firmware.flashing import FlashOutcome, flash_thermometer
from xiaomi_thermo_manager.fleet.history import EVENT_CONFIG, EVENT_NAME, record_event
from xiaomi_thermo_manager.fleet.registry import remember_name, update_owned_device
from xiaomi_thermo_manager.fleet.settings_file import desired_settings_for
from xiaomi_thermo_manager.pvvx.config import apply_settings
from xiaomi_thermo_manager.pvvx.identity import ble_name_from_cloud, set_name
from xiaomi_thermo_manager.xiaomi.cloud import CloudDevice, XiaomiCloud

FLASHED_NAME_PREFIX = "ATC_"
MAC_SUFFIX_LENGTH = 6
REBOOT_INTO_PVVX_SECONDS = 20.0
CONFIGURE_ATTEMPTS = 4
PAUSE_BETWEEN_CONFIGURE_ATTEMPTS_SECONDS = 15.0
FAILED = "failed"


@dataclass(frozen=True)
class ProvisioningRequest:
    scan_seconds: float
    firmware: Path
    name_prefix: str
    keep_name: bool
    allow_unknown_hardware: bool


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
        log(f"cloud unavailable ({error}) - only devices with older stock fw can be flashed")
        devices = []
    return {normalize_mac(device.mac): device for device in devices if device.mac}


def placeholder_name(mac: str) -> str:
    return FLASHED_NAME_PREFIX + mac.replace(":", "")[-MAC_SUFFIX_LENGTH:]


async def provision_new_thermometers(request: ProvisioningRequest) -> list[ProvisioningResult]:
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
        log(f"=== {address} mac={mac} rssi={scan.rssi} cloud: {cloud_device.name}")
        normalized = normalize_mac(mac)
        try:
            outcome = await flash_thermometer(
                address,
                request.firmware,
                cloud_device.token,
                normalized or None,
                allow_unknown_hardware=request.allow_unknown_hardware,
            )
            results.append(ProvisioningResult(address, normalized, outcome.value, None, cloud_device.name))
            update_owned_device(address, mac=normalized, name=placeholder_name(normalized))
        except Exception as error:
            log(f"  FAILED: {error}")
            results.append(ProvisioningResult(address, normalized, FAILED, str(error), cloud_device.name))
    if any(result.outcome == FlashOutcome.FLASHED.value for result in results):
        log(f"waiting {REBOOT_INTO_PVVX_SECONDS:.0f}s for devices to reboot into pvvx...")
        await asyncio.sleep(REBOOT_INTO_PVVX_SECONDS)
    for result in results:
        if result.outcome != FAILED:
            new_name = None if request.keep_name else ble_name_from_cloud(result.cloud_name, request.name_prefix)
            await configure_new_thermometer(result, new_name)
    log("=== summary")
    for result in results:
        suffix = f" - {result.error}" if result.error else ""
        log(f"  {result.mac or result.address} ({result.cloud_name}): {result.outcome}{suffix}")
    if not results:
        log("  nothing to do")
    return results


async def configure_new_thermometer(result: ProvisioningResult, new_name: str | None) -> None:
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
                    log(f"  name: {reported or '?'}")
                    if reported == new_name:
                        remember_name(result.address, new_name)
                        record_event(EVENT_NAME, address=result.address, mac=result.mac, name=new_name)
            finally:
                await disconnect_quietly(client)
            return
        except Exception as error:
            log(f"  config {result.address} attempt {attempt + 1} failed: {type(error).__name__} {error}")
            await asyncio.sleep(PAUSE_BETWEEN_CONFIGURE_ATTEMPTS_SECONDS)
