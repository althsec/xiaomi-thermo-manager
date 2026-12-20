#!/usr/bin/env python3
"""Flash pvvx custom firmware onto Xiaomi LYWSD03MMC thermometers and configure them.

Python port of the relevant parts of pvvx's TelinkMiFlasher.html:
  * Mi "Do Activation" (local ECDH registration, no Xiaomi account) + login
  * Telink BLE OTA
  * pvvx custom config (0x55 block on characteristic 0x1f1f)

Usage:
  pvvx_tool.py scan
  pvvx_tool.py flash  <address> [--firmware firmware/ATC_v59.bin]
  pvvx_tool.py config <address> [--adv-type bthome2] [--adv-interval-ms 2500] ...
  pvvx_tool.py info   <address>
"""
from __future__ import annotations

import argparse
import asyncio
import binascii
import hashlib
import hmac
import json
import os
import random
import string
import struct
import sys
import time
import zlib
from pathlib import Path

from bleak import BleakClient, BleakScanner
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives import serialization

from pin_code import DISABLED_PIN, PinStatus, PinVault, SetPinOutcome, change_pin, generate_pin

CMD_GET_CONFIG = 0x55

HERE = Path(__file__).resolve().parent
DEFAULT_FW = HERE / "firmware" / "ATC_v59.bin"
LOG_FILE = HERE / "devices.jsonl"

# --- UUIDs -------------------------------------------------------------------
def u16(x: int) -> str:
    return f"0000{x:04x}-0000-1000-8000-00805f9b34fb"

UUID_OTA_SVC = "00010203-0405-0607-0809-0a0b0c0d1912"
UUID_OTA_CHR = "00010203-0405-0607-0809-0a0b0c0d2b12"
UUID_MI_SVC = "ebe0ccb0-7a0a-4b0c-8a1a-6ff2997da3a6"
UUID_MI_SPEED = "ebe0ccd8-7a0a-4b0c-8a1a-6ff2997da3a6"
UUID_FE95 = u16(0xFE95)
UUID_ENC10 = u16(0x0010)
UUID_ENC19 = u16(0x0019)
UUID_CUSTOM_SVC = u16(0x1F10)
UUID_CUSTOM_CHR = u16(0x1F1F)
UUID_DEVINFO = u16(0x180A)
UUID_FW_REV = u16(0x2A26)
UUID_HW_REV = u16(0x2A27)
UUID_SW_REV = u16(0x2A28)

H = binascii.unhexlify
def hx(b: bytes) -> str:
    return binascii.hexlify(b).decode()


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# --- helpers --------------------------------------------------------------------
def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def hkdf(ikm: bytes, salt: bytes | None, info: bytes, length: int = 64) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def check_firmware(data: bytes) -> None:
    if len(data) < 1024:
        raise ValueError("firmware too small")
    if struct.unpack_from("<I", data, 8)[0] != 0x544C4E4B:
        raise ValueError("bad Telink header (no 'KNLT')")
    hsize = struct.unpack_from("<I", data, 0x18)[0]
    if hsize > len(data) or (hsize & 0x0F) != 4:
        raise ValueError("bad size in header")
    calc = zlib.crc32(data[: hsize - 4]) ^ 0xFFFFFFFF  # Telink stores crc32 without final xor
    stored = struct.unpack_from("<I", data, hsize - 4)[0]
    if calc != stored:
        raise ValueError(f"firmware CRC mismatch {calc:08x} != {stored:08x}")
    if len(data) > 0x20000:
        raise ValueError("firmware > 128KB, not supported by stock OTA")


def add_signature(fw: bytes, sign: bytes) -> bytes:
    """Port of getSignFile(): append Xiaomi 2.1.1_0159 signature block to an OTA image."""
    cdata = bytearray(sign)
    cl = cdata[0] | (cdata[1] << 8)
    if cl < 64 or cl > len(cdata):
        raise ValueError("invalid signature file")
    crc = zlib.crc32(bytes(cdata[:cl])) ^ 0xFFFFFFFF  # JS crc32 without final xor
    fwsize = len(fw)
    cdata[0x14:0x18] = struct.pack("<I", fwsize)
    out = bytearray(fw) + b"\x00\x00\x00\x00" + cdata[4:cl]
    if cl < len(cdata):
        x = cdata[cl] | (cdata[cl + 1] << 8)
        cl += 2
        xdata = bytearray(b"\xff" * ((crc ^ x) & 0xFFFF))
        crc = (crc & 0xFFFF0000) | x
        while cl < len(cdata):
            x = cdata[cl] | (cdata[cl + 1] << 8)
            cl += 2
            lx = (crc ^ x) & 0xFFFF
            crc = (crc & 0xFFFF0000) | x
            x = struct.unpack_from("<I", cdata, cl)[0]
            cl += 4
            crc = (crc ^ x) & 0xFFFFFFFF
            xdata[lx:lx + 4] = struct.pack("<I", crc)
            crc = x
        out += xdata
    if len(out) > 0x20000:
        raise ValueError("signed image > 128KB")
    return bytes(out)


def mi_mac(sd: bytes) -> str | None:
    """MAC from Xiaomi FE95 service data (present when frame-control bit 0x10 is set)."""
    if len(sd) >= 11 and (sd[0] & 0x10):
        return ":".join(f"{b:02X}" for b in reversed(sd[5:11]))
    return None


# --- scanning -----------------------------------------------------------------
DEVCACHE: dict = {}


async def scan(timeout: float = 10.0):
    found = {}

    def cb(dev, adv):
        DEVCACHE[dev.address] = dev
        name = adv.local_name or dev.name or ""
        sd = adv.service_data or {}
        kinds = [k for k, u in (("mi", UUID_FE95), ("bthome", u16(0xFCD2)), ("pvvx", u16(0x181A))) if u in sd or u in (adv.service_uuids or [])]
        if name.startswith(("LYWSD03MMC", "ATC_", "MHO-C401", "MJWSD", "LYWSD02")) or kinds:
            mac = mi_mac(sd[UUID_FE95]) if UUID_FE95 in sd else None
            prev_mac = found.get(dev.address, ("", 0, None))[2]
            found[dev.address] = (f"{name} [{','.join(kinds)}]", adv.rssi, mac or prev_mac)

    async with BleakScanner(cb):
        await asyncio.sleep(timeout)
    return found


