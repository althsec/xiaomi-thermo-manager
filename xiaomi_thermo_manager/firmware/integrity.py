"""Only firmware that is byte for byte the pinned pvvx release is flashed.

firmware/download.sh fetches these files from one fixed commit of pvvx/ATC_MiThermometer (not from a moving
branch) and checks the same SHA-256 values; a test keeps the two lists identical. Telink's header CRC only
catches a damaged file - anyone who replaces the file can recompute it - so the hash is what makes a swapped
image fail. Flashing anything else needs an explicit `--allow-unverified-firmware`.

Moving to a newer pvvx release: change PVVX_COMMIT and the hashes here and in download.sh together.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from xiaomi_thermo_manager.activity_log import log

PVVX_COMMIT = "7d8f924f65cb2e22a64743402cb469e9975fec30"
PINNED_SHA256 = {
    "ATC_v59.bin": "f8cc1a68fe71da55cbde2b8ffccad3c3e9be8848b95cf05566b75c6d9fe9b5ba",
    "Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin": (
        "dae96dacf0ddeb29a02a7ef5ede7ce7b7c76e84eeb89fe53b4603515fbd4381b"
    ),
    "sign_2.1.1_0159c.bin": "e6e9f1fb5082373e4700bf511762a4ce25c8d6d33b0f26c2dfc13c7a4b301f77",
}


class UnverifiedFirmwareError(RuntimeError):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_verified_firmware(path: Path, *, allow_unverified: bool = False) -> bytes:
    data = path.read_bytes()
    expected = PINNED_SHA256.get(path.name)
    actual = sha256_hex(data)
    if expected is not None and actual == expected:
        return data
    problem = (
        f"{path.name} is not one of the pinned firmware files"
        if expected is None
        else f"{path.name} differs from the pinned file (SHA-256 {actual[:16]}…, expected {expected[:16]}…)"
    )
    if not allow_unverified:
        raise UnverifiedFirmwareError(
            problem + " - run firmware/download.sh again, or pass --allow-unverified-firmware if you built it yourself"
        )
    log(f"  WARNING: {problem} - flashing anyway (--allow-unverified-firmware)")
    return data
