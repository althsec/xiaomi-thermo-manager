from __future__ import annotations

import asyncio
import contextlib

from bleak import BleakClient, BleakScanner

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.scanning import seen_devices
from xiaomi_thermo_manager.safe_text import error_text

DEFAULT_CONNECT_ATTEMPTS = 4
DISCOVERY_TIMEOUT_SECONDS = 30.0
CONNECT_TIMEOUT_SECONDS = 20.0
SETTLE_AFTER_CONNECT_SECONDS = 1.5
PAUSE_BETWEEN_ATTEMPTS_SECONDS = 2.0


async def connect(address: str, attempts: int = DEFAULT_CONNECT_ATTEMPTS) -> BleakClient:
    """Connect with retries; the first attempt reuses the device from the last scan."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            device = seen_devices.get(address) if attempt == 0 else None
            device = device or await BleakScanner.find_device_by_address(address, timeout=DISCOVERY_TIMEOUT_SECONDS)
            if device is None:
                raise RuntimeError("device not found in scan")
            client = BleakClient(device, timeout=CONNECT_TIMEOUT_SECONDS)
            await client.connect()
            # The first command right after connecting is often lost while macOS negotiates parameters.
            await asyncio.sleep(SETTLE_AFTER_CONNECT_SECONDS)
            return client
        except Exception as error:
            last_error = error
            log(f"  connect attempt {attempt + 1} failed: {error_text(error)}")
            await asyncio.sleep(PAUSE_BETWEEN_ATTEMPTS_SECONDS)
    raise RuntimeError(f"cannot connect to {address}: {error_text(last_error) if last_error else '?'}")


async def disconnect_quietly(client: BleakClient) -> None:
    with contextlib.suppress(Exception):
        await client.disconnect()
