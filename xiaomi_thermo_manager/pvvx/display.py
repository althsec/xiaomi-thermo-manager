"""Showing our own number on the LCD (command 0x22, "external data")."""

from __future__ import annotations

import asyncio
import struct

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.gatt import GattClient
from xiaomi_thermo_manager.pvvx.commands import Command, command_only, send_command

SHOW_UNTIL_CLEARED = 0xFFFF
CLEAR_DISPLAY_NUMBER = 0
CLEAR_DURATION = 0
HARDWARE_IDS_WITH_SINGLE_NUMBER_FIELD = frozenset({9, 12, 49, 62})
SINGLE_FIELD_FORMAT = "<iHB"
SINGLE_FIELD_SCALE = 100
TWO_FIELD_FORMAT = "<hhHB"
BIG_NUMBER_SCALE = 10
SMALL_NUMBER = 0
NO_DISPLAY_FLAGS = 0
CONFIRM_ATTEMPTS = 3
PAUSE_BEFORE_READ_BACK_SECONDS = 1.0


def build_show_number_command(number: int, duration_seconds: int, hardware_id: int) -> bytes:
    """A finite duration only alternates with the normal reading; SHOW_UNTIL_CLEARED keeps it."""
    if hardware_id in HARDWARE_IDS_WITH_SINGLE_NUMBER_FIELD:
        body = struct.pack(SINGLE_FIELD_FORMAT, number * SINGLE_FIELD_SCALE, duration_seconds, NO_DISPLAY_FLAGS)
    else:
        body = struct.pack(
            TWO_FIELD_FORMAT, number * BIG_NUMBER_SCALE, SMALL_NUMBER, duration_seconds, NO_DISPLAY_FLAGS
        )
    return command_only(Command.DISPLAY_EXTERNAL_DATA) + body


async def show_number(client: GattClient, number: int, duration_seconds: int, hardware_id: int) -> None:
    """Send and read back: a disconnect right after the write can silently drop it."""
    command = build_show_number_command(number, duration_seconds, hardware_id)
    for attempt in range(CONFIRM_ATTEMPTS):
        await send_command(client, command, reply_to=Command.DISPLAY_EXTERNAL_DATA)
        await asyncio.sleep(PAUSE_BEFORE_READ_BACK_SECONDS)
        stored = await send_command(
            client, command_only(Command.DISPLAY_EXTERNAL_DATA), reply_to=Command.DISPLAY_EXTERNAL_DATA
        )
        if stored and stored[1 : len(command)] == command[1:]:
            return
        log(f"  display data not confirmed (attempt {attempt + 1}): sent {command.hex()} got {(stored or b'').hex()}")
    raise RuntimeError("device did not keep the display data")


async def clear_number(client: GattClient, hardware_id: int) -> None:
    await show_number(client, CLEAR_DISPLAY_NUMBER, CLEAR_DURATION, hardware_id)
