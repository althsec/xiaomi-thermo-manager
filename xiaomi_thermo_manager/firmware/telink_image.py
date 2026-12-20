"""Telink firmware images (.bin) as accepted by the over-the-air updater."""

from __future__ import annotations

import struct
import zlib

MINIMUM_IMAGE_BYTES = 1024
MAXIMUM_IMAGE_BYTES = 0x20000
TELINK_MAGIC_OFFSET = 8
TELINK_MAGIC = 0x544C4E4B  # "KNLT"
IMAGE_SIZE_OFFSET = 0x18
IMAGE_SIZE_ALIGNMENT_MASK = 0x0F
IMAGE_SIZE_ALIGNMENT_REMAINDER = 4
CRC_FIELD_BYTES = 4
CRC32_FINAL_XOR = 0xFFFFFFFF
UINT32_LE = "<I"

MODBUS_CRC_INITIAL = 0xFFFF
MODBUS_CRC_POLYNOMIAL = 0xA001
BITS_PER_BYTE = 8


class InvalidFirmwareError(ValueError):
    pass


def telink_crc32(data: bytes) -> int:
    """Telink (and TelinkMiFlasher's JS) store CRC-32 without the final XOR."""
    return zlib.crc32(data) ^ CRC32_FINAL_XOR


def crc16_modbus(data: bytes) -> int:
    crc = MODBUS_CRC_INITIAL
    for byte in data:
        crc ^= byte
        for _ in range(BITS_PER_BYTE):
            crc = (crc >> 1) ^ MODBUS_CRC_POLYNOMIAL if crc & 1 else crc >> 1
    return crc


def validate_telink_image(image: bytes) -> None:
    if len(image) < MINIMUM_IMAGE_BYTES:
        raise InvalidFirmwareError("firmware too small")
    if struct.unpack_from(UINT32_LE, image, TELINK_MAGIC_OFFSET)[0] != TELINK_MAGIC:
        raise InvalidFirmwareError("bad Telink header (no 'KNLT')")
    declared_size = struct.unpack_from(UINT32_LE, image, IMAGE_SIZE_OFFSET)[0]
    if declared_size > len(image) or (declared_size & IMAGE_SIZE_ALIGNMENT_MASK) != IMAGE_SIZE_ALIGNMENT_REMAINDER:
        raise InvalidFirmwareError("bad size in header")
    calculated = telink_crc32(image[: declared_size - CRC_FIELD_BYTES])
    stored = struct.unpack_from(UINT32_LE, image, declared_size - CRC_FIELD_BYTES)[0]
    if calculated != stored:
        raise InvalidFirmwareError(f"firmware CRC mismatch {calculated:08x} != {stored:08x}")
    if len(image) > MAXIMUM_IMAGE_BYTES:
        raise InvalidFirmwareError("firmware > 128KB, not supported by stock OTA")