# --- Mi activation / login state machine ---------------------------------------
class MiAuth:
    """Port of miAuthorization()/sendRegister()/sendLogin() from TelinkMiFlasher."""

    def __init__(self, client: BleakClient):
        self.c = client
        self.mode_activation = 0
        self.state = 0
        self.is_activated = False
        rnd = "".join(random.choice(string.ascii_letters + string.digits) for _ in range(6))
        self.device_new_id = hx(b"\x00" + b"blt.3.129v" + rnd.encode() + b"g00")
        self.device_known_id = ""
        self.device_public_key = ""
        self.token: bytes | None = None
        self.bindkey: bytes | None = None
        self.mi_write_did = ""
        self.rand = ""
        self.rand_recv = ""
        self.info_recv = ""
        self.expected_info = ""
        self.info_send = ""
        self.result: asyncio.Future = asyncio.get_event_loop().create_future()
        self.registered: asyncio.Future = asyncio.get_event_loop().create_future()
        self._q: asyncio.Queue = asyncio.Queue()

    async def w10(self, h: str):
        await gw(self.c, UUID_ENC10, H(h))

    async def w19(self, h: str):
        await gw(self.c, UUID_ENC19, H(h))

    def _gen(self):
        self.priv = ec.generate_private_key(ec.SECP256R1())
        raw = self.priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.own_pub = hx(raw)

    async def start(self):
        for u in (UUID_ENC10, UUID_ENC19):
            ch = self.c.services.get_characteristic(u)
            log(f"  {u[4:8]} props={ch.properties if ch else None}")
        await self.c.start_notify(UUID_ENC10, lambda _, d: self._q.put_nowait(("10", hx(bytes(d)))))
        await self.c.start_notify(UUID_ENC19, lambda _, d: self._q.put_nowait(("19", hx(bytes(d)))))
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self._task.cancel()

    async def _loop(self):
        while True:
            src, v = await self._q.get()
            try:
                if src == "10":
                    await self._on10(v)
                else:
                    await self._on19(v)
            except Exception as e:  # noqa
                if not self.result.done():
                    self.result.set_exception(e)

    async def _on10(self, v: str):
        log(f"  enc10 <- {v}")
        if v == "11000000":
            log("  Registration successful")
            if not self.registered.done():
                self.registered.set_result(True)
            await self.send_login()
        elif v in ("21000000", "e2000000"):
            log("  Login OK")
            if not self.result.done():
                self.result.set_result(True)
        elif v in ("12000000", "14000000", "22000000", "23000000", "e0000000", "e1000000", "e3000000"):
            if not self.result.done():
                self.result.set_exception(RuntimeError(f"Mi auth error code {v}"))

    async def _on19(self, v: str):
        s = self.state
        if v[:6] == "000004":
            if v[6:8] == "00":
                await self.w19("00000500" + v[8:])
            elif v[6:8] == "01":
                await self.w19("00000501" + v[8:])
                await asyncio.sleep(0.25)
                await self.send_login()
            return
        if self.mode_activation == 1:
            if v[:16] == "0000020001000000":
                self.device_new_id = v[16:]
                await self.w19("00000100")
                await asyncio.sleep(0.25)
                await self.start_register()
            elif v == "000000000100":
                self.is_activated = False
                await self.w19("00000101")
            elif v == "000000000200":
                self.is_activated = True
                await self.w19("00000101")
            elif self.is_activated and s == 0 and v[:4] == "0100":
                self.device_known_id = v[4:]
            elif self.is_activated and s == 0 and v[:4] == "0200":
                self.device_known_id += v[4:]
                self.device_new_id = self.device_known_id[8:]
                await self.w19("00000100")
                await asyncio.sleep(0.25)
                await self.start_register()
            elif v == "010001000000":
                await self.w19("00000100")
                await asyncio.sleep(0.25)
                await self.start_register()
            elif s == 1 and v == "00000101":
                self.state = 2
                pk = self.own_pub[2:]
                for i in range(4):
                    await self.w19(f"0{i+1}00" + pk[36 * i: 36 * i + 36])
            elif v == "000000030400":
                await self.w19("00000101")
            elif s == 2 and v[:4] in ("0100", "0200", "0300", "0400"):
                if v[:4] == "0100":
                    self.device_public_key = "04" + v[4:]
                else:
                    self.device_public_key += v[4:]
                if v[:4] == "0400":
                    await self.w19("00000100")
                    self._derive_register()
                    await self.w19("000000000200")
            elif s == 2 and v == "00000101":
                self.state = 3
                await self.w19("0100" + self.mi_write_did[0:36])
                await self.w19("0200" + self.mi_write_did[36:72])
            elif s == 3 and v == "00000100":
                self.state = 0
                await self.w10("13000000")
            elif v == "000001050100":
                log("  device timeout during registration")
        else:  # login
            if s == 0 and v == "00000101":
                self.state = 1
                await self.w19("0100" + self.rand)
            elif s == 1 and v == "0000000d0100":
                self.state = 2
                await self.w19("00000101")
            elif s == 1 and v[:8] == "0000020d":
                self.state = 12
                self.rand_recv = v[8:]
                self._login_gen()
                await self.w19("00000300")
            elif s == 2 and v[:4] == "0100":
                self.state = 3
                self.rand_recv = v[4:]
                self._login_gen()
                await self.w19("00000100")
            elif s == 3 and v == "0000000c0200":
                self.state = 4
                await self.w19("00000101")
            elif s == 12 and v[:8] == "0000020c":
                self.state = 13
                self.info_recv = v[8:]
                await self.w19("00000300")
                if self.expected_info == self.info_recv:
                    await self.w19("0000000a0100")
                else:
                    log("  device info mismatch (wrong token?)")
                    self.state = 0
                    await self.w19("00000100")
            elif s == 4 and v[:4] == "0100":
                self.state = 5
                self.info_recv = v[4:]
            elif s == 5 and v[:4] == "0200":
                self.state = 6
                self.info_recv += v[4:]
                if self.expected_info != self.info_recv:
                    log("  device info mismatch (wrong token?)")
                await self.w19("00000100")
                await self.w19("0000000a0200")
            elif s == 6 and v == "00000101":
                self.state = 7
                await self.w19("0100" + self.info_send[0:36])
                await self.w19("0200" + self.info_send[36:72])
            elif s == 13 and v == "00000101":
                self.state = 14
                await self.w19("0100" + self.info_send)
            elif s == 14 and v == "00000100":
                self.state = 0

    def _derive_register(self):
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), H(self.device_public_key))
        shared = self.priv.exchange(ec.ECDH(), peer)
        dk = hkdf(shared, None, b"mible-setup-info", 64)
        self.token, self.bindkey, bind_a = dk[0:12], dk[12:28], dk[28:44]
        did = AESCCM(bind_a, tag_length=4).encrypt(H("101112131415161718191A1B"), H(self.device_new_id), b"devID")
        self.mi_write_did = hx(did)
        log(f"  token={hx(self.token)} bindkey={hx(self.bindkey)}")

    def _login_gen(self):
        salt = H(self.rand + self.rand_recv)
        salt1 = H(self.rand_recv + self.rand)
        dk = hkdf(self.token, salt, b"mible-login-info", 64)
        self.expected_info = hmac.new(dk[0:16], salt1, hashlib.sha256).hexdigest()
        self.info_send = hmac.new(dk[16:32], salt, hashlib.sha256).hexdigest()

    async def start_register(self):
        await self.w10("15000000")
        self.mode_activation = 1
        self.state = 1
        self._gen()
        await self.w19("000000030400")

    async def register(self):
        self.state = 0
        self.mode_activation = 1
        self._gen()
        await self.w10("a2000000")

    async def send_login(self):
        self.rand = hx(os.urandom(16))
        self.state = 0
        self.mode_activation = 0
        await self.w10("24000000")
        await self.w19("0000000b0100")


