"""Xiaomi "Mi" BLE authentication, ported from pvvx TelinkMiFlasher (miAuthorization / sendRegister / sendLogin).

Two characteristics carry the protocol:
  * control (0x0010): one 4-byte opcode per step ("start login", "login ok", ...)
  * data (0x0019): framed transfers. A sender first announces "N frames of type T"
    (00 00 00 TT NN 00), the receiver answers "ready" (00 00 01 01), the frames follow
    as "<frame number, 16-bit LE> <payload>", and the receiver ends with "received" (00 00 01 00).

Registration ("activation") binds the device to a fresh key pair through ECDH and yields the
token used for every later login. Thermometers with stock firmware 2.1.1_xxxx refuse local
registration; for them the token comes from the Xiaomi cloud and only login is run here.

Login is mutual: the device proves it knows the token before the host sends its own proof. Unlike
TelinkMiFlasher (which only logs a mismatch on one path), a device that fails its proof ends the login on
both paths - it is not the thermometer from the user's Mi Home account, or the token is wrong.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets
import string
from collections.abc import Callable
from enum import Enum, IntEnum

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from xiaomi_thermo_manager.activity_log import log
from xiaomi_thermo_manager.bluetooth.gatt import GattClient, write_characteristic
from xiaomi_thermo_manager.bluetooth.uuids import MI_AUTH_CONTROL_CHARACTERISTIC, MI_AUTH_DATA_CHARACTERISTIC

# --- control characteristic opcodes (hex) -------------------------------------------
REQUEST_REGISTRATION = "a2000000"
START_KEY_EXCHANGE = "15000000"
CONFIRM_REGISTRATION = "13000000"
REQUEST_LOGIN = "24000000"
REGISTRATION_SUCCEEDED = "11000000"
LOGIN_SUCCEEDED = ("21000000", "e2000000")
AUTH_ERROR_CODES = ("12000000", "14000000", "22000000", "23000000", "e0000000", "e1000000", "e3000000")

# --- data characteristic messages (hex) -----------------------------------------------
RECEIVER_READY = "00000101"
ALL_FRAMES_RECEIVED = "00000100"
COMPACT_TRANSFER_RECEIVED = "00000300"
ANNOUNCE_HOST_RANDOM = "0000000b0100"
ANNOUNCE_PUBLIC_KEY = "000000030400"
ANNOUNCE_ENCRYPTED_DEVICE_ID = "000000000200"
ANNOUNCE_HOST_INFO = "0000000a0200"
ANNOUNCE_HOST_INFO_COMPACT = "0000000a0100"
DEVICE_ANNOUNCES_RANDOM = "0000000d0100"
DEVICE_ANNOUNCES_INFO = "0000000c0200"
DEVICE_SENDS_RANDOM_COMPACT = "0000020d"
DEVICE_SENDS_INFO_COMPACT = "0000020c"
DEVICE_SENDS_ID = "0000020001000000"
DEVICE_NOT_ACTIVATED = "000000000100"
DEVICE_ALREADY_ACTIVATED = "000000000200"
DEVICE_ID_SHORT_FRAME = "010001000000"
DEVICE_TIMED_OUT = "000001050100"
MTU_REQUEST_PREFIX = "000004"
MTU_REQUEST_ACCEPT = "00"
MTU_REQUEST_CONFIRM = "01"
MTU_REPLY_ACCEPT = "00000500"
MTU_REPLY_CONFIRM = "00000501"

FRAME_HEADER_HEX_LENGTH = 4
FIRST_FRAME = "0100"
SECOND_FRAME = "0200"
KEY_FRAME_HEADERS = ("0100", "0200", "0300", "0400")
LAST_KEY_FRAME = "0400"
PUBLIC_KEY_FRAME_COUNT = 4
FRAME_PAYLOAD_HEX_LENGTH = 36
UNCOMPRESSED_POINT_PREFIX = "04"
COMPACT_HEADER_HEX_LENGTH = 8
DEVICE_ID_HEADER_HEX_LENGTH = 16
DEVICE_ID_SKIP_HEX_LENGTH = 8

# --- key derivation ---------------------------------------------------------------------
SETUP_INFO_LABEL = b"mible-setup-info"
LOGIN_INFO_LABEL = b"mible-login-info"
DERIVED_KEY_LENGTH = 64
TOKEN_SLICE = slice(0, 12)
BINDKEY_SLICE = slice(12, 28)
DEVICE_ID_KEY_SLICE = slice(28, 44)
DEVICE_INFO_KEY_SLICE = slice(0, 16)
HOST_INFO_KEY_SLICE = slice(16, 32)
DEVICE_ID_NONCE = bytes.fromhex("101112131415161718191A1B")
DEVICE_ID_ASSOCIATED_DATA = b"devID"
CCM_TAG_LENGTH = 4
HOST_RANDOM_LENGTH = 16

PLACEHOLDER_DEVICE_ID_PREFIX = b"\x00blt.3.129v"
PLACEHOLDER_DEVICE_ID_SUFFIX = b"g00"
PLACEHOLDER_RANDOM_LENGTH = 6
PLACEHOLDER_ALPHABET = string.ascii_letters + string.digits
STEP_PAUSE_SECONDS = 0.25


class DeviceAuthenticationError(RuntimeError):
    pass


class Mode(Enum):
    LOGIN = "login"
    REGISTRATION = "registration"


class RegistrationStep(IntEnum):
    IDLE = 0
    SENDING_HOST_KEY = 1
    EXCHANGING_KEYS = 2
    SENDING_DEVICE_ID = 3


class LoginStep(IntEnum):
    IDLE = 0
    HOST_RANDOM_SENT = 1
    AWAITING_DEVICE_RANDOM = 2
    DEVICE_RANDOM_RECEIVED = 3
    AWAITING_DEVICE_INFO = 4
    DEVICE_INFO_FIRST_HALF = 5
    DEVICE_INFO_RECEIVED = 6
    HOST_INFO_SENT = 7
    COMPACT_RANDOM_RECEIVED = 12
    COMPACT_INFO_RECEIVED = 13
    COMPACT_HOST_INFO_SENT = 14


def derive_keys(secret: bytes, salt: bytes | None, label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=DERIVED_KEY_LENGTH, salt=salt, info=label).derive(secret)


def new_private_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def placeholder_device_id() -> str:
    suffix = "".join(secrets.choice(PLACEHOLDER_ALPHABET) for _ in range(PLACEHOLDER_RANDOM_LENGTH))
    return (PLACEHOLDER_DEVICE_ID_PREFIX + suffix.encode() + PLACEHOLDER_DEVICE_ID_SUFFIX).hex()


class MiAuthSession:
    """Drives registration and/or login against one connected device."""

    def __init__(
        self,
        client: GattClient,
        token: bytes | None = None,
        random_bytes: Callable[[int], bytes] = os.urandom,
        create_private_key: Callable[[], ec.EllipticCurvePrivateKey] = new_private_key,
    ) -> None:
        self.client = client
        self.token = token
        self.bindkey: bytes | None = None
        self.random_bytes = random_bytes
        self.create_private_key = create_private_key
        self.mode = Mode.LOGIN
        self.step: int = LoginStep.IDLE
        self.is_activated = False
        self.device_id = placeholder_device_id()
        self.known_device_id = ""
        self.device_public_key = ""
        self.encrypted_device_id = ""
        self.host_random = ""
        self.device_random = ""
        self.received_device_info = ""
        self.expected_device_info = ""
        self.host_info = ""
        self.private_key: ec.EllipticCurvePrivateKey | None = None
        self.host_public_key = ""
        loop = asyncio.get_running_loop()
        self.finished: asyncio.Future[bool] = loop.create_future()
        self.registered: asyncio.Future[bool] = loop.create_future()
        self.incoming: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self.worker: asyncio.Task[None] | None = None

    async def send_control(self, opcode: str) -> None:
        await write_characteristic(self.client, MI_AUTH_CONTROL_CHARACTERISTIC, bytes.fromhex(opcode))

    async def send_data(self, message: str) -> None:
        await write_characteristic(self.client, MI_AUTH_DATA_CHARACTERISTIC, bytes.fromhex(message))

    async def start(self) -> None:
        for uuid in (MI_AUTH_CONTROL_CHARACTERISTIC, MI_AUTH_DATA_CHARACTERISTIC):
            characteristic = self.client.services.get_characteristic(uuid)
            log(f"  {uuid[4:8]} props={characteristic.properties if characteristic else None}")
        await self.client.start_notify(
            MI_AUTH_CONTROL_CHARACTERISTIC,
            lambda _, data: self.incoming.put_nowait((MI_AUTH_CONTROL_CHARACTERISTIC, bytes(data).hex())),
        )
        await self.client.start_notify(
            MI_AUTH_DATA_CHARACTERISTIC,
            lambda _, data: self.incoming.put_nowait((MI_AUTH_DATA_CHARACTERISTIC, bytes(data).hex())),
        )
        self.worker = asyncio.create_task(self.process_incoming())

    async def stop(self) -> None:
        if self.worker is not None:
            self.worker.cancel()

    async def process_incoming(self) -> None:
        while True:
            source, message = await self.incoming.get()
            try:
                if source == MI_AUTH_CONTROL_CHARACTERISTIC:
                    await self.on_control(message)
                elif self.mode == Mode.REGISTRATION:
                    await self.on_registration_data(message)
                else:
                    await self.on_login_data(message)
            except Exception as error:
                if not self.finished.done():
                    self.finished.set_exception(error)

    # --- entry points -------------------------------------------------------------------
    async def register(self) -> None:
        self.step = RegistrationStep.IDLE
        self.mode = Mode.REGISTRATION
        self.create_host_key()
        await self.send_control(REQUEST_REGISTRATION)

    async def login(self) -> None:
        self.host_random = self.random_bytes(HOST_RANDOM_LENGTH).hex()
        self.step = LoginStep.IDLE
        self.mode = Mode.LOGIN
        await self.send_control(REQUEST_LOGIN)
        await self.send_data(ANNOUNCE_HOST_RANDOM)

    # --- control channel ------------------------------------------------------------------
    async def on_control(self, opcode: str) -> None:
        log(f"  enc10 <- {opcode}")
        if opcode == REGISTRATION_SUCCEEDED:
            log("  Registration successful")
            if not self.registered.done():
                self.registered.set_result(True)
            await self.login()
        elif opcode in LOGIN_SUCCEEDED:
            log("  Login OK")
            if not self.finished.done():
                self.finished.set_result(True)
        elif opcode in AUTH_ERROR_CODES:
            if not self.finished.done():
                self.finished.set_exception(RuntimeError(f"Mi auth error code {opcode}"))

    # --- data channel shared by both modes -------------------------------------------------
    async def answer_mtu_request(self, message: str) -> bool:
        if not message.startswith(MTU_REQUEST_PREFIX):
            return False
        request = message[len(MTU_REQUEST_PREFIX) : len(MTU_REQUEST_PREFIX) + 2]
        rest = message[len(MTU_REQUEST_PREFIX) + 2 :]
        if request == MTU_REQUEST_ACCEPT:
            await self.send_data(MTU_REPLY_ACCEPT + rest)
        elif request == MTU_REQUEST_CONFIRM:
            await self.send_data(MTU_REPLY_CONFIRM + rest)
            await asyncio.sleep(STEP_PAUSE_SECONDS)
            await self.login()
        return True

    # --- registration -------------------------------------------------------------------------
    def create_host_key(self) -> None:
        self.private_key = self.create_private_key()
        raw = self.private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.host_public_key = raw.hex()

    async def begin_key_exchange(self) -> None:
        await self.send_control(START_KEY_EXCHANGE)
        self.mode = Mode.REGISTRATION
        self.step = RegistrationStep.SENDING_HOST_KEY
        self.create_host_key()
        await self.send_data(ANNOUNCE_PUBLIC_KEY)

    async def acknowledge_and_begin_key_exchange(self) -> None:
        await self.send_data(ALL_FRAMES_RECEIVED)
        await asyncio.sleep(STEP_PAUSE_SECONDS)
        await self.begin_key_exchange()

    async def on_registration_data(self, message: str) -> None:
        if await self.answer_mtu_request(message) or await self.on_device_identity(message):
            return
        header = message[:FRAME_HEADER_HEX_LENGTH]
        match self.step:
            case RegistrationStep.IDLE if self.is_activated and header == FIRST_FRAME:
                self.known_device_id = message[FRAME_HEADER_HEX_LENGTH:]
            case RegistrationStep.IDLE if self.is_activated and header == SECOND_FRAME:
                self.known_device_id += message[FRAME_HEADER_HEX_LENGTH:]
                self.device_id = self.known_device_id[DEVICE_ID_SKIP_HEX_LENGTH:]
                await self.acknowledge_and_begin_key_exchange()
            case RegistrationStep.SENDING_HOST_KEY if message == RECEIVER_READY:
                self.step = RegistrationStep.EXCHANGING_KEYS
                await self.send_host_public_key()
            case RegistrationStep.EXCHANGING_KEYS if header in KEY_FRAME_HEADERS:
                await self.receive_device_key_frame(header, message[FRAME_HEADER_HEX_LENGTH:])
            case RegistrationStep.EXCHANGING_KEYS if message == RECEIVER_READY:
                self.step = RegistrationStep.SENDING_DEVICE_ID
                await self.send_data(FIRST_FRAME + self.encrypted_device_id[0:FRAME_PAYLOAD_HEX_LENGTH])
                await self.send_data(
                    SECOND_FRAME + self.encrypted_device_id[FRAME_PAYLOAD_HEX_LENGTH : 2 * FRAME_PAYLOAD_HEX_LENGTH]
                )
            case RegistrationStep.SENDING_DEVICE_ID if message == ALL_FRAMES_RECEIVED:
                self.step = RegistrationStep.IDLE
                await self.send_control(CONFIRM_REGISTRATION)
            case _:
                await self.on_registration_message_in_any_step(message)

    async def on_device_identity(self, message: str) -> bool:
        """Device id and activation state; these come before any step-specific frame is looked at."""
        if message.startswith(DEVICE_SENDS_ID):
            self.device_id = message[DEVICE_ID_HEADER_HEX_LENGTH:]
            await self.acknowledge_and_begin_key_exchange()
        elif message in (DEVICE_NOT_ACTIVATED, DEVICE_ALREADY_ACTIVATED):
            self.is_activated = message == DEVICE_ALREADY_ACTIVATED
            await self.send_data(RECEIVER_READY)
        else:
            return False
        return True

    async def on_registration_message_in_any_step(self, message: str) -> None:
        # Checked after the step-specific frames: the short device-id frame starts like FIRST_FRAME.
        if message == DEVICE_ID_SHORT_FRAME:
            await self.acknowledge_and_begin_key_exchange()
        elif message == ANNOUNCE_PUBLIC_KEY:
            await self.send_data(RECEIVER_READY)
        elif message == DEVICE_TIMED_OUT:
            log("  device timeout during registration")

    async def send_host_public_key(self) -> None:
        key_without_prefix = self.host_public_key[len(UNCOMPRESSED_POINT_PREFIX) :]
        for index in range(PUBLIC_KEY_FRAME_COUNT):
            chunk = key_without_prefix[FRAME_PAYLOAD_HEX_LENGTH * index : FRAME_PAYLOAD_HEX_LENGTH * (index + 1)]
            await self.send_data(KEY_FRAME_HEADERS[index] + chunk)

    async def receive_device_key_frame(self, header: str, payload: str) -> None:
        if header == FIRST_FRAME:
            self.device_public_key = UNCOMPRESSED_POINT_PREFIX + payload
        else:
            self.device_public_key += payload
        if header == LAST_KEY_FRAME:
            await self.send_data(ALL_FRAMES_RECEIVED)
            self.derive_registration_keys()
            await self.send_data(ANNOUNCE_ENCRYPTED_DEVICE_ID)

    def derive_registration_keys(self) -> None:
        if self.private_key is None:
            raise RuntimeError("host key missing")
        device_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(self.device_public_key))
        shared_secret = self.private_key.exchange(ec.ECDH(), device_key)
        keys = derive_keys(shared_secret, None, SETUP_INFO_LABEL)
        self.token, self.bindkey = keys[TOKEN_SLICE], keys[BINDKEY_SLICE]
        cipher = AESCCM(keys[DEVICE_ID_KEY_SLICE], tag_length=CCM_TAG_LENGTH)
        encrypted = cipher.encrypt(DEVICE_ID_NONCE, bytes.fromhex(self.device_id), DEVICE_ID_ASSOCIATED_DATA)
        self.encrypted_device_id = encrypted.hex()
        log("  registration keys derived (token and bindkey kept in memory only)")

    # --- login ----------------------------------------------------------------------------
    def derive_login_proofs(self) -> None:
        if self.token is None:
            raise RuntimeError("no token for login")
        salt = bytes.fromhex(self.host_random + self.device_random)
        reversed_salt = bytes.fromhex(self.device_random + self.host_random)
        keys = derive_keys(self.token, salt, LOGIN_INFO_LABEL)
        self.expected_device_info = hmac.new(keys[DEVICE_INFO_KEY_SLICE], reversed_salt, hashlib.sha256).hexdigest()
        self.host_info = hmac.new(keys[HOST_INFO_KEY_SLICE], salt, hashlib.sha256).hexdigest()

    def device_proof_is_valid(self) -> bool:
        return hmac.compare_digest(self.expected_device_info, self.received_device_info)

    async def reject_device(self) -> None:
        """Stop before sending the host's proof: never continue with a device that failed its own."""
        log("  the device failed the Mi login check (wrong token, or not the thermometer from your Mi Home) - stopping")
        self.step = LoginStep.IDLE
        await self.send_data(ALL_FRAMES_RECEIVED)
        if not self.finished.done():
            self.finished.set_exception(
                DeviceAuthenticationError("device could not prove it knows the Mi token - not flashing it")
            )

    async def on_login_data(self, message: str) -> None:
        """Older firmware sends its random and info in two frames each; newer firmware in one compact frame."""
        if await self.answer_mtu_request(message):
            return
        header = message[:FRAME_HEADER_HEX_LENGTH]
        payload = message[FRAME_HEADER_HEX_LENGTH:]
        match self.step:
            case LoginStep.IDLE if message == RECEIVER_READY:
                self.step = LoginStep.HOST_RANDOM_SENT
                await self.send_data(FIRST_FRAME + self.host_random)
            case LoginStep.HOST_RANDOM_SENT if message == DEVICE_ANNOUNCES_RANDOM:
                self.step = LoginStep.AWAITING_DEVICE_RANDOM
                await self.send_data(RECEIVER_READY)
            case LoginStep.AWAITING_DEVICE_RANDOM if header == FIRST_FRAME:
                self.step = LoginStep.DEVICE_RANDOM_RECEIVED
                self.device_random = payload
                self.derive_login_proofs()
                await self.send_data(ALL_FRAMES_RECEIVED)
            case LoginStep.DEVICE_RANDOM_RECEIVED if message == DEVICE_ANNOUNCES_INFO:
                self.step = LoginStep.AWAITING_DEVICE_INFO
                await self.send_data(RECEIVER_READY)
            case LoginStep.AWAITING_DEVICE_INFO if header == FIRST_FRAME:
                self.step = LoginStep.DEVICE_INFO_FIRST_HALF
                self.received_device_info = payload
            case LoginStep.DEVICE_INFO_FIRST_HALF if header == SECOND_FRAME:
                self.step = LoginStep.DEVICE_INFO_RECEIVED
                self.received_device_info += payload
                if not self.device_proof_is_valid():
                    await self.reject_device()
                    return
                await self.send_data(ALL_FRAMES_RECEIVED)
                await self.send_data(ANNOUNCE_HOST_INFO)
            case LoginStep.DEVICE_INFO_RECEIVED if message == RECEIVER_READY:
                self.step = LoginStep.HOST_INFO_SENT
                await self.send_data(FIRST_FRAME + self.host_info[0:FRAME_PAYLOAD_HEX_LENGTH])
                await self.send_data(
                    SECOND_FRAME + self.host_info[FRAME_PAYLOAD_HEX_LENGTH : 2 * FRAME_PAYLOAD_HEX_LENGTH]
                )
            case _:
                await self.on_compact_login_data(message)

    async def on_compact_login_data(self, message: str) -> None:
        match self.step:
            case LoginStep.HOST_RANDOM_SENT if message.startswith(DEVICE_SENDS_RANDOM_COMPACT):
                self.step = LoginStep.COMPACT_RANDOM_RECEIVED
                self.device_random = message[COMPACT_HEADER_HEX_LENGTH:]
                self.derive_login_proofs()
                await self.send_data(COMPACT_TRANSFER_RECEIVED)
            case LoginStep.COMPACT_RANDOM_RECEIVED if message.startswith(DEVICE_SENDS_INFO_COMPACT):
                await self.receive_compact_device_info(message[COMPACT_HEADER_HEX_LENGTH:])
            case LoginStep.COMPACT_INFO_RECEIVED if message == RECEIVER_READY:
                self.step = LoginStep.COMPACT_HOST_INFO_SENT
                await self.send_data(FIRST_FRAME + self.host_info)
            case LoginStep.COMPACT_HOST_INFO_SENT if message == ALL_FRAMES_RECEIVED:
                self.step = LoginStep.IDLE

    async def receive_compact_device_info(self, device_info: str) -> None:
        self.step = LoginStep.COMPACT_INFO_RECEIVED
        self.received_device_info = device_info
        await self.send_data(COMPACT_TRANSFER_RECEIVED)
        if self.device_proof_is_valid():
            await self.send_data(ANNOUNCE_HOST_INFO_COMPACT)
        else:
            await self.reject_device()
