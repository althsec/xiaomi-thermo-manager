"""Bluetooth name (command 0x01) and MAC address (command 0x10) of a pvvx thermometer."""

from __future__ import annotations

from xiaomi_thermo_manager.bluetooth.gatt import GattClient
from xiaomi_thermo_manager.bluetooth.scanning import format_mac
from xiaomi_thermo_manager.pvvx.commands import Command, command_only, send_command

MAX_NAME_BYTES = 18
NAME_ENCODING = "utf-8"
MAC_BYTES = 6
MINIMUM_MAC_REPLY_BYTES = 8
MAC_REPLY_LENGTH_MARKERS = (6, 8)


def ble_name_from_cloud(cloud_name: str | None, prefix: str) -> str | None:
    """Mi Home name 'łazienka' -> 'Temp Łazienka', cut to what fits into 18 UTF-8 bytes."""
    if not cloud_name:
        return None
    name = cloud_name.strip()
    name = name[:1].upper() + name[1:]
    if prefix and not name.lower().startswith(prefix.strip().lower()):
        name = prefix + name
    while len(name.encode(NAME_ENCODING)) > MAX_NAME_BYTES:
        name = name[:-1]
    return name


def is_valid_name(name: str) -> bool:
    return 0 < len(name.encode(NAME_ENCODING)) <= MAX_NAME_BYTES


async def read_name(client: GattClient) -> str | None:
    reply = await send_command(client, command_only(Command.DEVICE_NAME), reply_to=Command.DEVICE_NAME)
    return reply[1:].decode(NAME_ENCODING, errors="replace") if reply else None


async def set_name(client: GattClient, name: str) -> str | None:
    """Returns the name the thermometer reports afterwards."""
    await send_command(client, command_only(Command.DEVICE_NAME) + name.encode(NAME_ENCODING))
    return await read_name(client)


def mac_from_reply(reply: bytes) -> str | None:
    """Reply: 10 <length 6|8> <MAC little endian> [2 random bytes]; older builds omit the length byte."""
    if len(reply) < MINIMUM_MAC_REPLY_BYTES:
        return None
    raw = reply[2 : 2 + MAC_BYTES] if reply[1] in MAC_REPLY_LENGTH_MARKERS else reply[1 : 1 + MAC_BYTES]
    return format_mac(raw)


async def read_mac(client: GattClient) -> str | None:
    # The bare command only reads; command 0x10 with data would CHANGE the MAC.
    reply = await send_command(client, command_only(Command.MAC_ADDRESS), reply_to=Command.MAC_ADDRESS)
    return mac_from_reply(reply) if reply else None
