from __future__ import annotations

from dataclasses import dataclass

from xiaomi_thermo_manager.bluetooth.gatt import GattClient, has_service, read_text
from xiaomi_thermo_manager.bluetooth.uuids import (
    DEVICE_INFORMATION_SERVICE,
    FIRMWARE_REVISION_CHARACTERISTIC,
    HARDWARE_REVISION_CHARACTERISTIC,
    MI_SERVICE,
    PVVX_SERVICE,
    SOFTWARE_REVISION_CHARACTERISTIC,
    TELINK_OTA_SERVICE,
)


@dataclass(frozen=True)
class DeviceInformation:
    name: str | None
    firmware_revision: str | None
    hardware_revision: str | None
    software_revision: str | None
    has_ota_service: bool
    has_mi_service: bool
    runs_pvvx: bool

    @property
    def hardware_family(self) -> str:
        """'B1.4' out of 'B1.4' or 'B1.4 something'."""
        return (self.hardware_revision or "")[:4]


async def read_device_information(client: GattClient, name: str | None) -> DeviceInformation:
    has_revisions = has_service(client, DEVICE_INFORMATION_SERVICE)

    async def revision(uuid: str) -> str | None:
        return await read_text(client, uuid) if has_revisions else None

    return DeviceInformation(
        name=name,
        firmware_revision=await revision(FIRMWARE_REVISION_CHARACTERISTIC),
        hardware_revision=await revision(HARDWARE_REVISION_CHARACTERISTIC),
        software_revision=await revision(SOFTWARE_REVISION_CHARACTERISTIC),
        has_ota_service=has_service(client, TELINK_OTA_SERVICE),
        has_mi_service=has_service(client, MI_SERVICE),
        runs_pvvx=has_service(client, PVVX_SERVICE),
    )
