"""A device that cannot prove it knows the Mi token must never receive the host's proof or a firmware image."""

from __future__ import annotations

import asyncio

import pytest

from tests.support.mi_device import MiDeviceSimulator
from tests.test_legacy_parity import AUTH_TIMEOUT_SECONDS, TOKEN, fixed_random, mi_client
from xiaomi_thermo_manager.bluetooth.uuids import MI_AUTH_DATA_CHARACTERISTIC
from xiaomi_thermo_manager.xiaomi.mi_auth import (
    ANNOUNCE_HOST_INFO,
    ANNOUNCE_HOST_INFO_COMPACT,
    DeviceAuthenticationError,
    LoginStep,
    MiAuthSession,
)

OTHER_TOKEN = bytes.fromhex("ffeeddccbbaa998877665544")


def data_writes(writes: list[tuple[str, str, bool]]) -> list[str]:
    return [payload for uuid, payload, _ in writes if uuid == MI_AUTH_DATA_CHARACTERISTIC]


async def test_wrong_device_proof_stops_the_two_frame_login() -> None:
    client = mi_client(MiDeviceSimulator(token=OTHER_TOKEN))
    session = MiAuthSession(client, token=TOKEN, random_bytes=fixed_random)
    await session.start()
    await session.login()
    with pytest.raises(DeviceAuthenticationError):
        await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
    await session.stop()
    assert ANNOUNCE_HOST_INFO not in data_writes(client.writes)


async def test_right_device_proof_still_logs_in() -> None:
    client = mi_client(MiDeviceSimulator(token=TOKEN))
    session = MiAuthSession(client, token=TOKEN, random_bytes=fixed_random)
    await session.start()
    await session.login()
    assert await asyncio.wait_for(session.finished, AUTH_TIMEOUT_SECONDS)
    await session.stop()


async def test_wrong_device_proof_stops_the_compact_login() -> None:
    client = mi_client(MiDeviceSimulator(token=OTHER_TOKEN))
    session = MiAuthSession(client, token=TOKEN, random_bytes=fixed_random)
    session.host_random, session.device_random = "00" * 16, "11" * 16
    session.derive_login_proofs()
    session.step = LoginStep.COMPACT_RANDOM_RECEIVED
    await session.receive_compact_device_info("ab" * 32)
    assert session.step == LoginStep.IDLE
    assert ANNOUNCE_HOST_INFO_COMPACT not in data_writes(client.writes)
    with pytest.raises(DeviceAuthenticationError):
        session.finished.result()
