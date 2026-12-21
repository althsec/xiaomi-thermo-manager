"""Minimal Xiaomi cloud client: QR login once, then the BLE tokens of the user's devices on demand.

Based on PiotrMachowski/Xiaomi-cloud-tokens-extractor (MIT, (c) Piotr Machowski).

What is stored: only the session (passToken, never the account password), in the OS keyring. It is as good as
the Mi Home account itself, so it never goes to disk or to a log. Device tokens and bindkeys are fetched on
demand and kept in memory only. Logging out deletes the local session; Xiaomi offers no API to revoke it, so
after a suspected leak change the Xiaomi password (that invalidates every session).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import string
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import requests

from xiaomi_thermo_manager.paths import LEGACY_CLOUD_DEVICE_CACHE, LEGACY_SECRETS_DIR
from xiaomi_thermo_manager.private_files import PRIVATE_FILE_MODE
from xiaomi_thermo_manager.secret_store import SERVICE_PREFIX, delete_secret, read_secret, write_secret

KEYRING_SERVICE = SERVICE_PREFIX
KEYRING_SESSION_ENTRY = "xiaomi-session"
REGIONS = ["de", "cn", "us", "ru", "tw", "sg", "in", "i2"]
CHINA_REGION = "cn"

QR_LOGIN_URL = "https://account.xiaomi.com/longPolling/loginUrl"
SERVICE_LOGIN_URL = "https://account.xiaomi.com/pass/serviceLogin?sid=xiaomiio&_json=true"
STS_CALLBACK_URL = "https://sts.api.io.mi.com/sts"
API_URL_TEMPLATE = "https://{prefix}api.io.mi.com/app"
JSON_PREFIX = "&&&START&&&"
SERVICE_ID = "xiaomiio"
LOCALE = "en_GB"
QR_IMAGE_SIZE = "480"
QR_IMAGE_FILE_NAME = "xiaomi_login_qr.png"
QR_POLL_TIMEOUT_SECONDS = 10
QR_RETRY_PAUSE_SECONDS = 2.0
QR_LOGIN_TIMEOUT_SECONDS = 300
QR_TEMP_DIRECTORY_PREFIX = "xiaomi-login-"
# (connect, read) for every request: a stalled Xiaomi server must not hang the app forever.
HTTP_TIMEOUT_SECONDS = (10, 30)
ACCOUNT_SDK_VERSION = "accountsdk-18.8.15"
APP_CHANNEL = "MI_APP_STORE"
USER_AGENT_SUFFIX = " APP/com.xiaomi.mihome APPV/10.5.201"
USER_AGENT_LOWER_LENGTH = 18
USER_AGENT_UPPER_LENGTH = 13
USER_AGENT_UPPER_ALPHABET = "ABCDE"
DEVICE_ID_LENGTH = 6
HTTP_OK = 200
MILLISECONDS = 1000
NONCE_MINUTE_MS = 60_000
NONCE_RANDOM_BYTES = 8
NONCE_MINUTES_BYTES = 4
RC4_DROPPED_KEYSTREAM_BYTES = 1024
RC4_STATE_SIZE = 256
BYTE_MASK = 0xFF
URL_PATH_SPLIT = "com"
APP_PATH_PREFIX = "/app/"
BLE_DEVICE_ID_MARKER = "blt"
HOME_LIST_LIMIT = 300
DEVICE_LIST_LIMIT = 200
HOME_ROOM_API_VERSION = 7
PARENT_DEVICE_ID = 1

ENDPOINT_HOMES = "/v2/homeroom/gethome"
ENDPOINT_SHARED_HOMES = "/v2/user/get_device_cnt"
ENDPOINT_HOME_DEVICES = "/v2/home/home_device_list"
ENDPOINT_BEACON_KEY = "/v2/device/blt_get_beaconkey"


class CloudSessionError(RuntimeError):
    pass


@dataclass(frozen=True)
class CloudDevice:
    server: str
    name: str | None
    model: str | None
    did: str | None
    mac: str
    token: str | None
    bindkey: str | None


@dataclass(frozen=True)
class QrLoginPrompt:
    image_path: Path
    login_url: str


def parse_json(text: str) -> dict[str, object]:
    return cast(dict[str, object], json.loads(text.replace(JSON_PREFIX, "")))


def rc4_drop1024(key: bytes, data: bytes) -> bytes:
    """RC4 with the first 1024 keystream bytes discarded, as the Mi Home app does."""
    state = list(range(RC4_STATE_SIZE))
    j = 0
    for i in range(RC4_STATE_SIZE):
        j = (j + state[i] + key[i % len(key)]) & BYTE_MASK
        state[i], state[j] = state[j], state[i]
    i = j = 0
    output = bytearray()
    for position in range(RC4_DROPPED_KEYSTREAM_BYTES + len(data)):
        i = (i + 1) & BYTE_MASK
        j = (j + state[i]) & BYTE_MASK
        state[i], state[j] = state[j], state[i]
        if position >= RC4_DROPPED_KEYSTREAM_BYTES:
            output.append(data[position - RC4_DROPPED_KEYSTREAM_BYTES] ^ state[(state[i] + state[j]) & BYTE_MASK])
    return bytes(output)


def signed_nonce(ssecurity: str, nonce: str) -> str:
    digest = hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest()
    return base64.b64encode(digest).decode()


def request_signature(url: str, method: str, nonce_signature: str, params: dict[str, str]) -> str:
    parts = [method.upper(), url.split(URL_PATH_SPLIT)[1].replace(APP_PATH_PREFIX, "/")]
    parts += [f"{name}={value}" for name, value in params.items()]
    parts.append(nonce_signature)
    return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()


def make_nonce(random_bytes: bytes, now_ms: int) -> str:
    return base64.b64encode(random_bytes + (now_ms // NONCE_MINUTE_MS).to_bytes(NONCE_MINUTES_BYTES, "big")).decode()


def encrypt_request(url: str, payload: dict[str, object], ssecurity: str, nonce: str) -> tuple[dict[str, str], bytes]:
    """Returns the form parameters and the RC4 key needed to decrypt the answer."""
    nonce_signature = signed_nonce(ssecurity, nonce)
    key = base64.b64decode(nonce_signature)
    params = {"data": json.dumps(payload)}
    params["rc4_hash__"] = request_signature(url, "POST", nonce_signature, params)
    params = {name: base64.b64encode(rc4_drop1024(key, value.encode())).decode() for name, value in params.items()}
    params["signature"] = request_signature(url, "POST", nonce_signature, params)
    params["ssecurity"] = ssecurity
    params["_nonce"] = nonce
    return params, key


def api_url(region: str) -> str:
    return API_URL_TEMPLATE.format(prefix="" if region == CHINA_REGION else region + ".")


def random_user_agent() -> str:
    lower = "".join(secrets.choice(string.ascii_lowercase) for _ in range(USER_AGENT_LOWER_LENGTH))
    upper = "".join(secrets.choice(USER_AGENT_UPPER_ALPHABET) for _ in range(USER_AGENT_UPPER_LENGTH))
    return f"{lower}-{upper}{USER_AGENT_SUFFIX}"


def remove_legacy_device_cache() -> None:
    """Older versions left every device token and bindkey in secrets/cloud_devices.json - delete it."""
    with contextlib.suppress(FileNotFoundError):
        LEGACY_CLOUD_DEVICE_CACHE.unlink()
    with contextlib.suppress(OSError):
        LEGACY_SECRETS_DIR.rmdir()  # only if empty


def save_qr_image(content: bytes) -> Path:
    """In a fresh directory only this user can open: another account on the machine cannot swap the QR code
    for its own (which would make the user approve the attacker's login session)."""
    directory = Path(tempfile.mkdtemp(prefix=QR_TEMP_DIRECTORY_PREFIX))
    image_path = directory / QR_IMAGE_FILE_NAME
    descriptor = os.open(image_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE_MODE)
    with os.fdopen(descriptor, "wb") as image:
        image.write(content)
    return image_path


def delete_qr_image(image_path: Path) -> None:
    shutil.rmtree(image_path.parent, ignore_errors=True)


def as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


class XiaomiCloud:
    def __init__(self) -> None:
        self.http = requests.Session()
        self.user_agent = random_user_agent()
        self.session: dict[str, str] = {}
        self.ssecurity: str | None = None
        self.service_token: str | None = None

    # --- session in the keyring ----------------------------------------------------------
    def load_session(self) -> bool:
        stored = read_secret(KEYRING_SERVICE, KEYRING_SESSION_ENTRY)
        if not stored:
            return False
        self.session = cast(dict[str, str], json.loads(stored))
        return True

    def save_session(self) -> None:
        write_secret(KEYRING_SERVICE, KEYRING_SESSION_ENTRY, json.dumps(self.session))

    @staticmethod
    def logout() -> None:
        """Deletes the local session only - see the module docstring about revoking it."""
        delete_secret(KEYRING_SERVICE, KEYRING_SESSION_ENTRY)

    # --- QR login ---------------------------------------------------------------------------------
    def login_with_qr(
        self, show_qr: Callable[[QrLoginPrompt], None], timeout_seconds: int = QR_LOGIN_TIMEOUT_SECONDS
    ) -> None:
        start = self.http.get(
            QR_LOGIN_URL,
            timeout=HTTP_TIMEOUT_SECONDS,
            params={
                "_qrsize": QR_IMAGE_SIZE,
                "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
                "callback": STS_CALLBACK_URL,
                "_hasLogo": "false",
                "sid": SERVICE_ID,
                "serviceParam": "",
                "_locale": LOCALE,
                "_dc": str(int(time.time() * MILLISECONDS)),
            },
        )
        login = parse_json(start.text)
        image_path = save_qr_image(self.http.get(str(login["qr"]), timeout=HTTP_TIMEOUT_SECONDS).content)
        try:
            show_qr(QrLoginPrompt(image_path=image_path, login_url=str(login["loginUrl"])))
            deadline = min(timeout_seconds, int(str(login.get("timeout", timeout_seconds))))
            poll = self.wait_for_qr_scan(str(login["lp"]), deadline)
        finally:
            delete_qr_image(image_path)
        result = parse_json(poll.text)
        self.session = {
            "userId": str(result["userId"]),
            "passToken": str(result["passToken"]),
            "deviceId": "".join(secrets.choice(string.ascii_lowercase) for _ in range(DEVICE_ID_LENGTH)),
        }
        self.ssecurity = str(result["ssecurity"])
        redirect = self.http.get(
            str(result["location"]),
            headers={"content-type": "application/x-www-form-urlencoded"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        self.service_token = redirect.cookies.get("serviceToken")
        if not self.service_token:
            raise CloudSessionError("no serviceToken after QR login")
        self.save_session()

    def wait_for_qr_scan(self, poll_url: str, deadline: int) -> requests.Response:
        """Long polling: the server answers 200 once the QR code was scanned and approved in Mi Home."""
        started_at = time.time()
        while True:
            try:
                poll = self.http.get(poll_url, timeout=QR_POLL_TIMEOUT_SECONDS)
                if poll.status_code == HTTP_OK:
                    return poll
                time.sleep(QR_RETRY_PAUSE_SECONDS)  # an error answer comes back at once - do not hammer the server
            except requests.exceptions.Timeout:
                pass
            if time.time() - started_at > deadline:
                raise TimeoutError("QR login timed out")

    def refresh(self) -> None:
        if not self.session and not self.load_session():
            raise CloudSessionError("not logged in - run the Xiaomi QR login")
        cookies = {
            "userId": self.session["userId"],
            "passToken": self.session["passToken"],
            "deviceId": self.session["deviceId"],
            "sdkVersion": ACCOUNT_SDK_VERSION,
        }
        answer = parse_json(
            self.http.get(
                SERVICE_LOGIN_URL,
                headers={"User-Agent": self.user_agent},
                cookies=cookies,
                timeout=HTTP_TIMEOUT_SECONDS,
            ).text
        )
        if not answer.get("ssecurity") or not answer.get("location"):
            raise CloudSessionError("session expired - run the Xiaomi QR login")
        self.ssecurity = str(answer["ssecurity"])
        new_pass_token = answer.get("passToken")
        if new_pass_token and new_pass_token != self.session["passToken"]:
            self.session["passToken"] = str(new_pass_token)
            self.save_session()
        redirect = self.http.get(
            str(answer["location"]), headers={"User-Agent": self.user_agent}, timeout=HTTP_TIMEOUT_SECONDS
        )
        self.service_token = redirect.cookies.get("serviceToken")
        if not self.service_token:
            raise CloudSessionError("no serviceToken - run the Xiaomi QR login")

    # --- encrypted API ------------------------------------------------------------------------
    def call(self, region: str, path: str, payload: dict[str, object]) -> dict[str, object] | None:
        if self.ssecurity is None or self.service_token is None:
            raise CloudSessionError("not logged in")
        url = api_url(region) + path
        nonce = make_nonce(os.urandom(NONCE_RANDOM_BYTES), int(time.time() * MILLISECONDS))
        params, key = encrypt_request(url, payload, self.ssecurity, nonce)
        cookies = {
            "userId": self.session["userId"],
            "yetAnotherServiceToken": self.service_token,
            "serviceToken": self.service_token,
            "locale": LOCALE,
            "channel": APP_CHANNEL,
        }
        headers = {
            "Accept-Encoding": "identity",
            "User-Agent": self.user_agent,
            "Content-Type": "application/x-www-form-urlencoded",
            "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
            "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4",
        }
        response = self.http.post(url, headers=headers, cookies=cookies, params=params, timeout=HTTP_TIMEOUT_SECONDS)
        if response.status_code != HTTP_OK:
            return None
        return cast(dict[str, object], json.loads(rc4_drop1024(key, base64.b64decode(response.text))))

    def result_of(self, region: str, path: str, payload: dict[str, object]) -> dict[str, object]:
        return as_dict(as_dict(self.call(region, path, payload)).get("result"))

    def home_ids(self, region: str) -> list[tuple[int, int]]:
        homes: list[tuple[int, int]] = []
        own = self.result_of(
            region,
            ENDPOINT_HOMES,
            {
                "fg": True,
                "fetch_share": True,
                "fetch_share_dev": True,
                "limit": HOME_LIST_LIMIT,
                "app_ver": HOME_ROOM_API_VERSION,
            },
        )
        for home in as_list(own.get("homelist")):
            homes.append((int(str(as_dict(home)["id"])), int(self.session["userId"])))
        shared = self.result_of(region, ENDPOINT_SHARED_HOMES, {"fetch_own": True, "fetch_share": True})
        for home in as_list(as_dict(shared.get("share")).get("share_family")):
            fields = as_dict(home)
            homes.append((int(str(fields["home_id"])), int(str(fields["home_owner"]))))
        return homes

    def ble_devices(self, regions: list[str] | None = None) -> list[CloudDevice]:
        """BLE devices of the account with their Mi tokens and bindkeys - returned, never written anywhere."""
        remove_legacy_device_cache()
        self.refresh()
        found: list[CloudDevice] = []
        stored_region = self.session.get("server")
        for region in regions or ([stored_region] if stored_region else REGIONS):
            for home_id, owner in self.home_ids(region):
                listing = self.result_of(
                    region,
                    ENDPOINT_HOME_DEVICES,
                    {
                        "home_owner": owner,
                        "home_id": home_id,
                        "limit": DEVICE_LIST_LIMIT,
                        "get_split_device": True,
                        "support_smart_home": True,
                    },
                )
                for entry in as_list(listing.get("device_info")):
                    device = as_dict(entry)
                    did = str(device.get("did", ""))
                    if BLE_DEVICE_ID_MARKER not in did:
                        continue
                    keys = self.result_of(region, ENDPOINT_BEACON_KEY, {"did": did, "pdid": PARENT_DEVICE_ID})
                    found.append(
                        CloudDevice(
                            server=region,
                            name=optional_text(device.get("name")),
                            model=optional_text(device.get("model")),
                            did=did,
                            mac=str(device.get("mac") or "").upper(),
                            token=optional_text(device.get("token")),
                            bindkey=optional_text(keys.get("beaconkey")),
                        )
                    )
            if found and not stored_region:
                # The account lives in one region: stop here instead of sending the session to all the others.
                self.session["server"] = region
                self.save_session()
                break
        return found


def optional_text(value: object) -> str | None:
    return str(value) if value else None
