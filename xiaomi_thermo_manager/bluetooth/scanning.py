from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from enum import Enum

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from xiaomi_thermo_manager.bluetooth.uuids import (
    BTHOME_ADVERT_SERVICE,
    ENVIRONMENTAL_SENSING_ADVERT_SERVICE,
    XIAOMI_ADVERT_SERVICE,
)

THERMOMETER_NAME_PREFIXES = ("LYWSD03MMC", "ATC_", "MHO-C401", "MJWSD", "LYWSD02")
STOCK_THERMOMETER_NAME_PREFIX = "LYWSD03MMC"

XIAOMI_FRAME_CONTROL_HAS_MAC = 0x10
XIAOMI_MAC_OFFSET = 5
XIAOMI_MAC_LENGTH = 6
MAC_SEPARATOR = ":"
MAC_TEXT_LENGTH = 17
# Phones and laptops nearby rotate random addresses all the time; remember only the most recent ones.
DEVICE_CACHE_LIMIT = 256


class AdvertKind(Enum):
    MI = "mi"
    BTHOME = "bthome"
    PVVX = "pvvx"


ADVERT_KIND_SERVICES = (
    (AdvertKind.MI, XIAOMI_ADVERT_SERVICE),
    (AdvertKind.BTHOME, BTHOME_ADVERT_SERVICE),
    (AdvertKind.PVVX, ENVIRONMENTAL_SENSING_ADVERT_SERVICE),
)


@dataclass(frozen=True)
class ScanResult:
    address: str
    name: str
    rssi: int
    mac: str | None
    kinds: frozenset[AdvertKind] = field(default_factory=frozenset)

    @property
    def is_stock_xiaomi(self) -> bool:
        return AdvertKind.MI in self.kinds and self.name.startswith(STOCK_THERMOMETER_NAME_PREFIX)

    @property
    def advertises_mi(self) -> bool:
        return AdvertKind.MI in self.kinds


def format_mac(little_endian: bytes) -> str:
    return MAC_SEPARATOR.join(f"{byte:02X}" for byte in reversed(little_endian))


def normalize_mac(mac: str | None) -> str:
    return (mac or "").upper().replace("-", MAC_SEPARATOR)


def looks_like_mac(address: str) -> bool:
    """Linux and Windows report the MAC as the address; macOS reports a per-host UUID."""
    return len(address) == MAC_TEXT_LENGTH and address.count(MAC_SEPARATOR) == XIAOMI_MAC_LENGTH - 1


def mac_from_xiaomi_advert(service_data: bytes) -> str | None:
    """The FE95 frame carries the MAC when frame-control bit 0x10 is set (bytes 5..10, little endian)."""
    mac_end = XIAOMI_MAC_OFFSET + XIAOMI_MAC_LENGTH
    if len(service_data) >= mac_end and service_data[0] & XIAOMI_FRAME_CONTROL_HAS_MAC:
        return format_mac(service_data[XIAOMI_MAC_OFFSET:mac_end])
    return None


def advert_kinds(advertisement: AdvertisementData) -> frozenset[AdvertKind]:
    service_data = advertisement.service_data or {}
    service_uuids = advertisement.service_uuids or []
    return frozenset(kind for kind, uuid in ADVERT_KIND_SERVICES if uuid in service_data or uuid in service_uuids)


class DeviceCache:
    """Devices seen in the latest scans; connecting to a cached device skips a fresh discovery."""

    def __init__(self, limit: int = DEVICE_CACHE_LIMIT) -> None:
        self.devices: OrderedDict[str, BLEDevice] = OrderedDict()
        self.limit = limit

    def remember(self, device: BLEDevice) -> None:
        self.devices[device.address] = device
        self.devices.move_to_end(device.address)
        while len(self.devices) > self.limit:
            self.devices.popitem(last=False)

    def get(self, address: str) -> BLEDevice | None:
        return self.devices.get(address)


seen_devices = DeviceCache()


def scan_result_from(
    device: BLEDevice, advertisement: AdvertisementData, previous: ScanResult | None
) -> ScanResult | None:
    name = advertisement.local_name or device.name or ""
    kinds = advert_kinds(advertisement)
    if not (name.startswith(THERMOMETER_NAME_PREFIXES) or kinds):
        return None
    service_data = advertisement.service_data or {}
    mi_frame = service_data.get(XIAOMI_ADVERT_SERVICE)
    mac = mac_from_xiaomi_advert(mi_frame) if mi_frame is not None else None
    result = ScanResult(address=device.address, name=name, rssi=advertisement.rssi, mac=mac, kinds=kinds)
    if previous is not None and mac is None:
        result = replace(result, mac=previous.mac)
    return result


async def scan_for_thermometers(duration_seconds: float) -> dict[str, ScanResult]:
    found: dict[str, ScanResult] = {}

    def on_advertisement(device: BLEDevice, advertisement: AdvertisementData) -> None:
        seen_devices.remember(device)
        result = scan_result_from(device, advertisement, found.get(device.address))
        if result is not None:
            found[device.address] = result

    async with BleakScanner(on_advertisement):
        await asyncio.sleep(duration_seconds)
    return found
