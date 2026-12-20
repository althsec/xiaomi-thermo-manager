"""pvvx commands: one byte id + payload written to characteristic 0x1F1F; replies arrive as notifications
starting with the same id. Ids from pvvx/ATC_MiThermometer src/inc/cmd_parser.h."""

from __future__ import annotations

import asyncio
from enum import IntEnum

from xiaomi_thermo_manager.bluetooth.gatt import GattClient, stop_notifications_quietly, write_characteristic
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_COMMAND_CHARACTERISTIC

DEFAULT_REPLY_TIMEOUT_SECONDS = 5.0


class Command(IntEnum):
    DEVICE_NAME = 0x01
    MAC_ADDRESS = 0x10
    DISPLAY_EXTERNAL_DATA = 0x22
    CONFIG = 0x55
    SET_PIN = 0x70


async def send_command(
    client: GattClient,
    payload: bytes,
    reply_to: Command | None = None,
    timeout_seconds: float = DEFAULT_REPLY_TIMEOUT_SECONDS,
) -> bytes | None:
    """Write a command; with reply_to, wait for the notification whose first byte is that command id."""
    reply: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    def on_notification(_: object, data: bytearray) -> None:
        received = bytes(data)
        if reply_to is not None and received and received[0] == reply_to and not reply.done():
            reply.set_result(received)

    if reply_to is not None:
        await client.start_notify(PVVX_COMMAND_CHARACTERISTIC, on_notification)
    try:
        await write_characteristic(client, PVVX_COMMAND_CHARACTERISTIC, payload)
        if reply_to is None:
            return None
        return await asyncio.wait_for(reply, timeout_seconds)
    finally:
        if reply_to is not None:
            await stop_notifications_quietly(client, PVVX_COMMAND_CHARACTERISTIC)


def command_only(command: Command) -> bytes:
    return bytes([command])