# --- device helpers ------------------------------------------------------------
async def gw(client: BleakClient, uuid: str, data: bytes) -> None:
    """Write like Web Bluetooth writeValue(): with response if the characteristic allows it."""
    ch = client.services.get_characteristic(uuid)
    props = ch.properties if ch else []
    await client.write_gatt_char(uuid, data, response=("write" in props))


async def read_str(client: BleakClient, uuid: str) -> str | None:
    try:
        return bytes(await client.read_gatt_char(uuid)).decode(errors="replace").strip("\x00")
    except Exception:
        return None


def has_service(client: BleakClient, uuid: str) -> bool:
    return client.services.get_service(uuid) is not None


async def connect(address: str, retries: int = 4) -> BleakClient:
    last = None
    for i in range(retries):
        try:
            dev = DEVCACHE.get(address) if i == 0 else None
            dev = dev or await BleakScanner.find_device_by_address(address, timeout=30)
            if dev is None:
                raise RuntimeError("device not found in scan")
            c = BleakClient(dev, timeout=20)
            await c.connect()
            await asyncio.sleep(1.5)  # let connection parameters / CCCD settle before first command
            return c
        except Exception as e:
            last = e
            log(f"  connect attempt {i+1} failed: {e}")
            await asyncio.sleep(2)
    raise RuntimeError(f"cannot connect to {address}: {last}")


async def device_info(client: BleakClient) -> dict:
    info = {
        "name": client.name if hasattr(client, "name") else None,
        "fw": await read_str(client, UUID_FW_REV) if has_service(client, UUID_DEVINFO) else None,
        "hw": await read_str(client, UUID_HW_REV) if has_service(client, UUID_DEVINFO) else None,
        "sw": await read_str(client, UUID_SW_REV) if has_service(client, UUID_DEVINFO) else None,
        "ota": has_service(client, UUID_OTA_SVC),
        "mi": has_service(client, UUID_MI_SVC),
        "custom": has_service(client, UUID_CUSTOM_SVC),
    }
    return info


# --- OTA ---------------------------------------------------------------------------
async def ota(client: BleakClient, fw: bytes) -> None:
    if len(fw) % 16:
        fw += b"\xff" * (16 - len(fw) % 16)
    blocks = len(fw) // 16
    if has_service(client, UUID_MI_SVC):
        try:
            await gw(client, UUID_MI_SPEED, H("1e0000"))
        except Exception as e:
            log(f"  speed char write failed (ignored): {e}")
    await asyncio.sleep(0.5)
    await gw(client, UUID_OTA_CHR, H("00ff"))
    await gw(client, UUID_OTA_CHR, H("01ff"))
    await asyncio.sleep(0.3)
    t0 = time.time()
    for n in range(blocks):
        pkt = struct.pack("<H", n) + fw[n * 16:(n + 1) * 16]
        pkt += struct.pack("<H", crc16_modbus(pkt))
        await gw(client, UUID_OTA_CHR, pkt)
        if (n + 1) % 8 == 0:
            st = bytes(await client.read_gatt_char(UUID_OTA_CHR))
            if st and st[0] != 0:
                raise RuntimeError(f"OTA status error {st[0]} after block {n}")
        if n % 256 == 0 or n == blocks - 1:
            log(f"  OTA {n+1}/{blocks} ({100*(n+1)//blocks}%) {time.time()-t0:.0f}s")
    last = blocks - 1
    await gw(client, UUID_OTA_CHR, H("02ff") + struct.pack("<HH", last, (~last) & 0xFFFF))
    log(f"  OTA sent {blocks} blocks in {time.time()-t0:.0f}s, waiting for device to verify and reboot itself...")
    # Do NOT disconnect here: Telink treats a host disconnect before commit as a failed OTA.
    for _ in range(60):
        if not client.is_connected:
            log("  device disconnected by itself (rebooting)")
            return
        try:
            st = bytes(await client.read_gatt_char(UUID_OTA_CHR))
            if st and st[0] != 0:
                raise RuntimeError(f"OTA final status error {st[0]}")
        except RuntimeError:
            raise
        except Exception:
            pass  # read fails while device is rebooting
        await asyncio.sleep(0.5)
    log("  device still connected after 30s - OTA probably not committed")


