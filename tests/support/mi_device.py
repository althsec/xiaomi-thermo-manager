"""Thermometer side of the Xiaomi Mi auth protocol (registration + login), for tests.

It answers exactly the way a stock LYWSD03MMC did in the captured TelinkMiFlasher logs,
so the host code can be driven end to end without hardware.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from tests.support.fake_gatt import Notification

CONTROL_CHARACTERISTIC = "00000010-0000-1000-8000-00805f9b34fb"
DATA_CHARACTERISTIC = "00000019-0000-1000-8000-00805f9b34fb"

LOGIN_INFO_LABEL = b"mible-login-info"
SESSION_KEY_LENGTH = 64
DEVICE_RANDOM = bytes(range(0xA0, 0xB0))
DEVICE_PRIVATE_SCALAR = 0x1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF1234567890ABCDEF
DEVICE_ID_REPLY = "0000020001000000" + "00626c742e332e3132397674657374303030"


def derive(ikm: bytes, salt: bytes | None, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=SESSION_KEY_LENGTH, salt=salt, info=info).derive(ikm)


@dataclass
class MiDeviceSimulator:
    token: bytes
    phase: str = "idle"
    host_random: bytes = b""
    received_did_chunks: int = 0
    private_key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.derive_private_key(DEVICE_PRIVATE_SCALAR, ec.SECP256R1())
    )

    def device_info(self) -> str:
        salt = self.host_random + DEVICE_RANDOM
        salt_reversed = DEVICE_RANDOM + self.host_random
        keys = derive(self.token, salt, LOGIN_INFO_LABEL)
        return hmac.new(keys[0:16], salt_reversed, hashlib.sha256).hexdigest()

    def public_key_hex(self) -> str:
        raw = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return raw.hex()[2:]

    def data(self, hex_text: str) -> Notification:
        return DATA_CHARACTERISTIC, bytes.fromhex(hex_text)

    def control(self, hex_text: str) -> Notification:
        return CONTROL_CHARACTERISTIC, bytes.fromhex(hex_text)

    def __call__(self, uuid: str, payload: bytes) -> list[Notification]:
        text = payload.hex()
        if uuid == CONTROL_CHARACTERISTIC:
            return self.on_control(text)
        if uuid == DATA_CHARACTERISTIC:
            return self.on_data(text)
        return []

    def on_control(self, text: str) -> list[Notification]:
        if text == "a2000000":
            self.phase = "register_requested"
            return [self.data(DEVICE_ID_REPLY)]
        if text == "15000000":
            self.phase = "register_started"
        if text == "24000000":
            self.phase = "login_requested"
        if text == "13000000":
            self.phase = "registered"
            return [self.control("11000000")]
        return []

    def on_data(self, text: str) -> list[Notification]:
        phase = self.phase
        if phase == "register_started" and text == "000000030400":
            self.phase = "host_key_announced"
            return [self.data("00000101")]
        if phase == "host_key_announced" and text.startswith("0400"):
            self.phase = "device_key_sending"
            key = self.public_key_hex()
            return [self.data("000000030400")] + [
                self.data(f"0{index + 1}00" + key[32 * index : 32 * index + 32]) for index in range(4)
            ]
        if phase == "device_key_sending" and text == "000000000200":
            self.phase = "did_expected"
            return [self.data("00000101")]
        if phase == "did_expected" and text.startswith("0200"):
            self.phase = "did_received"
            return [self.data("00000100")]
        if phase == "login_requested" and text == "0000000b0100":
            self.phase = "host_random_expected"
            return [self.data("00000101")]
        if phase == "host_random_expected" and text.startswith("0100"):
            self.host_random = bytes.fromhex(text[4:])
            self.phase = "device_random_offer"
            return [self.data("0000000d0100")]
        if phase == "device_random_offer" and text == "00000101":
            self.phase = "device_random_sent"
            return [self.data("0100" + DEVICE_RANDOM.hex())]
        if phase == "device_random_sent" and text == "00000100":
            self.phase = "device_info_offer"
            return [self.data("0000000c0200")]
        if phase == "device_info_offer" and text == "00000101":
            info = self.device_info()
            self.phase = "device_info_sent"
            return [self.data("0100" + info[0:36]), self.data("0200" + info[36:])]
        if phase == "device_info_sent" and text == "0000000a0200":
            self.phase = "host_info_expected"
            return [self.data("00000101")]
        if phase == "host_info_expected" and text.startswith("0200"):
            self.phase = "logged_in"
            return [self.control("21000000")]
        return []
