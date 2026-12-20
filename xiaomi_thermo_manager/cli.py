"""Command line: `python -m xiaomi_thermo_manager.cli <command>` (macOS: through ./thermo).

The terminal app (`python -m xiaomi_thermo_manager`) is the user-facing interface.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from pathlib import Path

from bleak import BleakClient

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.device_information import read_device_information
from xiaomi_thermo_manager.bluetooth.gatt import write_characteristic
from xiaomi_thermo_manager.bluetooth.scanning import scan_for_thermometers
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_COMMAND_CHARACTERISTIC
from xiaomi_thermo_manager.firmware.flashing import FlashOutcome, flash_thermometer
from xiaomi_thermo_manager.fleet.history import EVENT_CONFIG, EVENT_NAME, EVENT_PIN, record_event
from xiaomi_thermo_manager.fleet.operations import Target, find_targets, run_on_each
from xiaomi_thermo_manager.fleet.provisioning import ProvisioningRequest, provision_new_thermometers
from xiaomi_thermo_manager.fleet.registry import is_owned, load_owned_devices, remember_mac, remember_name
from xiaomi_thermo_manager.fleet.settings_file import desired_settings_for
from xiaomi_thermo_manager.paths import IDENTIFY_MAPPING_FILE, PVVX_FIRMWARE
from xiaomi_thermo_manager.pvvx.config import ADVERTISING_FORMAT_NAMES, DesiredSettings, apply_settings, read_config
from xiaomi_thermo_manager.pvvx.display import SHOW_UNTIL_CLEARED, clear_number, show_number
from xiaomi_thermo_manager.pvvx.identity import is_valid_name, read_mac, set_name
from xiaomi_thermo_manager.pvvx.pin import DISABLED_PIN, PinVault, change_pin_on_device, generate_pin
from xiaomi_thermo_manager.xiaomi.cloud_cli import CloudAction, run_cloud_action

DEFAULT_SCAN_SECONDS = 60.0
MAC_SCAN_SECONDS = 75.0
NAME_SCAN_SECONDS = 40.0
AFTER_FLASH_REBOOT_SECONDS = 15.0
AFTER_FLASH_SCAN_SECONDS = 20.0
RAW_REPLY_WAIT_SECONDS = 3.0
DEFAULT_NAME_PREFIX = "Temp "
TRUE_WORDS = ("1", "true", "yes", "on")
JSON_INDENT = 2

Handler = Callable[[argparse.Namespace], Coroutine[object, object, None]]


def parse_bool(text: str) -> bool:
    return text.lower() in TRUE_WORDS


async def command_scan(args: argparse.Namespace) -> None:
    found = await scan_for_thermometers(args.timeout)
    for result in sorted(found.values(), key=lambda result: -result.rssi):
        kinds = ",".join(sorted(kind.value for kind in result.kinds))
        print(f"{result.address}  {result.name + ' [' + kinds + ']':32s} rssi={result.rssi}  mac={result.mac or '?'}")
    if not found:
        print("nothing found")


async def command_list(args: argparse.Namespace) -> None:
    found = await scan_for_thermometers(args.timeout)
    print("my thermometers:")
    for address, device in load_owned_devices().items():
        if address in found:
            print(f"  {found[address].name:22s} rssi={found[address].rssi:4d}  {address}")
        else:
            print(f"  {device.name:22s} (not in range)")
    print("stock Xiaomi nearby (flashed only if in your Mi Home):")
    for result in sorted(found.values(), key=lambda result: -result.rssi):
        if result.advertises_mi:
            print(f"  {result.name:22s} rssi={result.rssi:4d}  {result.address}  mac={result.mac or '?'}")


async def command_info(args: argparse.Namespace) -> None:
    client = await connect(args.address)
    try:
        information = await read_device_information(client, getattr(client, "name", None))
        print(json.dumps(asdict(information), indent=JSON_INDENT))
        if information.runs_pvvx:
            print(json.dumps(asdict(await read_config(client)), indent=JSON_INDENT))
    finally:
        await disconnect_quietly(client)


async def command_flash(args: argparse.Namespace) -> None:
    outcome = await flash_thermometer(args.address, Path(args.firmware), args.token)
    if outcome == FlashOutcome.FLASHED:
        log(f"waiting {AFTER_FLASH_REBOOT_SECONDS:.0f}s for reboot...")
        await asyncio.sleep(AFTER_FLASH_REBOOT_SECONDS)
        for address, result in (await scan_for_thermometers(AFTER_FLASH_SCAN_SECONDS)).items():
            if result.name.startswith("ATC_") or address == args.address:
                log(f"  seen after flash: {address} {result.name} rssi={result.rssi}")


async def command_batch(args: argparse.Namespace) -> None:
    await provision_new_thermometers(
        ProvisioningRequest(
            scan_seconds=args.timeout,
            firmware=Path(args.firmware),
            name_prefix=args.name_prefix,
            keep_name=args.keep_name,
            allow_unknown_hardware=args.force_hw,
        )
    )


async def command_config(args: argparse.Namespace) -> None:
    if not is_owned(args.address):
        raise SystemExit("not one of my devices")

    async def configure(client: BleakClient, target: Target) -> str:
        desired = DesiredSettings(
            adv_type=args.adv_type,
            adv_interval_ms=args.adv_interval_ms,
            measure_interval=args.measure_interval,
            comfort=args.comfort,
            fahrenheit=args.fahrenheit,
            show_battery=args.show_battery,
            encrypted=args.encrypted,
            smiley=args.smiley,
        )
        config = await apply_settings(client, desired)
        record_event(EVENT_CONFIG, address=target.address, cfg=config.summary())
        return "ok"

    await run_on_each([Target(args.address, args.address, 0)], configure)


async def command_config_all(args: argparse.Namespace) -> None:
    async def configure(client: BleakClient, target: Target) -> str:
        config = await apply_settings(client, desired_settings_for(target.name))
        record_event(EVENT_CONFIG, address=target.address, name=target.name, cfg=config.summary())
        return f"ok ({config.advertising_format_key}, {config.advertising_interval_ms:.0f} ms)"

    await run_on_each(await find_targets(args.timeout, args.only, args.skip), configure)


async def command_identify(args: argparse.Namespace) -> None:
    targets = await find_targets(args.timeout, args.only, args.skip)
    shown: dict[str, dict[str, str]] = {}

    async def show(client: BleakClient, target: Target) -> str:
        hardware_id = (await read_config(client)).hardware_id
        if args.clear:
            await clear_number(client, hardware_id)
            return "cleared"
        number = len(shown) + 1
        await show_number(client, number, SHOW_UNTIL_CLEARED, hardware_id)
        shown[str(number)] = {"address": target.address, "name": target.name}
        log(f"  showing {number} until cleared")
        return f"shows {number}"

    await run_on_each(targets, show)
    if args.clear:
        return
    IDENTIFY_MAPPING_FILE.parent.mkdir(exist_ok=True)
    IDENTIFY_MAPPING_FILE.write_text(json.dumps(shown, indent=JSON_INDENT, ensure_ascii=False))
    print("\nNUMBERS ON DISPLAYS:")
    for number, entry in shown.items():
        print(f"  {number} = {entry['name']}")


def resolve_identify_number(key: str) -> tuple[str, str]:
    mapping: dict[str, dict[str, str]] = (
        json.loads(IDENTIFY_MAPPING_FILE.read_text()) if IDENTIFY_MAPPING_FILE.exists() else {}
    )
    if key in mapping:
        return mapping[key]["address"], mapping[key]["name"]
    return key, key


async def command_name(args: argparse.Namespace) -> None:
    """name 1="Temp Sypialnia" 2="Temp Balkon" (identify numbers, current names or addresses)."""
    assignments: list[tuple[str, str]] = []
    for item in args.assign:
        key, _, new_name = item.partition("=")
        if not is_valid_name(new_name.strip()):
            raise SystemExit(f"bad assignment '{item}' (name 1..18 bytes)")
        assignments.append((key.strip(), new_name.strip()))
    found = await scan_for_thermometers(args.timeout)
    address_by_name = {result.name: address for address, result in found.items()}
    for key, new_name in assignments:
        address, old_name = resolve_identify_number(key)
        address = address_by_name.get(address, address)
        if not is_owned(address):
            log(f"=== {key}: not one of my devices - skipped")
            continue
        log(f"=== {key} ({old_name}) -> '{new_name}'")

        async def rename(
            client: BleakClient, target: Target, new_name: str = new_name, old_name: str = old_name
        ) -> str:
            reported = await set_name(client, new_name)
            log(f"  name now: {reported or '?'}")
            await clear_number(client, (await read_config(client)).hardware_id)
            record_event(EVENT_NAME, address=target.address, old=old_name, name=new_name)
            remember_name(target.address, new_name)
            return reported or "?"

        await run_on_each([Target(address, old_name, 0)], rename)


async def command_macs(args: argparse.Namespace) -> None:
    async def read(client: BleakClient, target: Target) -> str:
        mac = await read_mac(client)
        if mac is None:
            return "no reply"
        remember_mac(target.address, mac)
        return mac

    await run_on_each(await find_targets(args.timeout, args.only, args.skip), read)


async def command_pin(args: argparse.Namespace) -> None:
    """Random PIN per thermometer (stored in the keyring, never printed) or remove it."""
    owned = load_owned_devices()

    async def set_pin(client: BleakClient, target: Target) -> str:
        mac = owned[target.address].mac if target.address in owned else None
        if not mac:
            return "no MAC known - run macs first"
        new_pin = DISABLED_PIN if args.disable else generate_pin()
        outcome = await change_pin_on_device(client, PinVault(), mac, new_pin)
        record_event(
            EVENT_PIN, address=target.address, name=target.name, outcome=outcome.value, enabled=new_pin != DISABLED_PIN
        )
        return f"PIN {'disabled' if args.disable else 'set (stored in keyring)'}: {outcome.value}"

    await run_on_each(await find_targets(args.timeout, args.only, args.skip), set_pin)


async def command_cloud(args: argparse.Namespace) -> None:
    """Needs no Bluetooth: the QR login and device list talk only to the Xiaomi cloud."""
    await asyncio.to_thread(run_cloud_action, CloudAction(args.action), show_secrets=args.secrets)


async def command_raw(args: argparse.Namespace) -> None:
    """Debug: send hex commands to 0x1F1F of one of my devices and print every notification."""
    if not is_owned(args.address):
        raise SystemExit("not one of my devices")
    client = await connect(args.address)
    try:
        await client.start_notify(PVVX_COMMAND_CHARACTERISTIC, lambda _, data: log(f"  <- {bytes(data).hex()}"))
        for hex_command in args.hex:
            log(f"  -> {hex_command}")
            await write_characteristic(client, PVVX_COMMAND_CHARACTERISTIC, bytes.fromhex(hex_command))
            await asyncio.sleep(args.wait)
    finally:
        await disconnect_quietly(client)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="thermo")
    commands = parser.add_subparsers(dest="command", required=True)
    selection = argparse.ArgumentParser(add_help=False)
    selection.add_argument("--only", help='comma-separated names, e.g. "Sypialnia,Biuro"')
    selection.add_argument("--skip", help="comma-separated names to leave alone")

    commands.add_parser("scan").add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    commands.add_parser("list").add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    commands.add_parser("info").add_argument("address")
    flash = commands.add_parser("flash")
    flash.add_argument("address")
    flash.add_argument("--firmware", default=str(PVVX_FIRMWARE))
    flash.add_argument("--token", help="Mi token (24 hex) from the Xiaomi cloud, needed for stock fw 2.1.1_xxxx")
    batch = commands.add_parser("batch")
    batch.add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    batch.add_argument("--force-hw", action="store_true", help="flash even an unknown hardware revision")
    batch.add_argument("--name-prefix", default=DEFAULT_NAME_PREFIX, help="BLE name = prefix + Mi Home name")
    batch.add_argument("--keep-name", action="store_true", help="do not rename to the Mi Home name")
    batch.add_argument("--firmware", default=str(PVVX_FIRMWARE))
    raw = commands.add_parser("raw")
    raw.add_argument("address")
    raw.add_argument("hex", nargs="+")
    raw.add_argument("--wait", type=float, default=RAW_REPLY_WAIT_SECONDS)
    commands.add_parser("config-all", parents=[selection]).add_argument(
        "--timeout", type=float, default=DEFAULT_SCAN_SECONDS
    )
    commands.add_parser("macs", parents=[selection]).add_argument("--timeout", type=float, default=MAC_SCAN_SECONDS)
    identify = commands.add_parser("identify", parents=[selection])
    identify.add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    identify.add_argument("--clear", action="store_true", help="remove the numbers, back to normal display")
    name = commands.add_parser("name")
    name.add_argument("assign", nargs="+", help='1="Temp Sypialnia" or "ATC_82C972=Temp Balkon"')
    name.add_argument("--timeout", type=float, default=NAME_SCAN_SECONDS)
    cloud = commands.add_parser("cloud", help="Xiaomi cloud: QR login, Mi Home BLE devices, logout")
    cloud.add_argument("action", choices=[action.value for action in CloudAction])
    cloud.add_argument("--secrets", action="store_true", help="print tokens and bindkeys (never on a shared screen)")
    pin = commands.add_parser("pin", parents=[selection])
    pin.add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    pin_mode = pin.add_mutually_exclusive_group(required=True)
    pin_mode.add_argument("--random", action="store_true", help="new random PIN for each thermometer")
    pin_mode.add_argument("--disable", action="store_true", help="remove the PIN (000000)")
    config = commands.add_parser("config")
    config.add_argument("address")
    config.add_argument("--adv-type", choices=list(ADVERTISING_FORMAT_NAMES))
    config.add_argument("--adv-interval-ms", type=float)
    config.add_argument("--measure-interval", type=int, help="multiples of the advertising interval")
    for flag in ("--comfort", "--fahrenheit", "--show-battery", "--encrypted"):
        config.add_argument(flag, type=parse_bool)
    config.add_argument("--smiley", type=int)
    return parser


HANDLERS: dict[str, Handler] = {
    "scan": command_scan,
    "list": command_list,
    "info": command_info,
    "flash": command_flash,
    "batch": command_batch,
    "config": command_config,
    "config-all": command_config_all,
    "identify": command_identify,
    "name": command_name,
    "macs": command_macs,
    "pin": command_pin,
    "raw": command_raw,
    "cloud": command_cloud,
}


def main() -> None:
    args = build_parser().parse_args()
    asyncio.run(HANDLERS[args.command](args))


if __name__ == "__main__":
    main()
