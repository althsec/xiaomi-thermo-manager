"""In-memory stand-in for a connected bleak client, recording every write."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

NotificationHandler = Callable[[object, bytearray], None]
Notification = tuple[str, bytes]
Responder = Callable[[str, bytes], list[Notification]]
ReadResponder = Callable[[str], bytes]

WRITE_WITH_RESPONSE = "write"
WRITE_WITHOUT_RESPONSE = "write-without-response"


@dataclass
class FakeCharacteristic:
    uuid: str
    properties: list[str]


@dataclass
class FakeServices:
    characteristics: dict[str, FakeCharacteristic]
    service_uuids: set[str]

    def get_characteristic(self, uuid: str) -> FakeCharacteristic | None:
        return self.characteristics.get(uuid)

    def get_service(self, uuid: str) -> object | None:
        return uuid if uuid in self.service_uuids else None


def no_notifications(uuid: str, data: bytes) -> list[Notification]:
    return []


def zero_status(uuid: str) -> bytes:
    return b"\x00"


@dataclass
class FakeGattClient:
    services: FakeServices
    responder: Responder = no_notifications
    read_responder: ReadResponder = zero_status
    name: str = "fake"
    is_connected: bool = True
    writes: list[tuple[str, str, bool]] = field(default_factory=list)
    handlers: dict[str, NotificationHandler] = field(default_factory=dict)

    async def write_gatt_char(self, uuid: str, data: bytes | bytearray, *, response: bool = False) -> None:
        payload = bytes(data)
        self.writes.append((uuid, payload.hex(), response))
        loop = asyncio.get_running_loop()
        for target_uuid, notification in self.responder(uuid, payload):
            handler = self.handlers.get(target_uuid)
            if handler is not None:
                loop.call_soon(handler, None, bytearray(notification))

    async def start_notify(self, uuid: str, callback: NotificationHandler) -> None:
        self.handlers[uuid] = callback

    async def stop_notify(self, uuid: str) -> None:
        self.handlers.pop(uuid, None)

    async def read_gatt_char(self, uuid: str) -> bytearray:
        return bytearray(self.read_responder(uuid))

    async def disconnect(self) -> bool:
        self.is_connected = False
        return True


def make_services(write_properties: dict[str, list[str]], service_uuids: set[str]) -> FakeServices:
    return FakeServices(
        characteristics={uuid: FakeCharacteristic(uuid, properties) for uuid, properties in write_properties.items()},
        service_uuids=service_uuids,
    )
