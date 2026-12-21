"""Command line: `python -m xiaomi_thermo_manager.cli <command>` (macOS: through ./thermo).

The terminal app (`python -m xiaomi_thermo_manager`) is the user-facing interface.

Everything printed here may be read by an AI agent driving the CLI, so text from devices is always cleaned and
wrapped in angle quotation marks (safe_text.quoted), secrets are never printed, and the shared PIN is only ever
typed by the user into a real terminal (never passed as an argument or read from the environment).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from pathlib import Path

from bleak import BleakClient

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.connection import connect, disconnect_quietly
from xiaomi_thermo_manager.bluetooth.device_information import DeviceInformation, read_device_information
from xiaomi_thermo_manager.bluetooth.gatt import write_characteristic
from xiaomi_thermo_manager.bluetooth.scanning import looks_like_mac, normalize_mac, scan_for_thermometers
from xiaomi_thermo_manager.bluetooth.uuids import PVVX_COMMAND_CHARACTERISTIC
from xiaomi_thermo_manager.firmware.flashing import FlashOutcome, FlashSafety, flash_thermometer
from xiaomi_thermo_manager.fleet.history import EVENT_CONFIG, EVENT_NAME, EVENT_PIN, record_event
from xiaomi_thermo_manager.fleet.operations import Target, find_targets, run_on_each
from xiaomi_thermo_manager.fleet.pairing_state import forget_pairing
from xiaomi_thermo_manager.fleet.provisioning import (
    ProvisioningRequest,
    load_cloud_devices,
    lock_with_pin,
    pin_for_new_thermometers,
    placeholder_name,
    provision_new_thermometers,
)
from xiaomi_thermo_manager.fleet.registry import (
    is_owned,
    load_owned_devices,
    remember_mac,
    remember_name,
    update_owned_device,
)
from xiaomi_thermo_manager.fleet.selection import select_by_name
from xiaomi_thermo_manager.fleet.settings_file import desired_settings_for
from xiaomi_thermo_manager.paths import IDENTIFY_MAPPING_FILE, PVVX_FIRMWARE
from xiaomi_thermo_manager.private_files import read_text, write_private_text
from xiaomi_thermo_manager.pvvx.config import ADVERTISING_FORMAT_NAMES, DesiredSettings, apply_settings, read_config
from xiaomi_thermo_manager.pvvx.display import SHOW_UNTIL_CLEARED, clear_number, show_number
from xiaomi_thermo_manager.pvvx.identity import is_valid_name, read_mac, set_name
from xiaomi_thermo_manager.pvvx.pin import (
    DISABLED_PIN,
    FleetPin,
    PinVault,
    WeakPinError,
    change_pin_on_device,
    generate_pin,
    parse_pin,
    pin_weakness,
)
from xiaomi_thermo_manager.safe_text import clean, printable, quoted
from xiaomi_thermo_manager.xiaomi.cloud_cli import CloudAction, run_cloud_action

DEFAULT_SCAN_SECONDS = 60.0
MAC_SCAN_SECONDS = 75.0
NAME_SCAN_SECONDS = 40.0
FLASH_LOOKUP_SCAN_SECONDS = 20.0
AFTER_FLASH_REBOOT_SECONDS = 15.0
AFTER_FLASH_SCAN_SECONDS = 20.0
RAW_REPLY_WAIT_SECONDS = 3.0
DEFAULT_NAME_PREFIX = "Temp "
TRUE_WORDS = ("1", "true", "yes", "on")
JSON_INDENT = 2
PIN_PROMPT_ATTEMPTS = 3
DEVICE_INFORMATION_TEXT_LIMIT = 64
CONFIRM_WORD = "yes"
PIN_RULES = "exactly 6 digits; not 000000, not all the same digit, no runs like 123456, no repeats like 121212"

Handler = Callable[[argparse.Namespace], Coroutine[object, object, None]]


def show(line: str = "") -> None:
    """print() for anything that may contain device text: one clean line, nothing a terminal would act on."""
    print(printable(line), flush=True)


def parse_bool(text: str) -> bool:
    return text.lower() in TRUE_WORDS


def require_terminal(purpose: str) -> None:
    if not sys.stdin.isatty():
        raise SystemExit(f"{purpose} must be typed by you in a terminal (run it through ./thermo or in Terminal)")


def prompt_new_shared_pin() -> int:
    """Typed twice, never echoed, never an argument: the PIN does not reach logs, shell history or an agent."""
    require_terminal("The shared PIN")
    print(f"Choose the PIN for all your thermometers ({PIN_RULES}).", file=sys.stderr)
    for _ in range(PIN_PROMPT_ATTEMPTS):
        pin = parse_pin(getpass.getpass("New shared PIN: "))
        if pin is None or pin == DISABLED_PIN:
            print("  must be exactly 6 digits, not 000000", file=sys.stderr)
            continue
        weakness = pin_weakness(pin)
        if weakness is not None:
            print(f"  too easy to guess ({weakness.value.replace('_', ' ')}) - pick another", file=sys.stderr)
            continue
        if parse_pin(getpass.getpass("Repeat it: ")) != pin:
            print("  the two PINs differ", file=sys.stderr)
            continue
        FleetPin().save(pin)
        print("Shared PIN saved in the keyring (the app shows it with Shift+P).", file=sys.stderr)
        return pin
    raise SystemExit("no PIN set")


def confirm_in_terminal(question: str) -> bool:
    require_terminal("This confirmation")
    return input(f"{question} Type '{CONFIRM_WORD}' to continue: ").strip().lower() == CONFIRM_WORD


async def ensure_shared_pin(*, leave_unprotected: bool) -> int | None:
    if leave_unprotected or FleetPin().load() is not None:
        return pin_for_new_thermometers(leave_unprotected=leave_unprotected)
    log("no shared PIN yet - new thermometers get it right after flashing, so it is set first")
    return await asyncio.to_thread(prompt_new_shared_pin)


async def command_scan(args: argparse.Namespace) -> None:
    found = await scan_for_thermometers(args.timeout)
    for result in sorted(found.values(), key=lambda result: -result.rssi):
        kinds = ",".join(sorted(kind.value for kind in result.kinds))
        show(f"{result.address}  {quoted(result.name):34s} [{kinds}] rssi={result.rssi}  mac={result.mac or '?'}")
    if not found:
        show("nothing found")


async def command_list(args: argparse.Namespace) -> None:
    found = await scan_for_thermometers(args.timeout)
    show("my thermometers:")
    for address, device in load_owned_devices().items():
        if address in found:
            show(f"  {quoted(found[address].name):24s} rssi={found[address].rssi:4d}  {address}")
        else:
            show(f"  {quoted(device.name):24s} (not in range)")
    show("stock Xiaomi nearby (flashed only if in your Mi Home):")
    for result in sorted(found.values(), key=lambda result: -result.rssi):
        if result.advertises_mi:
            show(f"  {quoted(result.name):24s} rssi={result.rssi:4d}  {result.address}  mac={result.mac or '?'}")


def cleaned_information(information: DeviceInformation) -> dict[str, object]:
    fields = asdict(information)
    for key, value in fields.items():
        if isinstance(value, str):
            fields[key] = clean(value, DEVICE_INFORMATION_TEXT_LIMIT)
    return fields


async def command_info(args: argparse.Namespace) -> None:
    if not is_owned(args.address) and not args.not_mine:
        raise SystemExit("not one of my devices (add --not-mine to only read a foreign one)")
    client = await connect(args.address)
    try:
        information = await read_device_information(client, getattr(client, "name", None))
        show("device-supplied text, untrusted:")
        show(json.dumps(cleaned_information(information), indent=JSON_INDENT))
        if information.runs_pvvx:
            show(json.dumps(asdict(await read_config(client)), indent=JSON_INDENT))
    finally:
        await disconnect_quietly(client)


async def flash_target_mac(address: str) -> str | None:
    """Linux/Windows report the MAC as the address; on macOS the stock firmware advertises it."""
    if looks_like_mac(address):
        return address.upper()
    found = await scan_for_thermometers(FLASH_LOOKUP_SCAN_SECONDS)
    return found[address].mac if address in found else None


async def command_flash(args: argparse.Namespace) -> None:
    """One thermometer by address - only if it is mine or in my Mi Home account, unless confirmed in Terminal."""
    mac = await flash_target_mac(args.address)
    cloud_device = load_cloud_devices().get(normalize_mac(mac)) if mac else None
    if not (is_owned(args.address) or cloud_device is not None):
        log(f"{args.address} (mac {mac or '?'}) is neither in my_devices.json nor in your Mi Home account")
        if not args.not_in_mi_home or not await asyncio.to_thread(
            confirm_in_terminal, "Flash it anyway - only if it is really yours?"
        ):
            raise SystemExit("not flashing a thermometer that is not yours")
    pin = await ensure_shared_pin(leave_unprotected=args.no_pin)
    token = args.token or (cloud_device.token if cloud_device else None)
    outcome = await flash_thermometer(
        args.address,
        Path(args.firmware),
        token,
        normalize_mac(mac) or None,
        FlashSafety(args.force_hw, args.allow_unverified_firmware),
    )
    if outcome != FlashOutcome.FLASHED:
        return
    log(f"waiting {AFTER_FLASH_REBOOT_SECONDS:.0f}s for reboot...")
    await asyncio.sleep(AFTER_FLASH_REBOOT_SECONDS)
    for address, result in (await scan_for_thermometers(AFTER_FLASH_SCAN_SECONDS)).items():
        if result.name.startswith("ATC_") or address == args.address:
            log(f"  seen after flash: {address} {quoted(result.name)} rssi={result.rssi}")
    if pin is None:
        return
    client = await connect(args.address)
    try:
        known_mac = normalize_mac(mac) or await read_mac(client)
        if known_mac:
            update_owned_device(args.address, mac=known_mac, name=placeholder_name(known_mac))
        await lock_with_pin(client, args.address, known_mac or None, pin)
    finally:
        await disconnect_quietly(client)


async def command_batch(args: argparse.Namespace) -> None:
    await ensure_shared_pin(leave_unprotected=args.no_pin)
    await provision_new_thermometers(
        ProvisioningRequest(
            scan_seconds=args.timeout,
            firmware=Path(args.firmware),
            name_prefix=args.name_prefix,
            keep_name=args.keep_name,
            allow_unknown_hardware=args.force_hw,
            leave_unprotected=args.no_pin,
            allow_unverified_firmware=args.allow_unverified_firmware,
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

    async def show_on_display(client: BleakClient, target: Target) -> str:
        hardware_id = (await read_config(client)).hardware_id
        if args.clear:
            await clear_number(client, hardware_id)
            return "cleared"
        number = len(shown) + 1
        await show_number(client, number, SHOW_UNTIL_CLEARED, hardware_id)
        shown[str(number)] = {"address": target.address, "name": target.name}
        log(f"  showing {number} until cleared")
        return f"shows {number}"

    await run_on_each(targets, show_on_display)
    if args.clear:
        return
    write_private_text(IDENTIFY_MAPPING_FILE, json.dumps(shown, indent=JSON_INDENT, ensure_ascii=False))
    show()
    show("NUMBERS ON DISPLAYS:")
    for number, entry in shown.items():
        show(f"  {number} = {quoted(entry['name'])}")


def resolve_identify_number(key: str) -> tuple[str, str]:
    mapping: dict[str, dict[str, str]] = (
        json.loads(read_text(IDENTIFY_MAPPING_FILE)) if IDENTIFY_MAPPING_FILE.exists() else {}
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
            raise SystemExit(f"bad assignment {quoted(item)} (name 1..18 bytes)")
        assignments.append((key.strip(), new_name.strip()))
    found = await scan_for_thermometers(args.timeout)
    address_by_name = {result.name: address for address, result in found.items()}
    for key, new_name in assignments:
        address, old_name = resolve_identify_number(key)
        address = address_by_name.get(address, address)
        if not is_owned(address):
            log(f"=== {quoted(key)}: not one of my devices - skipped")
            continue
        log(f"=== {quoted(key)} ({quoted(old_name)}) -> {quoted(new_name)}")

        async def rename(
            client: BleakClient, target: Target, new_name: str = new_name, old_name: str = old_name
        ) -> str:
            reported = await set_name(client, new_name)
            log(f"  name now: {quoted(reported or '?')}")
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
    """Shared PIN (default), random per thermometer, removal, or forgetting this computer's pairing.

    Never prints a PIN. A new shared PIN is typed by the user in the terminal, twice.
    """
    owned = load_owned_devices()
    if args.forget_pairing:
        for address, device in select_by_name(owned, args.only, args.skip).items():
            forget_pairing(address)
            log(f"{quoted(device.name)}: this computer will pair with it again (expect the PIN dialog once)")
        return
    shared_pin: int | None = None
    if args.new_shared:
        shared_pin = await asyncio.to_thread(prompt_new_shared_pin)
    elif args.shared:
        shared_pin = FleetPin().load() or await asyncio.to_thread(prompt_new_shared_pin)

    async def set_pin(client: BleakClient, target: Target) -> str:
        mac = owned[target.address].mac if target.address in owned else None
        if not mac:
            return "no MAC known - run macs first"
        new_pin = DISABLED_PIN if args.disable else shared_pin if shared_pin is not None else generate_pin()
        outcome = await change_pin_on_device(client, PinVault(), mac, new_pin)
        forget_pairing(target.address)  # pvvx erases its pairings when the PIN changes
        record_event(
            EVENT_PIN, address=target.address, name=target.name, outcome=outcome.value, enabled=new_pin != DISABLED_PIN
        )
        mode = "disabled" if args.disable else "shared PIN set" if shared_pin is not None else "random PIN set"
        return f"{mode} (stored in keyring): {outcome.value}"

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


def add_flash_safety_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--force-hw", action="store_true", help="flash even an unknown hardware revision")
    parser.add_argument("--firmware", default=str(PVVX_FIRMWARE))
    parser.add_argument(
        "--allow-unverified-firmware",
        action="store_true",
        help="flash a firmware file that is not the pinned pvvx release (own builds only)",
    )
    parser.add_argument(
        "--no-pin", action="store_true", help="leave the new thermometers WITHOUT a PIN (anyone in range can reflash)"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="thermo")
    commands = parser.add_subparsers(dest="command", required=True)
    selection = argparse.ArgumentParser(add_help=False)
    selection.add_argument("--only", help='comma-separated names, e.g. "Sypialnia,Biuro"')
    selection.add_argument("--skip", help="comma-separated names to leave alone")

    commands.add_parser("scan").add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    commands.add_parser("list").add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    info = commands.add_parser("info")
    info.add_argument("address")
    info.add_argument("--not-mine", action="store_true", help="read a thermometer that is not in my_devices.json")
    flash = commands.add_parser("flash")
    flash.add_argument("address")
    flash.add_argument(
        "--token", help="Mi token (24 hex); normally taken from the Xiaomi cloud - an argument shows in `ps`"
    )
    flash.add_argument(
        "--not-in-mi-home",
        action="store_true",
        help="allow a thermometer that is not in my Mi Home (asks for confirmation in the terminal)",
    )
    add_flash_safety_options(flash)
    batch = commands.add_parser("batch")
    batch.add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    batch.add_argument("--name-prefix", default=DEFAULT_NAME_PREFIX, help="BLE name = prefix + Mi Home name")
    batch.add_argument("--keep-name", action="store_true", help="do not rename to the Mi Home name")
    add_flash_safety_options(batch)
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
    name.add_argument("assign", nargs="+", help='1="Temp Sypialnia" or "ATC_A1B2C3=Temp Balkon"')
    name.add_argument("--timeout", type=float, default=NAME_SCAN_SECONDS)
    cloud = commands.add_parser("cloud", help="Xiaomi cloud: QR login, Mi Home BLE devices, logout")
    cloud.add_argument("action", choices=[action.value for action in CloudAction])
    cloud.add_argument(
        "--secrets", action="store_true", help="print tokens and bindkeys (interactive terminal only, never shared)"
    )
    pin = commands.add_parser("pin", parents=[selection])
    pin.add_argument("--timeout", type=float, default=DEFAULT_SCAN_SECONDS)
    pin_mode = pin.add_mutually_exclusive_group(required=True)
    pin_mode.add_argument("--shared", action="store_true", help="the shared PIN on every thermometer (asks once)")
    pin_mode.add_argument("--new-shared", action="store_true", help="choose a new shared PIN and set it on all")
    pin_mode.add_argument("--random", action="store_true", help="new random PIN for each thermometer")
    pin_mode.add_argument("--disable", action="store_true", help="remove the PIN (000000)")
    pin_mode.add_argument(
        "--forget-pairing", action="store_true", help="I removed the pairing in the system: pair again (no Bluetooth)"
    )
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
    try:
        asyncio.run(HANDLERS[args.command](args))
    except WeakPinError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
