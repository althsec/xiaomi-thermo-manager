"""What the app knows from adverts, and which selected thermometers can be acted on right now."""

from __future__ import annotations

from dataclasses import dataclass, field

from xiaomi_thermo_manager.fleet.operations import Target
from xiaomi_thermo_manager.fleet.registry import OwnedDevice

FRESH_READING_SECONDS = 120
TARGET_SEEN_WITHIN_SECONDS = 180


@dataclass
class LiveReading:
    name: str | None = None
    rssi: int | None = None
    seen_at: float | None = None
    temperature_c: float | None = None
    humidity_percent: float | None = None
    battery_percent: int | None = None
    sends_bthome: bool = False

    def is_fresh(self, now: float, within_seconds: float = FRESH_READING_SECONDS) -> bool:
        return self.seen_at is not None and now - self.seen_at < within_seconds


@dataclass(frozen=True)
class TargetSelection:
    in_range: list[Target] = field(default_factory=list)
    out_of_range_names: list[str] = field(default_factory=list)


def select_targets(
    owned: dict[str, OwnedDevice], selected: set[str], live: dict[str, LiveReading], now: float
) -> TargetSelection:
    """Selected (or, with nothing selected, all) thermometers split into reachable ones, strongest first,
    and the names of those not heard from recently - which must be reported, never dropped silently."""
    in_range: list[Target] = []
    out_of_range_names: list[str] = []
    for address in sorted(selected or set(owned), key=lambda address: owned[address].name if address in owned else ""):
        if address not in owned:
            continue
        reading = live.get(address)
        if reading is not None and reading.is_fresh(now, TARGET_SEEN_WITHIN_SECONDS):
            in_range.append(Target(address, owned[address].name, reading.rssi or 0))
        else:
            out_of_range_names.append(owned[address].name)
    in_range.sort(key=lambda target: -target.rssi)
    return TargetSelection(in_range, out_of_range_names)
