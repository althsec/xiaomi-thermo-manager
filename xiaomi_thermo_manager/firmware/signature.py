"""Xiaomi signature block that stock firmware 2.1.1_0159 demands at the end of every OTA image.

Port of getSignFile() from TelinkMiFlasher. The signature file starts with its own length; an
optional tail lists 16-bit offsets and 32-bit words that patch a padding area so the image's
running CRC lands on the values Xiaomi signed.
"""

from __future__ import annotations

import struct

from xiaomi_thermo_manager.firmware.telink_image import MAXIMUM_IMAGE_BYTES, InvalidFirmwareError, telink_crc32

MINIMUM_SIGNATURE_BYTES = 64
SIGNED_SIZE_FIELD = slice(0x14, 0x18)
SIGNATURE_BODY_START = 4
IMAGE_SEPARATOR = bytes(4)
PADDING_BYTE = 0xFF
UINT16_BYTES = 2
UINT32_BYTES = 4
UINT16_MASK = 0xFFFF
UPPER_HALF_MASK = 0xFFFF0000
UINT32_MASK = 0xFFFFFFFF
UINT32_LE = "<I"


def read_uint16_le(data: bytes | bytearray, offset: int) -> int:
    return data[offset] | (data[offset + 1] << 8)


def append_xiaomi_signature(firmware: bytes, signature_file: bytes) -> bytes:
    signature = bytearray(signature_file)
    position = read_uint16_le(signature, 0)
    if position < MINIMUM_SIGNATURE_BYTES or position > len(signature):
        raise InvalidFirmwareError("invalid signature file")
    crc = telink_crc32(bytes(signature[:position]))
    signature[SIGNED_SIZE_FIELD] = struct.pack(UINT32_LE, len(firmware))
    signed = bytearray(firmware) + IMAGE_SEPARATOR + signature[SIGNATURE_BODY_START:position]
    if position < len(signature):
        signed += build_crc_patch_area(signature, position, crc)
    if len(signed) > MAXIMUM_IMAGE_BYTES:
        raise InvalidFirmwareError("signed image > 128KB")
    return bytes(signed)


def build_crc_patch_area(signature: bytearray, position: int, crc: int) -> bytearray:
    marker = read_uint16_le(signature, position)
    position += UINT16_BYTES
    patch_area = bytearray([PADDING_BYTE] * ((crc ^ marker) & UINT16_MASK))
    crc = (crc & UPPER_HALF_MASK) | marker
    while position < len(signature):
        marker = read_uint16_le(signature, position)
        position += UINT16_BYTES
        patch_offset = (crc ^ marker) & UINT16_MASK
        crc = (crc & UPPER_HALF_MASK) | marker
        word = struct.unpack_from(UINT32_LE, signature, position)[0]
        position += UINT32_BYTES
        crc = (crc ^ word) & UINT32_MASK
        patch_area[patch_offset : patch_offset + UINT32_BYTES] = struct.pack(UINT32_LE, crc)
        crc = word
    return patch_area