# --- pvvx config -------------------------------------------------------------------
ADV_TYPES = {"atc": 0, "pvvx": 1, "mijia": 2, "bthome2": 3}
CFG_FIELDS = ["ver", "flg", "flg2", "temp_offset", "humi_offset", "adv_interval", "measure_interval",
              "rf_tx_power", "connect_latency", "lcd_tint", "hver", "av_meas_mem"]


async def read_cfg(client: BleakClient) -> bytes:
    fut = asyncio.get_event_loop().create_future()

    def cb(_, d):
        d = bytes(d)
        if d and d[0] == 0x55 and len(d) >= 10 and not fut.done():
            fut.set_result(d)

    await client.start_notify(UUID_CUSTOM_CHR, cb)
    try:
        for attempt in range(4):
            await gw(client, UUID_CUSTOM_CHR, b"\x55")
            try:
                return await asyncio.wait_for(asyncio.shield(fut), 4)
            except asyncio.TimeoutError:
                log(f"  no config reply (attempt {attempt+1}), retrying...")
        raise TimeoutError("device did not return its config")
    finally:
        try:
            await client.stop_notify(UUID_CUSTOM_CHR)
        except Exception:
            pass


def decode_cfg(d: bytes) -> dict:
    vals = list(d[1:13]) + [0] * 12
    c = dict(zip(CFG_FIELDS, vals))
    c["adv_type"] = {v: k for k, v in ADV_TYPES.items()}[c["flg"] & 3]
    c["adv_interval_ms"] = c["adv_interval"] * 62.5
    c["version"] = f"{c['ver'] >> 4}.{c['ver'] & 15}"
    return c


async def apply_cfg(client: BleakClient, args) -> dict:
    d = await read_cfg(client)
    c = decode_cfg(d)
    log(f"  current cfg: {hx(d)} -> adv={c['adv_type']} interval={c['adv_interval_ms']}ms meas=x{c['measure_interval']}")
    flg, flg2 = c["flg"], c["flg2"]
    if args.adv_type:
        flg = (flg & ~3) | ADV_TYPES[args.adv_type]
    def bit(v, mask, on):
        return (v | mask) if on else (v & ~mask)
    if args.comfort is not None: flg = bit(flg, 4, args.comfort)
    if args.fahrenheit is not None: flg = bit(flg, 16, args.fahrenheit)
    if args.show_battery is not None: flg = bit(flg, 32, args.show_battery)
    if args.encrypted is not None: flg2 = bit(flg2, 0x08, args.encrypted)
    if args.smiley is not None: flg2 = (flg2 & ~7) | (args.smiley & 7)
    adv = c["adv_interval"]
    if args.adv_interval_ms:
        adv = max(1, min(255, round(args.adv_interval_ms / 62.5)))
    meas = c["measure_interval"] if args.measure_interval is None else max(1, min(255, args.measure_interval))
    new = bytes([0x55, flg, flg2, c["temp_offset"] & 0xFF, c["humi_offset"] & 0xFF, adv, meas,
                 c["rf_tx_power"], c["connect_latency"], c["lcd_tint"], c["hver"], c["av_meas_mem"]])
    if new[1:] == d[2:13]:
        log("  config already as requested")
        return c
    log(f"  write cfg: {hx(new)}")
    await gw(client, UUID_CUSTOM_CHR, new)
    await asyncio.sleep(1)
    c2 = decode_cfg(await read_cfg(client))
    log(f"  new cfg: adv={c2['adv_type']} interval={c2['adv_interval_ms']}ms meas=x{c2['measure_interval']}")
    return c2


