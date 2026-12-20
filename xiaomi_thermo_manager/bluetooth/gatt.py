"""The slice of a connected BLE client this project uses, so real and fake clients are interchangeable."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from typing import Protocol

NotificationCallback = Callable[[object, bytearray], None]

PROPERTY_WRITE_WITH_RESPONSE = "write"
TEXT_ENCODING = "utf-8"
TEXT_PADDING = "\x00"


class GattCharacteristic(Protocol):
    @property
    def properties(self) -> Sequence[str]: ...


class GattServices(Protocol):
    def get_characteristic(self, uuid: str, /) -> GattCharacteristic | None: ...

    def get_service(self, uuid: str, /) -> object | None: ...


class GattClient(Protocol):
    @property
    def services(self) -> GattServices: ...

    @property
    def is_connected(self) -> bool: ...

    async def write_gatt_char(self, uuid: str, data: bytes, /, *, response: bool) -> None: ...

    async def read_gatt_char(self, uuid: str, /) -> bytearray: ...

    async def start_notify(self, uuid: str, callback: NotificationCallback, /) -> None: ...

    async def stop_notify(self, uuid: str, /) -> None: ...


async def write_characteristic(client: GattClient, uuid: str, data: bytes) -> None:
    """Write the way Web Bluetooth's writeValue() does: with response whenever the characteristic allows it."""
    characteristic = client.services.get_characteristic(uuid)
    properties = characteristic.properties if characteristic else []
    await client.write_gatt_char(uuid, data, response=PROPERTY_WRITE_WITH_RESPONSE in properties)


async def read_text(client: GattClient, uuid: str) -> str | None:
    try:
        raw = bytes(await client.read_gatt_char(uuid))
    except Exception:
        return None
    return raw.decode(TEXT_ENCODING, errors="replace").strip(TEXT_PADDING)


def has_service(client: GattClient, uuid: str) -> bool:
    return client.services.get_service(uuid) is not None


async def stop_notifications_quietly(client: GattClient, uuid: str) -> None:
    with contextlib.suppress(Exception):
        await client.stop_notify(uuid)
