"""Only the pinned pvvx release is flashed; download.sh and the app agree on what that release is."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from xiaomi_thermo_manager.firmware.integrity import (
    PINNED_SHA256,
    PVVX_COMMIT,
    UnverifiedFirmwareError,
    read_verified_firmware,
    sha256_hex,
)
from xiaomi_thermo_manager.paths import FIRMWARE_DOWNLOAD_SCRIPT

FETCH_LINE = re.compile(r"^fetch \S+ (\S+) \\\n\s+([0-9a-f]{64})$", re.MULTILINE)


def test_download_script_pins_the_same_commit_and_hashes() -> None:
    script = FIRMWARE_DOWNLOAD_SCRIPT.read_text()
    assert f"COMMIT={PVVX_COMMIT}" in script
    assert "/master" not in script
    assert dict(FETCH_LINE.findall(script)) == PINNED_SHA256


def test_download_script_is_valid_posix_shell() -> None:
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("no sh")
    subprocess.run([shell, "-n", str(FIRMWARE_DOWNLOAD_SCRIPT)], check=True)


def test_tampered_pinned_file_is_refused(tmp_path: Path) -> None:
    fake = tmp_path / "ATC_v59.bin"
    fake.write_bytes(b"not the pvvx image")
    with pytest.raises(UnverifiedFirmwareError, match="differs from the pinned file"):
        read_verified_firmware(fake)


def test_unknown_file_needs_explicit_override(tmp_path: Path) -> None:
    own_build = tmp_path / "ATC_custom.bin"
    own_build.write_bytes(b"self-built")
    with pytest.raises(UnverifiedFirmwareError, match="not one of the pinned"):
        read_verified_firmware(own_build)
    assert read_verified_firmware(own_build, allow_unverified=True) == b"self-built"


def test_matching_file_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = b"pretend firmware"
    monkeypatch.setitem(PINNED_SHA256, "ATC_test.bin", sha256_hex(content))
    image = tmp_path / "ATC_test.bin"
    image.write_bytes(content)
    assert read_verified_firmware(image) == content
