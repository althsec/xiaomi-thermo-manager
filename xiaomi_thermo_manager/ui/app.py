"""Xiaomi Thermo Manager: full-screen terminal app for the user's pvvx thermometers (EN/PL).

macOS: run it in Terminal.app, which holds the Bluetooth permission (menu.command does that on double-click).
Works on macOS, Linux (BlueZ) and Windows 10+ (bleak backends).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import webbrowser
from collections.abc import Awaitable
from dataclasses import asdict
from typing import ClassVar

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.widgets import DataTable, Header, RichLog, Static

from xiaomi_thermo_manager.activity_log import TIMESTAMP_FORMAT, set_log_sink
from xiaomi_thermo_manager.bluetooth.scanning import scan_result_from, seen_devices
from xiaomi_thermo_manager.bluetooth.uuids import BTHOME_ADVERT_SERVICE
from xiaomi_thermo_manager.fleet.history import EVENT_CONFIG, EVENT_NAME, EVENT_PIN, record_event
from xiaomi_thermo_manager.fleet.operations import (
    DeviceAction,
    OperationResult,
    OperationStatus,
    Target,
    is_pin_protected,
    run_on_each,
)
from xiaomi_thermo_manager.fleet.pairing_state import forget_pairing
from xiaomi_thermo_manager.fleet.provisioning import ProvisioningRequest, provision_new_thermometers
from xiaomi_thermo_manager.fleet.registry import (
    FIRMWARE_PVVX,
    FIRMWARE_XIAOMI,
    OwnedDevice,
    load_owned_devices,
    remember_name,
)
from xiaomi_thermo_manager.fleet.settings_file import (
    desired_settings_for,
    load_settings_document,
    per_device_overrides,
    save_settings_document,
    store_settings,
)
from xiaomi_thermo_manager.host_system import current_host_system
from xiaomi_thermo_manager.paths import APP_LOG_FILE, LAUNCHER_SCRIPT, LOGS_DIR, PVVX_FIRMWARE, SMOKE_TEST_REPORT
from xiaomi_thermo_manager.private_files import append_private_line, ensure_private_directory, write_private_text
from xiaomi_thermo_manager.pvvx.bthome import parse_bthome
from xiaomi_thermo_manager.pvvx.config import apply_settings, read_config
from xiaomi_thermo_manager.pvvx.display import SHOW_UNTIL_CLEARED, clear_number, show_number
from xiaomi_thermo_manager.pvvx.identity import set_name
from xiaomi_thermo_manager.pvvx.pin import (
    DISABLED_PIN,
    FleetPin,
    PinStatus,
    PinVault,
    SetPinOutcome,
    change_pin_on_device,
    generate_pin,
)
from xiaomi_thermo_manager.safe_text import clean, error_text, printable
from xiaomi_thermo_manager.ui.i18n import TRANSLATIONS, load_language, save_language
from xiaomi_thermo_manager.ui.live_readings import (
    FRESH_READING_SECONDS,
    TARGET_SEEN_WITHIN_SECONDS,
    LiveReading,
    select_targets,
)
from xiaomi_thermo_manager.ui.screens import (
    ConfirmScreen,
    NameRow,
    NamesScreen,
    PinChoice,
    PinMode,
    PinRevealRow,
    PinRevealScreen,
    PinScreen,
    SettingsScreen,
)
from xiaomi_thermo_manager.xiaomi.cloud import QrLoginPrompt, XiaomiCloud

COLUMNS = ("sel", "name", "temp", "hum", "batt", "rssi", "hw", "fw", "ver", "pin", "mac", "seen")
SECONDS_PER_MINUTE = 60
PROBLEM_NOTICE_SECONDS = 20
LOG_DATE_FORMAT = "%Y-%m-%d"
REFRESH_EVERY_SECONDS = 1.0
COLD_BELOW_C = 18
WARM_ABOVE_C = 26
LOW_BATTERY_PERCENT = 20
LOG_HEIGHT_LINES = 12
FLASH_SCAN_SECONDS = 60.0
DEFAULT_NAME_PREFIX = "Temp "
SMOKE_CONFIG_SETTLE_SECONDS = 15
PIN_HINT_SECONDS = 15
PIN_AFTER_SECONDS = 20
PIN_STATUS_REFRESH_SECONDS = 15.0
PIN_STATUS_STYLES = {
    PinStatus.ENABLED: "bold green",
    PinStatus.DISABLED: "dim",
    PinStatus.UNCONFIRMED: "bold yellow",
    PinStatus.UNKNOWN: "dim",
}
MACOS = "darwin"
APPLE_TERMINAL = "Apple_Terminal"

ENV_SMOKE_SECONDS = "THERMO_SMOKE"
ENV_SMOKE_VERSIONS = "THERMO_SMOKE_VERSIONS"
ENV_SMOKE_CONFIG_NAME = "THERMO_SMOKE_CFG"
ENV_NO_BLUETOOTH = "THERMO_NO_BT"
ENV_NO_RELAUNCH = "THERMO_NO_RELAUNCH"


class ThermometerApp(App[None]):
    CSS = f"""
    #table {{ height: 1fr; }}
    #status {{ height: 1; padding: 0 1; background: $boost; }}
    #log {{ height: {LOG_HEIGHT_LINES}; border-top: solid $accent; }}
    #keys {{ height: auto; padding: 0 1; background: $panel; }}
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("space", "toggle_selection", show=False),
        Binding("a", "select_all", show=False),
        Binding("s", "settings", show=False),
        Binding("i", "identify", show=False),
        Binding("n", "rename", show=False),
        Binding("c", "clear_digits", show=False),
        Binding("f", "flash", show=False),
        Binding("v", "versions", show=False),
        Binding("x", "login", show=False),
        Binding("p", "pin", show=False),
        Binding("P", "reveal_pins", show=False),
        Binding("l", "switch_language", show=False),
        Binding("q", "quit", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.language = load_language()
        self.live: dict[str, LiveReading] = {}
        self.stock_seen_at: dict[str, float] = {}
        # Kept in memory and refreshed once a second: adverts arrive many times per second and must not each
        # read my_devices.json (or the keyring) from disk.
        self.owned: dict[str, OwnedDevice] = {}
        self.owned_macs: set[str] = set()
        self.pin_statuses: dict[str, PinStatus] = {}
        self.pin_statuses_read_at = 0.0
        self.selected: set[str] = set()
        self.scanner: BleakScanner | None = None
        self.busy = False

    @property
    def texts(self) -> dict[str, str]:
        return TRANSLATIONS[self.language]

    # ---- layout --------------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
        yield Static(id="status")
        yield RichLog(id="log", wrap=True, markup=False)
        yield Static(id="keys")

    async def on_mount(self) -> None:
        set_log_sink(self.log_line)
        self.build_table()
        self.set_interval(REFRESH_EVERY_SECONDS, self.refresh_rows)
        await self.start_scanner()
        smoke_seconds = os.environ.get(ENV_SMOKE_SECONDS)
        if smoke_seconds:
            self.set_timer(float(smoke_seconds), self.run_smoke_test)

    async def run_smoke_test(self) -> None:
        """Self-test used after changes: collect live data (optionally run operations), dump it, exit."""
        if os.environ.get(ENV_SMOKE_VERSIONS):
            await self.run_on_targets(self.targets(), self.describe_versions)
        only = os.environ.get(ENV_SMOKE_CONFIG_NAME)
        if only:
            self.selected = {
                address for address, device in load_owned_devices().items() if only.lower() in device.name.lower()
            }
            await self.run_on_targets(self.targets(), self.apply_saved_settings)
            await asyncio.sleep(SMOKE_CONFIG_SETTLE_SECONDS)
        ensure_private_directory(LOGS_DIR)
        write_private_text(
            SMOKE_TEST_REPORT,
            json.dumps(
                {
                    "live": {address: asdict(reading) for address, reading in self.live.items()},
                    "stock": len(self.stock_seen_at),
                    "status": str(self.query_one("#status", Static).render()),
                    "log": [line.text for line in self.query_one("#log", RichLog).lines],
                },
                indent=1,
                ensure_ascii=False,
                default=str,
            ),
        )
        await self.action_quit()

    def build_table(self) -> None:
        self.title = self.texts["title"]
        table = self.query_one("#table", DataTable)
        table.clear(columns=True)
        for key in COLUMNS:
            table.add_column(self.texts["col_" + key], key=key)
        for address in load_owned_devices():
            table.add_row(*["" for _ in COLUMNS], key=address)
        self.query_one("#keys", Static).update(Text.from_markup(self.texts["keys"]))
        self.refresh_rows()

    def log_line(self, message: str) -> None:
        line = f"{time.strftime(TIMESTAMP_FORMAT)} {printable(message)}"
        self.query_one("#log", RichLog).write(line)
        # Kept on disk (readable by this user only) so a run can be looked at afterwards; no secret is ever logged.
        ensure_private_directory(LOGS_DIR)
        append_private_line(APP_LOG_FILE, time.strftime(LOG_DATE_FORMAT) + " " + line)

    # ---- live scanning -------------------------------------------------------------------
    def on_advertisement(self, device: BLEDevice, advertisement: AdvertisementData) -> None:
        seen_devices.remember(device)
        result = scan_result_from(device, advertisement, None)
        if result is not None and result.is_stock_xiaomi:
            self.stock_seen_at[device.address] = time.time()
        if device.address not in self.owned and device.address.upper() not in self.owned_macs:
            return
        reading = self.live.setdefault(device.address, LiveReading())
        reading.name = clean(advertisement.local_name) or reading.name
        reading.rssi = advertisement.rssi
        reading.seen_at = time.time()
        bthome_payload = (advertisement.service_data or {}).get(BTHOME_ADVERT_SERVICE)
        if bthome_payload:
            parsed = parse_bthome(bytes(bthome_payload))
            reading.sends_bthome = True
            reading.temperature_c = parsed.temperature_c if parsed.temperature_c is not None else reading.temperature_c
            reading.humidity_percent = (
                parsed.humidity_percent if parsed.humidity_percent is not None else reading.humidity_percent
            )
            reading.battery_percent = (
                parsed.battery_percent if parsed.battery_percent is not None else reading.battery_percent
            )

    async def start_scanner(self) -> None:
        if os.environ.get(ENV_NO_BLUETOOTH):
            return
        if self.scanner is None:
            self.scanner = BleakScanner(self.on_advertisement)
            await self.scanner.start()

    async def stop_scanner(self) -> None:
        if self.scanner is not None:
            try:
                await self.scanner.stop()
            finally:
                self.scanner = None

    # ---- table ---------------------------------------------------------------------------
    def firmware_cell(self, device: OwnedDevice, reading: LiveReading) -> Text:
        firmware = device.firmware
        if not firmware and reading.sends_bthome:  # only pvvx sends BTHome adverts
            firmware = FIRMWARE_PVVX
        if firmware == FIRMWARE_PVVX:
            return Text("pvvx", style="bold green")
        if firmware == FIRMWARE_XIAOMI:
            return Text(self.texts["stock"], style="bold yellow")
        return Text("?", style="dim")

    def row_cells(self, address: str, device: OwnedDevice, now: float) -> dict[str, Text]:
        reading = self.live.get(address, LiveReading())
        is_fresh = reading.is_fresh(now)
        dim = "" if is_fresh else "dim"
        temperature = reading.temperature_c
        if temperature is None or not is_fresh:
            temperature_style = "dim"
        elif temperature < COLD_BELOW_C:
            temperature_style = "cyan"
        elif temperature > WARM_ABOVE_C:
            temperature_style = "red"
        else:
            temperature_style = "green"
        battery = reading.battery_percent
        is_selected = address in self.selected
        return {
            "sel": Text("●" if is_selected else "○", style="bold yellow" if is_selected else "dim"),
            "name": Text(clean(device.name), style="bold " + dim),
            "temp": Text(f"{temperature:.1f} °C" if temperature is not None else "-", style=temperature_style),
            "hum": Text(
                f"{reading.humidity_percent:.0f} %" if reading.humidity_percent is not None else "-", style=dim
            ),
            "batt": Text(
                f"{battery} %" if battery is not None else "-",
                style="red" if battery is not None and battery < LOW_BATTERY_PERCENT else dim,
            ),
            "rssi": Text(f"{reading.rssi} dBm" if reading.rssi is not None else "-", style=dim),
            "hw": Text(clean(device.hardware) or "?", style="" if device.hardware else "dim"),
            "fw": self.firmware_cell(device, reading),
            "ver": Text(clean(device.version) or "?", style="" if device.version else "dim"),
            "pin": self.pin_cell(device.mac),
            "mac": Text(device.mac or "?", style="dim"),
            "seen": Text(
                self.texts["ago"].format(s=int(now - reading.seen_at))
                if reading.seen_at is not None
                else self.texts["not_in_range"],
                style=dim,
            ),
        }

    def pin_cell(self, mac: str | None) -> Text:
        status = self.pin_statuses.get(mac, PinStatus.UNKNOWN) if mac else PinStatus.UNKNOWN
        return Text(self.texts["pin_" + status.value], style=PIN_STATUS_STYLES[status])

    def refresh_pin_statuses(self, now: float, *, force: bool = False) -> None:
        if not force and now - self.pin_statuses_read_at < PIN_STATUS_REFRESH_SECONDS:
            return
        vault = PinVault()
        self.pin_statuses = {device.mac: vault.status(device.mac) for device in self.owned.values() if device.mac}
        self.pin_statuses_read_at = now

    def refresh_rows(self) -> None:
        table = self.query_one("#table", DataTable)
        now = time.time()
        owned = load_owned_devices()
        self.owned = owned
        self.owned_macs = {device.mac.upper() for device in owned.values() if device.mac}
        self.stock_seen_at = {
            address: seen_at for address, seen_at in self.stock_seen_at.items() if now - seen_at < FRESH_READING_SECONDS
        }
        self.refresh_pin_statuses(now)
        for address, device in owned.items():
            if address not in table.rows:
                table.add_row(*["" for _ in COLUMNS], key=address)
            for column, cell in self.row_cells(address, device, now).items():
                table.update_cell(address, column, cell, update_width=True)
        in_range = sum(1 for address in owned if self.live.get(address, LiveReading()).is_fresh(now))
        stock = sum(1 for seen_at in self.stock_seen_at.values() if now - seen_at < FRESH_READING_SECONDS)
        status = self.texts["status"].format(mine=in_range, stock=stock, sel=len(self.selected) or "-")
        if self.busy:
            status = self.texts["scan_paused"] + " · " + status
        self.query_one("#status", Static).update(status)

    # ---- selection -----------------------------------------------------------------------
    def address_under_cursor(self) -> str | None:
        table = self.query_one("#table", DataTable)
        if not table.row_count:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def action_toggle_selection(self) -> None:
        address = self.address_under_cursor()
        if address:
            self.selected.symmetric_difference_update({address})
            self.refresh_rows()

    def action_select_all(self) -> None:
        owned = set(load_owned_devices())
        self.selected = set() if self.selected == owned else owned
        self.refresh_rows()

    def selected_names(self) -> list[str]:
        owned = load_owned_devices()
        return [owned[address].name for address in self.selected if address in owned]

    def targets(self) -> list[Target]:
        """Selected (or all) of the user's thermometers that are in range right now."""
        selection = select_targets(load_owned_devices(), self.selected, self.live, time.time())
        targets = selection.in_range
        if not targets:
            self.notify(self.texts["targets_none"], severity="warning")
        elif selection.out_of_range_names:
            self.notify(
                self.texts["targets_out_of_range"].format(
                    names=", ".join(clean(name) for name in selection.out_of_range_names),
                    minutes=TARGET_SEEN_WITHIN_SECONDS // SECONDS_PER_MINUTE,
                ),
                severity="warning",
                timeout=PROBLEM_NOTICE_SECONDS,
                markup=False,
            )
        protected = [clean(target.name) for target in targets if is_pin_protected(target.address)]
        if protected:
            self.notify(
                self.texts["pin_pairing_hint_" + current_host_system().value].format(names=", ".join(protected)),
                timeout=PIN_HINT_SECONDS,
                markup=False,
            )
        return targets

    def who(self) -> str:
        return ", ".join(self.selected_names()) if self.selected else self.texts["all"]

    def action_switch_language(self) -> None:
        self.language = self.language.other()
        save_language(self.language)
        self.build_table()

    # ---- operations (Bluetooth scanner paused meanwhile) ---------------------------------
    async def run_operation(self, operation: Awaitable[object]) -> None:
        self.busy = True
        await self.stop_scanner()
        try:
            await operation
            self.log_line(self.texts["done"])
        except (SystemExit, Exception) as error:
            self.log_line(f"! {error_text(error)}")
        finally:
            self.busy = False
            await self.start_scanner()
            self.refresh_pin_statuses(time.time(), force=True)
            self.build_table()

    async def run_on_targets(self, targets: list[Target], action: DeviceAction) -> None:
        """Like run_operation, but also says which thermometers did not get the change."""
        results: list[OperationResult] = []

        async def collect() -> None:
            results.extend(await run_on_each(targets, action))

        await self.run_operation(collect())
        problems = [clean(result.name) for result in results if result.status != OperationStatus.DONE]
        if problems:
            self.notify(
                self.texts["operation_problems"].format(names=", ".join(problems)),
                severity="error",
                timeout=PROBLEM_NOTICE_SECONDS,
                markup=False,
            )

    def is_busy(self) -> bool:
        if self.busy:
            self.notify(self.texts["busy"])
        return self.busy

    @staticmethod
    async def apply_saved_settings(client: BleakClient, target: Target) -> str:
        config = await apply_settings(client, desired_settings_for(target.name))
        record_event(EVENT_CONFIG, address=target.address, name=target.name, cfg=config.summary())
        return f"ok ({config.advertising_format_key}, {config.advertising_interval_ms:.0f} ms)"

    @staticmethod
    async def describe_versions(_: BleakClient, target: Target) -> str:
        device = load_owned_devices().get(target.address)
        if device is None:
            return "?"
        return f"{device.hardware} · {device.firmware} {device.version}"

    @staticmethod
    async def rename_on_device(client: BleakClient, target: Target, new_name: str) -> str:
        reported = await set_name(client, new_name)
        if reported == new_name:
            remember_name(target.address, new_name)
            record_event(EVENT_NAME, address=target.address, old=target.name, name=new_name)
        return reported or "?"

    @work(exclusive=True, group="operation")
    async def action_settings(self) -> None:
        if self.is_busy():
            return
        document = load_settings_document()
        names = self.selected_names()
        shown = dict(document)
        if names:
            shown.update(per_device_overrides(document).get(names[0], {}))
        new_values = await self.push_screen_wait(SettingsScreen(self.texts, self.who(), shown))
        if not new_values:
            return
        # Stored per device so later "apply to all" runs keep these values for the selected thermometers.
        save_settings_document(store_settings(document, new_values, names))
        targets = self.targets()
        if targets:
            await self.run_on_targets(targets, self.apply_saved_settings)

    @work(exclusive=True, group="operation")
    async def action_identify(self) -> None:
        if self.is_busy():
            return
        targets = self.targets()
        if not targets:
            return
        shown: list[Target] = []

        async def show(client: BleakClient, target: Target) -> str:
            number = len(shown) + 1
            await show_number(client, number, SHOW_UNTIL_CLEARED, (await read_config(client)).hardware_id)
            shown.append(target)
            return str(number)

        await self.run_on_targets(targets, show)
        if not shown:
            return
        rows = [NameRow(target.address, f"{number}  ({target.name})") for number, target in enumerate(shown, 1)]
        new_names = await self.push_screen_wait(NamesScreen(self.texts, self.texts["names_title"], rows)) or {}

        async def name_and_clear(client: BleakClient, target: Target) -> str:
            if target.address in new_names:
                await self.rename_on_device(client, target, new_names[target.address])
            await clear_number(client, (await read_config(client)).hardware_id)
            return f"{target.name} -> {new_names.get(target.address, target.name)}"

        await self.run_on_targets(shown, name_and_clear)

    @work(exclusive=True, group="operation")
    async def action_rename(self) -> None:
        if self.is_busy():
            return
        targets = self.targets()
        if not targets:
            return
        rows = [NameRow(target.address, target.name) for target in targets]
        new_names = await self.push_screen_wait(NamesScreen(self.texts, self.texts["rename_title"], rows))
        if not new_names:
            return

        async def rename(client: BleakClient, target: Target) -> str:
            return await self.rename_on_device(client, target, new_names[target.address])

        await self.run_on_targets([target for target in targets if target.address in new_names], rename)

    @work(exclusive=True, group="operation")
    async def action_clear_digits(self) -> None:
        if self.is_busy():
            return
        targets = self.targets()
        if not targets:
            return

        async def clear(client: BleakClient, _: Target) -> str:
            await clear_number(client, (await read_config(client)).hardware_id)
            return "ok"

        await self.run_on_targets(targets, clear)

    @work(exclusive=True, group="operation")
    async def action_versions(self) -> None:
        if self.is_busy():
            return
        targets = self.targets()
        if targets:
            # run_on_each reads and stores hardware/firmware of every device it connects to.
            await self.run_on_targets(targets, self.describe_versions)

    async def choose_shared_pin(self, choice: PinChoice) -> int | None:
        """Saves a newly typed shared PIN before any thermometer gets it, so it can never exist only on devices."""
        if choice.new_shared_pin is not None:
            FleetPin().save(choice.new_shared_pin)
            self.log_line(self.texts["pin_shared_saved"])
            return choice.new_shared_pin
        return FleetPin().load()

    @work(exclusive=True, group="operation")
    async def action_pin(self) -> None:
        if self.is_busy():
            return
        choice = await self.push_screen_wait(PinScreen(self.texts, self.who()))
        if not choice:
            return
        if choice.mode == PinMode.FORGET_PAIRING:
            owned = load_owned_devices()
            addresses = [address for address in (self.selected or set(owned)) if address in owned]
            for address in addresses:
                forget_pairing(address)
            names = ", ".join(clean(owned[address].name) for address in addresses)
            self.notify(self.texts["pin_forgotten"].format(names=names), timeout=PIN_AFTER_SECONDS, markup=False)
            return
        shared_pin = await self.choose_shared_pin(choice) if choice.mode == PinMode.SHARED else None
        if choice.mode == PinMode.SHARED and shared_pin is None:
            self.notify(self.texts["pin_invalid"], severity="error")
            return
        targets = self.targets()
        if not targets:
            return
        texts = self.texts
        outcome_texts = {
            SetPinOutcome.SAVED: texts["pin_outcome_saved"],
            SetPinOutcome.UNCHANGED: texts["pin_outcome_unchanged"],
            SetPinOutcome.FLASH_ERROR: texts["pin_outcome_flash_error"],
            SetPinOutcome.NO_REPLY: texts["pin_outcome_no_reply"],
            SetPinOutcome.UNKNOWN_REPLY: texts["pin_outcome_unknown_reply"],
        }

        async def set_pin(client: BleakClient, target: Target) -> str:
            device = load_owned_devices().get(target.address)
            if device is None or not device.mac:
                return texts["pin_no_mac"]
            match choice.mode:
                case PinMode.DISABLE:
                    new_pin = DISABLED_PIN
                case PinMode.SHARED if shared_pin is not None:
                    new_pin = shared_pin
                case _:
                    new_pin = generate_pin()
            outcome = await change_pin_on_device(client, PinVault(), device.mac, new_pin)
            forget_pairing(target.address)  # pvvx erases its pairings when the PIN changes
            record_event(
                EVENT_PIN,
                address=target.address,
                name=target.name,
                outcome=outcome.value,
                enabled=new_pin != DISABLED_PIN,
            )
            if choice.mode == PinMode.DISABLE and outcome == SetPinOutcome.SAVED:
                return texts["pin_disabled_done"]
            return outcome_texts[outcome]

        await self.run_on_targets(targets, set_pin)
        self.notify(texts["pin_after_" + current_host_system().value], timeout=PIN_AFTER_SECONDS)

    def action_reveal_pins(self) -> None:
        owned = load_owned_devices()
        addresses = [address for address in (self.selected or set(owned)) if address in owned]
        rows = [
            PinRevealRow(owned[address].name, owned[address].mac or "")
            for address in sorted(addresses, key=lambda address: owned[address].name)
        ]
        self.push_screen(PinRevealScreen(self.texts, rows))

    async def shared_pin_ready(self) -> bool:
        """New thermometers get the shared PIN right after flashing, so it has to exist before flashing."""
        if FleetPin().load() is not None:
            return True
        choice = await self.push_screen_wait(PinScreen(self.texts, self.who(), only_shared=True))
        return bool(choice and await self.choose_shared_pin(choice) is not None)

    @work(exclusive=True, group="operation")
    async def action_flash(self) -> None:
        if self.is_busy() or not await self.shared_pin_ready():
            return
        prefix = await self.push_screen_wait(
            ConfirmScreen(self.texts, self.texts["flash_title"], self.texts["flash_text"], DEFAULT_NAME_PREFIX)
        )
        if prefix is None:
            return
        await self.run_operation(
            provision_new_thermometers(
                ProvisioningRequest(
                    scan_seconds=FLASH_SCAN_SECONDS,
                    firmware=PVVX_FIRMWARE,
                    name_prefix=prefix,
                    keep_name=False,
                    allow_unknown_hardware=False,
                )
            )
        )

    def show_login_qr(self, prompt: QrLoginPrompt) -> None:
        """Runs in the login thread."""
        self.call_from_thread(self.log_line, f"QR: {prompt.image_path}")
        if sys.platform == MACOS:
            subprocess.run(["open", str(prompt.image_path)], check=False)
        else:
            webbrowser.open(prompt.image_path.as_uri())

    @work(exclusive=True, group="operation")
    async def action_login(self) -> None:
        if self.is_busy():
            return
        if (
            await self.push_screen_wait(ConfirmScreen(self.texts, self.texts["login_title"], self.texts["login_text"]))
            is None
        ):
            return
        self.busy = True
        try:
            await asyncio.to_thread(XiaomiCloud().login_with_qr, self.show_login_qr)
            devices = await asyncio.to_thread(XiaomiCloud().ble_devices)
            self.log_line(f"Mi Home: {len(devices)} BLE")
        except Exception as error:
            self.log_line(f"! {error_text(error)}")
        finally:
            self.busy = False

    async def action_quit(self) -> None:
        await self.stop_scanner()
        self.exit()


def ensure_terminal_app() -> None:
    """macOS: Bluetooth only works from Terminal.app (it holds the permission) - relaunch there."""
    if sys.platform != MACOS or os.environ.get("TERM_PROGRAM") == APPLE_TERMINAL or os.environ.get(ENV_NO_RELAUNCH):
        return
    print(TRANSLATIONS[load_language()]["relaunching"])
    subprocess.run(["open", "-a", "Terminal", str(LAUNCHER_SCRIPT)], check=False)
    sys.exit(0)


def main() -> None:
    ensure_terminal_app()
    ThermometerApp().run()
