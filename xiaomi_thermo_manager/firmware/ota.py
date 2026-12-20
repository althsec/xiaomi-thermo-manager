"""Telink over-the-air update: 16-byte blocks, each framed as <index LE16> <data> <CRC-16/MODBUS LE16>."""

from __future__ import annotations

import asyncio
import struct
import time

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.gatt import GattClient, has_service, write_characteristic
from xiaomi_thermo_manager.bluetooth.uuids import (
    MI_CONNECTION_SPEED_CHARACTERISTIC,
    MI_SERVICE,
    TELINK_OTA_CHARACTERISTIC,
)
from xiaomi_thermo_manager.firmware.telink_image import crc16_modbus

BLOCK_BYTES = 16
PADDING_BYTE = 0xFF
UINT16_LE = "<H"
UINT16_MASK = 0xFFFF
FAST_CONNECTION_REQUEST = bytes.fromhex("1e0000")
OTA_PREPARE = bytes.fromhex("00ff")
OTA_START = bytes.fromhex("01ff")
OTA_END_PREFIX = bytes.fromhex("02ff")
STATUS_CHECK_EVERY_BLOCKS = 8
PROGRESS_LOG_EVERY_BLOCKS = 256
STATUS_OK = 0
PAUSE_BEFORE_START_SECONDS = 0.5
PAUSE_AFTER_START_SECONDS = 0.3
REBOOT_POLL_INTERVAL_SECONDS = 0.5
REBOOT_POLL_ATTEMPTS = 60
PERCENT = 100


class OtaError(RuntimeError):
    pass


def pad_to_blocks(image: bytes) -> bytes:
    remainder = len(image) % BLOCK_BYTES
    return image + bytes([PADDING_BYTE]) * (BLOCK_BYTES - remainder) if remainder else image


def build_block(index: int, image: bytes) -> bytes:
    framed = struct.pack(UINT16_LE, index) + image[index * BLOCK_BYTES : (index + 1) * BLOCK_BYTES]
    return framed + struct.pack(UINT16_LE, crc16_modbus(framed))


def build_end_command(last_block_index: int) -> bytes:
    return OTA_END_PREFIX + struct.pack("<HH", last_block_index, (~last_block_index) & UINT16_MASK)


async def raise_on_bad_status(client: GattClient, context: str) -> None:
    status = bytes(await client.read_gatt_char(TELINK_OTA_CHARACTERISTIC))
    if status and status[0] != STATUS_OK:
        raise OtaError(f"OTA {context} status error {status[0]}")


async def run_ota(client: GattClient, image: bytes) -> None:
    image = pad_to_blocks(image)
    block_count = len(image) // BLOCK_BYTES
    if has_service(client, MI_SERVICE):
        try:
            await write_characteristic(client, MI_CONNECTION_SPEED_CHARACTERISTIC, FAST_CONNECTION_REQUEST)
        except Exception as error:
            log(f"  speed char write failed (ignored): {error}")
    await asyncio.sleep(PAUSE_BEFORE_START_SECONDS)
    await write_characteristic(client, TELINK_OTA_CHARACTERISTIC, OTA_PREPARE)
    await write_characteristic(client, TELINK_OTA_CHARACTERISTIC, OTA_START)
    await asyncio.sleep(PAUSE_AFTER_START_SECONDS)
    started_at = time.time()
    for index in range(block_count):
        await write_characteristic(client, TELINK_OTA_CHARACTERISTIC, build_block(index, image))
        if (index + 1) % STATUS_CHECK_EVERY_BLOCKS == 0:
            await raise_on_bad_status(client, f"after block {index}")
        if index % PROGRESS_LOG_EVERY_BLOCKS == 0 or index == block_count - 1:
            done = index + 1
            log(f"  OTA {done}/{block_count} ({PERCENT * done // block_count}%) {time.time() - started_at:.0f}s")
    await write_characteristic(client, TELINK_OTA_CHARACTERISTIC, build_end_command(block_count - 1))
    log(
        f"  OTA sent {block_count} blocks in {time.time() - started_at:.0f}s, "
        "waiting for device to verify and reboot itself..."
    )
    await wait_for_self_reboot(client)


async def wait_for_self_reboot(client: GattClient) -> None:
    # Never disconnect here: Telink treats a host disconnect before it has verified the image as a failed update.
    for _ in range(REBOOT_POLL_ATTEMPTS):
        if not client.is_connected:
            log("  device disconnected by itself (rebooting)")
            return
        try:
            await raise_on_bad_status(client, "final")
        except OtaError:
            raise
        except Exception:
            pass  # reads fail while the device reboots
        await asyncio.sleep(REBOOT_POLL_INTERVAL_SECONDS)
    log("  device still connected after 30s - OTA probably not committed")
