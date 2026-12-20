"""The rewrite must talk to thermometers byte for byte like the pre-refactor code did.

tests/fixtures/legacy_outputs.json was produced by running the old pvvx_tool.py / xiaomi_cloud.py / tui.py
against the same fakes and the same fixed randomness.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import random
from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from tests.support.fake_gatt import FakeGattClient, Notification, make_services
from tests.support.mi_device import MiDeviceSimulator
from xiaomi_thermo_manager.bluetooth.scanning import mac_from_xiaomi_advert
from xiaomi_thermo_manager.bluetooth.uuids import (
    MI_AUTH_CONTROL_CHARACTERISTIC,
    MI_AUTH_DATA_CHARACTERISTIC,
    MI_CONNECTION_SPEED_CHARACTERISTIC,
    MI_SERVICE,
    PVVX_COMMAND_CHARACTERISTIC,
    PVVX_SERVICE,
    TELINK_OTA_CHARACTERISTIC,
    TELINK_OTA_SERVICE,
)
from xiaomi_thermo_manager.firmware.ota import run_ota
from xiaomi_thermo_manager.firmware.signature import append_xiaomi_signature
from xiaomi_thermo_manager.firmware.telink_image import crc16_modbus
from xiaomi_thermo_manager.fleet.registry import OwnedDevice
from xiaomi_thermo_manager.fleet.selection import select_by_name
from xiaomi_thermo_manager.paths import PVVX_FIRMWARE, XIAOMI_SIGNATURE_BLOCK
from xiaomi_thermo_manager.pvvx.bthome import parse_bthome
from xiaomi_thermo_manager.pvvx.config import DesiredSettings, DeviceConfig, apply_settings
from xiaomi_thermo_manager.pvvx.display import build_show_number_command
from xiaomi_thermo_manager.pvvx.identity import ble_name_from_cloud
from xiaomi_thermo_manager.xiaomi.cloud import encrypt_request, rc4_drop1024, request_signature
from xiaomi_thermo_manager.xiaomi.mi_auth import MiAuthSession

FIXTURES = cast(dict[str, object], json.loads((Path(__file__).parent / "fixtures" / "legacy_outputs.json").read_text()))
TOKEN = bytes.fromhex("00112233445566778899aabb")
HOST_SCALAR = 0x0FEDCBA9876543210FEDCBA9876543210FEDCBA9876543210FEDCBA987654321
HOST_RANDOM = bytes(range(16))
SAMPLE_CONFIG = bytes.fromhex("555903100a065006a9313100b400")
AUTH_TIMEOUT_SECONDS = 10
OTA_SEED = 7
OTA_FIRMWARE_LENGTH = 1000
SIGNATURE_SEED = 11
SYNTHETIC_FIRMWARE_LENGTH = 5000
CONFIG_VERSION_BYTE_INDEX = 1
CONFIG_TAIL_START = 13
END_OTA_PREFIX = b"\x02\xff"


def fixture(key: str) -> dict[str, object]:
    return cast(dict[str, object], FIXTURES[key])


def as_writes(writes: list[tuple[str, str, bool]]) -> list[list[object]]:
    return [list(write) for write in writes]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fixed_random(length: int) -> bytes:
    return HOST_RANDOM[:length]


def mi_client(simulator: MiDeviceSimulator) -> FakeGattClient:
    properties = {
        MI_AUTH_CONTROL_CHARACTERISTIC: ["write-without-response", "notify"],
        MI_AUTH_DATA_CHARACTERISTIC: ["write-without-response", "notify"],
    }
    return FakeGattClient(services=make_services(properties, {MI_SERVICE}), responder=simulator)


async def test_mi_login_writes_match_legacy() -> None:
    client = mi_client(MiDeviceSimulator(token=TOKEN))
    session = MiAuthSession(client, token=TOKEN, random_bytes=fixed_random)
    await session.start()
    await session.login()
    await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
    await session.stop()
    assert as_writes(client.writes) == FIXTURES["mi_login_writes"]


async def test_mi_registration_matches_legacy() -> None:
    simulator = MiDeviceSimulator(token=b"")
    client = mi_client(simulator)
    session = MiAuthSession(
        client, random_bytes=fixed_random, create_private_key=lambda: ec.derive_private_key(HOST_SCALAR, ec.SECP256R1())
    )
    original_on_control = simulator.on_control

    def on_control(text: str) -> list[Notification]:
        if text == "13000000" and session.token is not None:
            simulator.token = session.token
        return original_on_control(text)

    simulator.on_control = on_control  # type: ignore[method-assign]
    await session.start()
    await session.register()
    await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
    await session.stop()
    assert as_writes(client.writes) == FIXTURES["mi_register_writes"]
    assert session.token is not None and session.token.hex() == FIXTURES["mi_register_token"]
    assert session.bindkey is not None and session.bindkey.hex() == FIXTURES["mi_register_bindkey"]


@pytest.mark.parametrize(("with_mi_service", "key"), [(True, "ota_with_mi"), (False, "ota_without_mi")])
async def test_ota_writes_match_legacy(*, with_mi_service: bool, key: str) -> None:
    generator = random.Random(OTA_SEED)
    firmware = bytes(generator.randrange(256) for _ in range(OTA_FIRMWARE_LENGTH))
    assert sha256(firmware) == FIXTURES["ota_firmware_seed7_1000_sha"]
    properties = {
        TELINK_OTA_CHARACTERISTIC: ["read", "write-without-response"],
        MI_CONNECTION_SPEED_CHARACTERISTIC: ["read", "write"],
    }
    services = {TELINK_OTA_SERVICE} | ({MI_SERVICE} if with_mi_service else set())
    client = FakeGattClient(services=make_services(properties, services))

    def disconnect_after_end(uuid: str, data: bytes) -> list[Notification]:
        if uuid == TELINK_OTA_CHARACTERISTIC and data[:2] == END_OTA_PREFIX:
            client.is_connected = False
        return []

    client.responder = disconnect_after_end
    await run_ota(client, firmware)
    expected = fixture(key)
    writes = as_writes(client.writes)
    assert len(writes) == expected["count"]
    assert sha256(json.dumps(writes).encode()) == expected["sha"]


@pytest.mark.parametrize("case_index", range(5))
async def test_config_writes_match_legacy(case_index: int) -> None:
    case = cast(list[dict[str, object]], FIXTURES["config_cases"])[case_index]
    desired_values = cast(dict[str, object], case["desired"])
    state = {"config": SAMPLE_CONFIG}

    def device(uuid: str, data: bytes) -> list[Notification]:
        if data == b"\x55":
            return [(PVVX_COMMAND_CHARACTERISTIC, state["config"])]
        if data[0] == 0x55 and len(data) > 1:
            state["config"] = (
                bytes([0x55, SAMPLE_CONFIG[CONFIG_VERSION_BYTE_INDEX]]) + data[1:] + SAMPLE_CONFIG[CONFIG_TAIL_START:]
            )
        return []

    properties = {PVVX_COMMAND_CHARACTERISTIC: ["read", "write", "write-without-response", "notify"]}
    client = FakeGattClient(services=make_services(properties, {PVVX_SERVICE}), responder=device)
    config = await apply_settings(client, DesiredSettings(**desired_values))  # type: ignore[arg-type]
    assert as_writes(client.writes) == case["writes"]
    legacy_result = cast(dict[str, object], case["result"])
    assert config.advertising_format_key == legacy_result["adv_type"]
    assert config.advertising_interval_ms == legacy_result["adv_interval_ms"]
    assert config.measure_interval == legacy_result["measure_interval"]
    assert config.flags == legacy_result["flg"] and config.flags2 == legacy_result["flg2"]


def test_config_decoding_matches_legacy() -> None:
    config = DeviceConfig.from_reply(SAMPLE_CONFIG)
    legacy = fixture("decode_sample")
    assert config.firmware_version == legacy["version"]
    assert config.advertising_interval_ms == legacy["adv_interval_ms"]
    assert config.hardware_id == legacy["hver"]
    assert config.averaging == legacy["av_meas_mem"]


@pytest.mark.skipif(
    not PVVX_FIRMWARE.exists() or not XIAOMI_SIGNATURE_BLOCK.exists(),
    reason="firmware binaries are not in the repository (download them into firmware/)",
)
def test_signature_on_real_firmware_matches_legacy() -> None:
    signed = append_xiaomi_signature(PVVX_FIRMWARE.read_bytes(), XIAOMI_SIGNATURE_BLOCK.read_bytes())
    expected = fixture("signature_real")
    assert (sha256(signed), len(signed)) == (expected["out_sha"], expected["len"])


def test_signature_on_synthetic_firmware_matches_legacy() -> None:
    expected = fixture("signature_synthetic")
    signed = append_xiaomi_signature(bytes.fromhex(str(expected["fw_hex"])), bytes.fromhex(str(expected["sign_hex"])))
    assert (sha256(signed), len(signed)) == (expected["out_sha"], expected["len"])


def test_crc16_matches_legacy() -> None:
    for data, crc in fixture("crc16").items():
        assert crc16_modbus(bytes.fromhex(data)) == crc


def test_display_packets_match_legacy() -> None:
    for key, packet in fixture("display_packets").items():
        number, duration, hardware_id = (int(part) for part in key.split("/"))
        assert build_show_number_command(number, duration, hardware_id).hex() == packet, key


def test_mac_from_advert_matches_legacy() -> None:
    for advert, mac in fixture("mi_mac").items():
        assert mac_from_xiaomi_advert(bytes.fromhex(advert)) == mac


def test_cloud_names_match_legacy() -> None:
    for key, name in fixture("names").items():
        cloud_name, prefix = key.split("|")
        assert ble_name_from_cloud(None if cloud_name == "None" else cloud_name, prefix) == name, key


def test_selection_matches_legacy() -> None:
    devices = {
        address: OwnedDevice(address, name, None, None, None, None)
        for address, name in [("A", "Temp Sypialnia"), ("B", "Temp Biuro"), ("C", "Temp Kuchnia")]
    }
    for key, addresses in fixture("select").items():
        only, skip = (None if part == "None" else part for part in key.split("|"))
        assert sorted(select_by_name(devices, only, skip)) == addresses, key


LEGACY_BTHOME_KEYS = {
    "temperature_c": "temp",
    "humidity_percent": "hum",
    "battery_percent": "batt",
    "voltage_v": "volt",
}


def test_bthome_parsing_matches_legacy() -> None:
    for payload, legacy in fixture("bthome").items():
        reading = parse_bthome(bytes.fromhex(payload))
        values = {LEGACY_BTHOME_KEYS[name]: value for name, value in vars(reading).items() if value is not None}
        assert values == legacy, payload


def test_rc4_matches_legacy() -> None:
    assert rc4_drop1024(b"secret-key", b"hello xiaomi " * 5).hex() == FIXTURES["rc4"]


def test_request_signature_matches_legacy() -> None:
    signature = request_signature(
        "https://de.api.io.mi.com/app/v2/home/x", "post", "c2lnbmVk", {"data": "{}", "rc4_hash__": "abc"}
    )
    assert signature == FIXTURES["enc_sig"]


def test_encrypted_cloud_request_matches_legacy() -> None:
    legacy = fixture("cloud_call")
    request = cast(dict[str, object], legacy["request"])
    ssecurity = base64.b64encode(b"0123456789abcdef").decode()
    params, _ = encrypt_request(
        "https://de.api.io.mi.com/app/v2/homeroom/gethome", {"fg": True, "limit": 300}, ssecurity, str(legacy["nonce"])
    )
    assert params == request["params"]
