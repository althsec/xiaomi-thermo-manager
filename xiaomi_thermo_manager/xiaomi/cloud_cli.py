"""Xiaomi cloud actions of the command line: QR login, list of Mi Home BLE devices, logout."""

from __future__ import annotations

import json
import subprocess
import sys
import webbrowser
from dataclasses import asdict
from enum import Enum

from xiaomi_thermo_manager.xiaomi.cloud import CloudDevice, QrLoginPrompt, XiaomiCloud

MASK = "***"
MACOS = "darwin"


class CloudAction(Enum):
    LOGIN = "login"
    DEVICES = "devices"
    LOGOUT = "logout"


def open_qr(prompt: QrLoginPrompt) -> None:
    print("Scan the QR code with the Mi Home app (Profile -> scanner, top right).")
    print(f"QR: {prompt.image_path}\nor open on the phone: {prompt.login_url}", flush=True)
    if sys.platform == MACOS:
        subprocess.run(["open", str(prompt.image_path)], check=False)
    else:
        webbrowser.open(prompt.image_path.as_uri())


def run_cloud_action(action: CloudAction, *, show_secrets: bool) -> None:
    match action:
        case CloudAction.LOGIN:
            XiaomiCloud().login_with_qr(open_qr)
            print("Logged in, session stored in the keyring.")
        case CloudAction.LOGOUT:
            XiaomiCloud.logout()
            print("Logged out on this computer. Xiaomi cannot revoke the session remotely - if it may have leaked,")
            print("change the Xiaomi account password (that ends every session).")
        case CloudAction.DEVICES:
            if show_secrets and not sys.stdout.isatty():
                # ./thermo, pipes and AI agents capture the output into files: tokens never go there.
                raise SystemExit("--secrets prints tokens and bindkeys only straight to an interactive terminal")
            print_devices(XiaomiCloud().ble_devices(), show_secrets=show_secrets)


def print_devices(devices: list[CloudDevice], *, show_secrets: bool) -> None:
    for device in devices:
        fields = asdict(device)
        if not show_secrets:
            fields["token"] = MASK if device.token else None
            fields["bindkey"] = MASK if device.bindkey else None
        print(json.dumps(fields))
    if not devices:
        print("no BLE devices in Mi Home account")
