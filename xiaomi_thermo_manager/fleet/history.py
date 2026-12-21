"""Append-only event history (devices.jsonl). Never put PINs, tokens or bindkeys in here."""

from __future__ import annotations

import json
import time
from typing import cast

from xiaomi_thermo_manager.paths import HISTORY_FILE
from xiaomi_thermo_manager.private_files import append_private_line, read_text

TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
EVENT_STAGE1_DONE = "stage1_0159c"
EVENT_LOGGED_IN = "logged_in"
EVENT_ACTIVATED = "activated"
EVENT_FLASHED = "flashed"
EVENT_CONFIG = "config"
EVENT_NAME = "name"
EVENT_PIN = "pin"


def record_event(event: str, **fields: object) -> None:
    entry = {**fields, "event": event, "ts": time.strftime(TIMESTAMP_FORMAT)}
    append_private_line(HISTORY_FILE, json.dumps(entry, ensure_ascii=False))


def read_events() -> list[dict[str, object]]:
    if not HISTORY_FILE.exists():
        return []
    return [cast(dict[str, object], json.loads(line)) for line in read_text(HISTORY_FILE).splitlines() if line.strip()]


def finished_stage_one(address: str, mac: str | None) -> bool:
    """Stage 1 (signed original 0159c) leaves the device on stock firmware, so only the history tells us."""
    return any(
        event.get("event") == EVENT_STAGE1_DONE
        and (event.get("address") == address or (mac and event.get("mac") == mac))
        for event in read_events()
    )