# --- commands -----------------------------------------------------------------------
def record(entry: dict):
    entry["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOG_FILE.open("a") as f:
        f.write(json.dumps(entry) + "\n")


async def cmd_scan(args):
    found = await scan(args.timeout)
    for addr, (name, rssi, mac) in sorted(found.items(), key=lambda x: -x[1][1]):
        print(f"{addr}  {name:32s} rssi={rssi}  mac={mac or '?'}")
    if not found:
        print("nothing found")


async def cmd_info(args):
    c = await connect(args.address)
    try:
        info = await device_info(c)
        print(json.dumps(info, indent=2))
        if info["custom"]:
            print(json.dumps(decode_cfg(await read_cfg(c)), indent=2))
    finally:
        await c.disconnect()


ORIG_0159C = HERE / "firmware" / "Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin"
# LYWSD03MMC hardware revisions known to pvvx TelinkMiFlasher (all use ATC_vNN.bin)
KNOWN_LYWSD03_HW = {"B1.4", "0000", "B1.5", "B1.6", "B1.9", "B1.7", "B2.0", "B1.1"}
FORCE_UNKNOWN_HW = False


def stage1_done(mac: str | None, address: str) -> bool:
    if not LOG_FILE.exists():
        return False
    for line in LOG_FILE.read_text().splitlines():
        e = json.loads(line)
        if e.get("event") == "stage1_0159c" and (e.get("address") == address or (mac and e.get("mac") == mac)):
            return True
    return False


async def flash_one(address: str, fw_path: str, token: str | None, mac: str | None = None) -> str:
    """Flash one device. Returns 'flashed', 'already_custom' or raises."""
    fw = Path(fw_path).read_bytes()
    check_firmware(fw)
    two_stage = False
    c = await connect(address)
    try:
        info = await device_info(c)
        log(f"device: {info}")
        if info["custom"]:
            log("already running custom firmware - skipping flash")
            return "already_custom"
        if not info["ota"]:
            raise RuntimeError("no Telink OTA service on this device")
        hw = (info["hw"] or "")[:4]
        if info["name"] == "LYWSD03MMC" or (info["name"] or "").startswith("LYWSD03MMC"):
            if hw not in KNOWN_LYWSD03_HW:
                msg = f"unknown hardware revision '{info['hw']}'"
                if not FORCE_UNKNOWN_HW:
                    raise RuntimeError(msg + " - not flashing (use --force-hw if you know what you are doing)")
                log(f"  WARNING: {msg}, continuing (--force-hw)")
            if hw in ("B1.5", "B1.6", "B1.1"):
                log(f"  note: HW {hw} - the screen may stay blank after stage 1 until pvvx is on")
        # every stock 2.1.1_xxxx needs cloud login + signed OTA; pvvx recommends going through 0159c first
        is0159 = (info["fw"] or "").startswith("2.1.1_")
        if is0159:
            # Needs Mi Home pairing + cloud token, then login and OTA with signature appended
            if not token:
                raise RuntimeError("stock fw 2.1.1_0159: needs cloud token (add device in Mi Home first)")
            two_stage = not stage1_done(mac, address)
            if two_stage:
                # Stage 1: signed original 0159c (already contains its signature)
                fw = ORIG_0159C.read_bytes()
                log(f"stage 1/2: flashing signed original 0159c ({len(fw)} bytes)")
            else:
                fw = add_signature(fw, (HERE / "firmware" / "sign_2.1.1_0159c.bin").read_bytes())
                log(f"stage 2/2: pvvx with signature appended, OTA image {len(fw)} bytes")
            auth = MiAuth(c)
            auth.token = H(token)
            await auth.start()
            log("login with cloud token...")
            await auth.send_login()
            await asyncio.wait_for(auth.result, 40)
            await auth.stop()
            record({"address": address, "event": "logged_in", **info})
        elif info["mi"]:
            auth = MiAuth(c)
            await auth.start()
            log("activation (local, no Xiaomi account)...")
            await auth.register()
            await asyncio.wait_for(auth.result, 40)
            await auth.stop()
            record({"address": address, "event": "activated", **info})
        log("starting OTA...")
        await ota(c, fw)
        if is0159 and two_stage:
            record({"address": address, "mac": mac, "event": "stage1_0159c"})
        else:
            record({"address": address, "mac": mac, "event": "flashed", "firmware": Path(fw_path).name})
            return "flashed"
    finally:
        try:
            await c.disconnect()
        except Exception:
            pass
    # stage 1 finished -> wait for reboot, then run stage 2 on the same device
    log("stage 1 done, waiting 15s for reboot before stage 2...")
    log(">>> if the thermometer does not come back within ~1 min, take the battery out and put it back <<<")
    await asyncio.sleep(15)
    return await flash_one(address, fw_path, token, mac)


async def cmd_flash(args):
    res = await flash_one(args.address, args.firmware, args.token)
    if res == "flashed":
        log("waiting 15s for reboot...")
        await asyncio.sleep(15)
        found = await scan(20)
        for a, (n, r, _m) in found.items():
            if n.startswith("ATC_") or a == args.address:
                log(f"  seen after flash: {a} {n} rssi={r}")


CONFIG_FILE = HERE / "config.json"
CFG_KEYS = ["adv_type", "adv_interval_ms", "measure_interval", "comfort", "fahrenheit", "show_battery", "encrypted", "smiley"]


def load_desired_cfg() -> argparse.Namespace:
    d = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
    return argparse.Namespace(**{k: d.get(k) for k in CFG_KEYS})


def norm_mac(m: str | None) -> str:
    return (m or "").upper().replace("-", ":")


def ble_name_from_cloud(cloud_name: str | None, prefix: str) -> str | None:
    """Mi Home name 'łazienka' -> 'Temp Łazienka' (max 18 UTF-8 bytes)."""
    if not cloud_name:
        return None
    n = cloud_name.strip()
    n = n[:1].upper() + n[1:]
    if prefix and not n.lower().startswith(prefix.strip().lower()):
        n = prefix + n
    while len(n.encode()) > 18:
        n = n[:-1]
    return n


async def cmd_batch(args):
    """Find all stock Xiaomi thermometers nearby, match them to cloud tokens, flash + configure."""
    global FORCE_UNKNOWN_HW
    FORCE_UNKNOWN_HW = bool(getattr(args, "force_hw", False))
    cloud = []
    try:
        sys.path.insert(0, str(HERE))
        from xiaomi_cloud import XiaomiCloud
        cloud = XiaomiCloud().ble_devices()
        log(f"cloud: {len(cloud)} BLE device(s) in Mi Home")
    except Exception as e:
        log(f"cloud unavailable ({e}) - only devices with older stock fw can be flashed")
    by_mac = {norm_mac(d["mac"]): d for d in cloud if d.get("mac")}

    log(f"scanning {args.timeout:.0f}s...")
    found = await scan(args.timeout)
    stock = {a: v for a, v in found.items() if "[mi" in v[0] and v[0].startswith("LYWSD03MMC")}
    log(f"stock thermometers nearby: {len(stock)}")
    results = []
    for addr, (name, rssi, mac) in sorted(stock.items(), key=lambda x: -x[1][1]):
        if not mac and len(addr) == 17 and addr.count(":") == 5:  # Linux/Windows: address is the MAC
            mac = addr.upper()
        cd = by_mac.get(norm_mac(mac))
        if not cd:
            log(f"=== {addr} mac={mac or '?'} - not in your Mi Home account, not touching it")
            continue
        log(f"=== {addr} mac={mac} rssi={rssi} cloud: {cd['name']}")
        try:
            res = await flash_one(addr, args.firmware, cd["token"] if cd else None, norm_mac(mac) or None)
            results.append((addr, mac, res, None, cd.get("name")))
            add_my_device(addr, mac=norm_mac(mac), name=f"ATC_{norm_mac(mac).replace(':', '')[-6:]}")
        except Exception as e:
            log(f"  FAILED: {e}")
            results.append((addr, mac, "failed", str(e), cd.get("name")))

    flashed = [r for r in results if r[2] == "flashed"]
    if flashed:
        log("waiting 20s for devices to reboot into pvvx...")
        await asyncio.sleep(20)
    for addr, mac, res, _, cloud_name in results:
        if res not in ("flashed", "already_custom"):
            continue
        new_name = ble_name_from_cloud(cloud_name, args.name_prefix) if not args.keep_name else None
        for attempt in range(4):
            try:
                c = await connect(addr)
                try:
                    if not has_service(c, UUID_CUSTOM_SVC):
                        raise RuntimeError("pvvx service not visible yet")
                    cfg = await apply_cfg(c, desired_cfg_for(new_name or ""))
                    record({"address": addr, "mac": mac, "event": "config", "cfg": cfg})
                    if new_name:
                        await custom_cmd(c, b"\x01" + new_name.encode())
                        got = await custom_cmd(c, b"\x01", want=0x01)
                        got_s = got[1:].decode(errors="replace") if got else "?"
                        log(f"  name: {got_s}")
                        if got_s == new_name:
                            add_my_device(addr, name=new_name)
                            record({"address": addr, "mac": mac, "event": "name", "name": new_name})
                finally:
                    await c.disconnect()
                break
            except Exception as e:
                log(f"  config {addr} attempt {attempt+1} failed: {type(e).__name__} {e}")
                await asyncio.sleep(15)
    log("=== summary")
    for addr, mac, res, err, cloud_name in results:
        log(f"  {mac or addr} ({cloud_name}): {res}{' - ' + err if err else ''}")
    if not results:
        log("  nothing to do")


async def cmd_config(args):
    c = await connect(args.address)
    try:
        if not has_service(c, UUID_CUSTOM_SVC):
            raise RuntimeError("device is not running pvvx firmware")
        cfg = await apply_cfg(c, args)
        record({"address": args.address, "event": "config", "cfg": cfg})
    finally:
        await c.disconnect()


# --- fleet commands: list / config-all / identify / name ------------------------
IDENT_FILE = HERE / "logs" / "identify.json"
MY_DEVICES = HERE / "my_devices.json"  # allowlist: only these devices are ever connected to


def my_devices() -> dict:
    return json.loads(MY_DEVICES.read_text()) if MY_DEVICES.exists() else {}


def is_mine(address: str, mine: dict | None = None) -> bool:
    mine = my_devices() if mine is None else mine
    if address in mine:
        return True
    a = address.upper()
    return any(v.get("mac", "").upper() == a for v in mine.values())


def add_my_device(address: str, **info) -> None:
    d = my_devices()
    d.setdefault(address, {}).update({k: v for k, v in info.items() if v})
    MY_DEVICES.write_text(json.dumps(d, indent=2, ensure_ascii=False))


def plain_name(n: str) -> str:
    return n.split(" [")[0]


async def custom_cmd(client: BleakClient, data: bytes, want: int | None = None, timeout: float = 5) -> bytes | None:
    """Write a pvvx command to 0x1F1F and optionally wait for the notification with block id `want`."""
    fut = asyncio.get_event_loop().create_future()

    def cb(_, d):
        d = bytes(d)
        if want is not None and d and d[0] == want and not fut.done():
            fut.set_result(d)

    if want is not None:
        await client.start_notify(UUID_CUSTOM_CHR, cb)
    try:
        await gw(client, UUID_CUSTOM_CHR, data)
        if want is None:
            return None
        return await asyncio.wait_for(fut, timeout)
    finally:
        if want is not None:
            try:
                await client.stop_notify(UUID_CUSTOM_CHR)
            except Exception:
                pass


def select_devices(mine: dict, only: str | None, skip: str | None) -> dict:
    """Filter my devices by comma-separated names (case-insensitive substring: 'sypial' matches 'Temp Sypialnia')."""
    def match(name, spec):
        return any(p.strip().lower() in name.lower() for p in spec.split(",") if p.strip())
    out = {}
    for a, v in mine.items():
        n = v.get("name", a)
        if only and not match(n, only):
            continue
        if skip and match(n, skip):
            continue
        out[a] = v
    return out


async def pvvx_targets(timeout: float, only: str | None = None, skip: str | None = None) -> list[tuple[str, str, int]]:
    mine = select_devices(my_devices(), only, skip)
    if not mine:
        raise SystemExit("no thermometer matches --only/--skip")
    log(f"targets: {', '.join(v.get('name', a) for a, v in mine.items())}")
    log(f"scanning {timeout:.0f}s...")
    found = await scan(timeout)
    t = [(a, plain_name(n), r) for a, (n, r, _m) in found.items() if is_mine(a, mine)]
    seen = {k for k, *_ in t}
    seen_macs = {k.upper() for k in seen}
    missing = [v.get("name", a) for a, v in mine.items() if a not in seen and v.get("mac", "").upper() not in seen_macs]
    if missing:
        log(f"not in range: {', '.join(missing)}")
    return sorted(t, key=lambda x: -x[2])


PAIRING_WAIT_SECONDS = 90.0
PIN_GUARDED_STATUSES = (PinStatus.ENABLED, PinStatus.UNCONFIRMED)


def is_pin_protected(address: str) -> bool:
    mac = my_devices().get(address, {}).get("mac")
    return bool(mac) and PinVault().status(mac) in PIN_GUARDED_STATUSES


async def wait_until_paired(client: BleakClient) -> None:
    """The first protected command makes the OS show its pairing dialog; give the user time to type the PIN."""
    log("  PIN protected - if the system asks for a pairing code, type this thermometer's PIN")
    await custom_cmd(client, bytes([CMD_GET_CONFIG]), want=CMD_GET_CONFIG, timeout=PAIRING_WAIT_SECONDS)


async def set_pin_on(client: BleakClient, mac: str, new_pin: int) -> SetPinOutcome:
    async def send(command: bytes, reply_id: int, timeout_seconds: float) -> bytes | None:
        return await custom_cmd(client, command, want=reply_id, timeout=timeout_seconds)
    return await change_pin(send, PinVault(), mac, new_pin)


async def for_each_pvvx(targets, fn):
    """Connect to every target, skip non-pvvx devices, call fn(client, address, name)."""
    results = []
    for addr, name, rssi in targets:
        log(f"=== {name} ({addr[:8]}, rssi {rssi})")
        try:
            c = await connect(addr, retries=2)
        except Exception as e:
            log(f"  cannot connect: {e}")
            results.append((name, "unreachable"))
            continue
        try:
            if is_pin_protected(addr) and has_service(c, UUID_CUSTOM_SVC):
                await wait_until_paired(c)
            try:  # remember hardware/firmware while connected anyway
                info = await device_info(c)
                if has_service(c, UUID_CUSTOM_SVC):
                    firmware = "pvvx"  # DIS says "github.com/pvvx"; the real version is in the config block
                    version = decode_cfg(await read_cfg(c))["version"]
                else:
                    firmware, version = "xiaomi", info["fw"]
                add_my_device(addr, hw=info["hw"], firmware=firmware, version=version)
                log(f"  hardware {info['hw']} · firmware {firmware} {version}")
            except Exception as e:
                log(f"  version read failed (ignored): {e}")
            if not has_service(c, UUID_CUSTOM_SVC):
                log("  not pvvx firmware - skipped")
                results.append((name, "not pvvx"))
                continue
            results.append((name, await fn(c, addr, name)))
        except Exception as e:
            log(f"  FAILED: {type(e).__name__} {e}")
            results.append((name, "failed"))
        finally:
            try:
                await c.disconnect()
            except Exception:
                pass
    log("=== summary")
    for n, r in results:
        log(f"  {n}: {r}")
    return results


async def cmd_pin(args):
    """Set a random PIN per thermometer (stored in the keyring, never printed) or disable it."""
    async def fn(c, addr, name):
        mac = my_devices().get(addr, {}).get("mac")
        if not mac:
            return "no MAC known - run macs first"
        new_pin = DISABLED_PIN if args.disable else generate_pin()
        outcome = await set_pin_on(c, mac, new_pin)
        record({"address": addr, "name": name, "event": "pin", "outcome": outcome.value, "enabled": new_pin != DISABLED_PIN})
        return f"PIN {'disabled' if args.disable else 'set (stored in keyring)'}: {outcome.value}"
    await for_each_pvvx(await pvvx_targets(args.timeout, args.only, args.skip), fn)


def desired_cfg_for(name: str) -> argparse.Namespace:
    d = json.loads(CONFIG_FILE.read_text()) if CONFIG_FILE.exists() else {}
    merged = {k: d.get(k) for k in CFG_KEYS}
    for k, v in (d.get("per_device", {}).get(name) or {}).items():
        if k in CFG_KEYS:
            merged[k] = v
    return argparse.Namespace(**merged)


async def cmd_list(args):
    found = await scan(args.timeout)
    mine = my_devices()
    print("my thermometers:")
    for a, v in mine.items():
        if a in found:
            print(f"  {plain_name(found[a][0]):22s} rssi={found[a][1]:4d}  {a}")
        else:
            print(f"  {v.get('name', a):22s} (not in range)")
    print("stock Xiaomi nearby (flashed only if in your Mi Home):")
    for a, (n, r, m) in sorted(found.items(), key=lambda x: -x[1][1]):
        if "[mi" in n:
            print(f"  {plain_name(n):22s} rssi={r:4d}  {a}  mac={m or '?'}")


async def cmd_config_all(args):
    async def fn(c, addr, name):
        cfg = await apply_cfg(c, desired_cfg_for(name))
        record({"address": addr, "name": name, "event": "config", "cfg": cfg})
        return f"ok ({cfg['adv_type']}, {cfg['adv_interval_ms']:.0f} ms)"
    await for_each_pvvx(await pvvx_targets(args.timeout, args.only, args.skip), fn)


def ext_show_packet(number: int, seconds: int, hver: int) -> bytes:
    if hver in (9, 12, 49, 62):  # devices with a single big number field (int32, x0.01)
        return bytes([0x22]) + struct.pack("<iHB", number * 100, seconds, 0)
    # LYWSD03MMC & co: big number int16 x0.1, small number int16, time, flags
    return bytes([0x22]) + struct.pack("<hhHB", number * 10, 0, seconds, 0)


async def set_ext_show(c: BleakClient, number: int, seconds: int, hver: int) -> None:
    """Send 0x22 and confirm by reading it back (an immediate disconnect may drop the command)."""
    pkt = ext_show_packet(number, seconds, hver)
    for attempt in range(3):
        echo = await custom_cmd(c, pkt, want=0x22)
        await asyncio.sleep(1.0)
        back = await custom_cmd(c, b"\x22", want=0x22)
        if back and back[1:len(pkt)] == pkt[1:]:
            return
        log(f"  display data not confirmed (attempt {attempt+1}): sent {hx(pkt)} got {hx(back or b'')}")
    raise RuntimeError("device did not keep the display data")


async def cmd_identify(args):
    targets = await pvvx_targets(args.timeout, args.only, args.skip)
    mapping = {}
    counter = [0]

    async def fn(c, addr, name):
        hver = decode_cfg(await read_cfg(c))["hver"]
        if args.clear:
            await set_ext_show(c, 0, 0, hver)
            return "cleared"
        counter[0] += 1
        n = counter[0]
        # 0xFFFF = show permanently (a finite time only alternates with the normal reading)
        await set_ext_show(c, n, 0xFFFF, hver)
        mapping[str(n)] = {"address": addr, "name": name}
        log(f"  showing {n} until cleared")
        return f"shows {n}"

    await for_each_pvvx(targets, fn)
    if args.clear:
        return
    IDENT_FILE.parent.mkdir(exist_ok=True)
    IDENT_FILE.write_text(json.dumps(mapping, indent=2, ensure_ascii=False))
    print("\nNUMBERS ON DISPLAYS:")
    for n, v in mapping.items():
        print(f"  {n} = {v['name']}")


def resolve_target(t: str) -> tuple[str, str]:
    ident = json.loads(IDENT_FILE.read_text()) if IDENT_FILE.exists() else {}
    if t in ident:
        return ident[t]["address"], ident[t]["name"]
    return t, t


async def cmd_name(args):
    """name 1="Temp Sypialnia" 2="Temp Balkon" ...  (numbers from identify, current names or addresses)"""
    pairs = []
    for item in args.assign:
        k, _, v = item.partition("=")
        if not v or len(v.encode()) > 18:
            raise SystemExit(f"bad assignment '{item}' (name 1..18 bytes)")
        pairs.append((k.strip(), v.strip()))
    found = await scan(args.timeout)
    by_name = {plain_name(n): a for a, (n, r, m) in found.items()}
    for k, new in pairs:
        addr, old = resolve_target(k)
        addr = by_name.get(addr, addr)
        if not is_mine(addr):
            log(f"=== {k}: not one of my devices - skipped")
            continue
        log(f"=== {k} ({old}) -> '{new}'")
        try:
            c = await connect(addr, retries=2)
            try:
                if not has_service(c, UUID_CUSTOM_SVC):
                    raise RuntimeError("not pvvx firmware")
                await custom_cmd(c, b"\x01" + new.encode())
                got = await custom_cmd(c, b"\x01", want=0x01)
                log(f"  name now: {got[1:].decode(errors='replace') if got else '?'}")
                hver = decode_cfg(await read_cfg(c))["hver"]
                await set_ext_show(c, 0, 0, hver)  # end the identify number
                record({"address": addr, "event": "name", "old": old, "name": new})
                add_my_device(addr, name=new)
            finally:
                await c.disconnect()
        except Exception as e:
            log(f"  FAILED: {type(e).__name__} {e}")


async def cmd_raw(args):
    """Debug: send hex commands to 0x1F1F of one of my devices and print all notifications."""
    if not is_mine(args.address):
        raise SystemExit("not one of my devices")
    c = await connect(args.address)
    try:
        await c.start_notify(UUID_CUSTOM_CHR, lambda _, d: log(f"  <- {hx(bytes(d))}"))
        for h in args.hex:
            log(f"  -> {h}")
            await gw(c, UUID_CUSTOM_CHR, H(h))
            await asyncio.sleep(args.wait)
    finally:
        await c.disconnect()


async def cmd_macs(args):
    """Read the MAC of each of my thermometers (pvvx cmd 0x10 with no data = read only)."""
    async def fn(c, addr, name):
        r = await custom_cmd(c, b"\x10", want=0x10)
        if not r or len(r) < 8:
            return f"no reply ({hx(r or b'')})"
        raw = r[2:8] if r[1] in (6, 8) else r[1:7]
        mac = ":".join(f"{b:02X}" for b in reversed(raw))
        add_my_device(addr, mac=mac)
        return f"{mac}  (reply {hx(r)})"
    await for_each_pvvx(await pvvx_targets(args.timeout, args.only, args.skip), fn)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("--timeout", type=float, default=60)
    s = sub.add_parser("info"); s.add_argument("address")
    s = sub.add_parser("flash"); s.add_argument("address"); s.add_argument("--firmware", default=str(DEFAULT_FW))
    s.add_argument("--token", help="Mi token (24 hex) from Xiaomi cloud, needed for stock fw 2.1.1_0159")
    s = sub.add_parser("batch"); s.add_argument("--timeout", type=float, default=60)
    s.add_argument("--force-hw", action="store_true", help="flash even an unknown hardware revision")
    s.add_argument("--name-prefix", default="Temp ", help="BLE name = prefix + Mi Home name")
    s.add_argument("--keep-name", action="store_true", help="do not rename to the Mi Home name")
    s.add_argument("--firmware", default=str(DEFAULT_FW))
    s = sub.add_parser("raw"); s.add_argument("address"); s.add_argument("hex", nargs="+")
    s.add_argument("--wait", type=float, default=3)
    s = sub.add_parser("list"); s.add_argument("--timeout", type=float, default=60)
    sel = argparse.ArgumentParser(add_help=False)
    sel.add_argument("--only", help='comma-separated names, e.g. "Sypialnia,Biuro"')
    sel.add_argument("--skip", help="comma-separated names to leave alone")
    s = sub.add_parser("config-all", parents=[sel]); s.add_argument("--timeout", type=float, default=60)
    s = sub.add_parser("macs", parents=[sel]); s.add_argument("--timeout", type=float, default=75)
    s = sub.add_parser("identify", parents=[sel]); s.add_argument("--timeout", type=float, default=60)
    s.add_argument("--clear", action="store_true", help="remove the numbers, back to normal display")
    s = sub.add_parser("name"); s.add_argument("assign", nargs="+", help='1="Temp Sypialnia" or "ATC_82C972=Temp Balkon"')
    s.add_argument("--timeout", type=float, default=40)
    s = sub.add_parser("pin", parents=[sel]); s.add_argument("--timeout", type=float, default=60)
    pin_mode = s.add_mutually_exclusive_group(required=True)
    pin_mode.add_argument("--random", action="store_true", help="new random PIN for each thermometer")
    pin_mode.add_argument("--disable", action="store_true", help="remove the PIN (000000)")
    s = sub.add_parser("config"); s.add_argument("address")
    s.add_argument("--adv-type", choices=list(ADV_TYPES))
    s.add_argument("--adv-interval-ms", type=float)
    s.add_argument("--measure-interval", type=int, help="multiples of adv interval")
    tf = lambda x: x.lower() in ("1", "true", "yes", "on")
    s.add_argument("--comfort", type=tf); s.add_argument("--fahrenheit", type=tf)
    s.add_argument("--show-battery", type=tf); s.add_argument("--encrypted", type=tf)
    s.add_argument("--smiley", type=int)
    args = p.parse_args()
    asyncio.run({"scan": cmd_scan, "info": cmd_info, "flash": cmd_flash, "config": cmd_config, "batch": cmd_batch, "list": cmd_list, "config-all": cmd_config_all, "identify": cmd_identify, "name": cmd_name, "raw": cmd_raw, "macs": cmd_macs, "pin": cmd_pin}[args.cmd](args))


if __name__ == "__main__":
    main()
