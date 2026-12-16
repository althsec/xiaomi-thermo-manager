#!/usr/bin/env python3
"""Minimal Xiaomi cloud client: QR-code login once, then fetch BLE tokens/bindkeys on demand.

Based on PiotrMachowski/Xiaomi-cloud-tokens-extractor (MIT License, (c) Piotr Machowski).
Only the session's passToken (not the account password) is stored, in the macOS Keychain.

Usage:
  xiaomi_cloud.py login       # shows a QR code, scan it with the Mi Home app
  xiaomi_cloud.py devices     # list BLE devices with mac / did / token / bindkey (JSON)
  xiaomi_cloud.py logout
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import keyring
import requests

KEYCHAIN_SERVICE = "xiaomi-thermo-pvvx"
KEYCHAIN_USER = "xiaomi-session"
SERVERS = ["de", "cn", "us", "ru", "tw", "sg", "in", "i2"]
HERE = Path(__file__).resolve().parent
CACHE = HERE / "secrets" / "cloud_devices.json"


def _json(text: str) -> dict:
    return json.loads(text.replace("&&&START&&&", ""))


def _rc4(key: bytes, data: bytes) -> bytes:
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 0xFF
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = bytearray()
    # Xiaomi drops the first 1024 bytes of keystream
    for n in range(1024 + len(data)):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        if n >= 1024:
            out.append(data[n - 1024] ^ s[(s[i] + s[j]) & 0xFF])
    return bytes(out)


class XiaomiCloud:
    def __init__(self):
        self.s = requests.Session()
        self.agent = "".join(chr(random.randint(97, 122)) for _ in range(18)) + "-" + \
            "".join(chr(random.randint(65, 69)) for _ in range(13)) + " APP/com.xiaomi.mihome APPV/10.5.201"
        self.state: dict = {}
        self.ssecurity = None
        self.service_token = None

    # ---- session persistence ------------------------------------------------
    def load(self) -> bool:
        raw = keyring.get_password(KEYCHAIN_SERVICE, KEYCHAIN_USER)
        if not raw:
            return False
        self.state = json.loads(raw)
        return True

    def save(self):
        keyring.set_password(KEYCHAIN_SERVICE, KEYCHAIN_USER, json.dumps(self.state))

    @staticmethod
    def logout():
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, KEYCHAIN_USER)
        except keyring.errors.PasswordDeleteError:
            pass

    # ---- QR login -------------------------------------------------------------
    def login_qr(self, timeout_s: int = 300) -> None:
        r = self.s.get("https://account.xiaomi.com/longPolling/loginUrl", params={
            "_qrsize": "480", "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
            "callback": "https://sts.api.io.mi.com/sts", "_hasLogo": "false",
            "sid": "xiaomiio", "serviceParam": "", "_locale": "en_GB",
            "_dc": str(int(time.time() * 1000))})
        d = _json(r.text)
        img = self.s.get(d["qr"]).content
        qr_path = Path(tempfile.gettempdir()) / "xiaomi_login_qr.png"
        qr_path.write_bytes(img)
        print("Zeskanuj kod QR aplikacją Mi Home (Profil -> skaner w prawym górnym rogu).")
        print(f"QR: {qr_path}\nalbo otwórz na telefonie: {d['loginUrl']}", flush=True)
        if sys.platform == "darwin":
            subprocess.run(["open", str(qr_path)], check=False)
        else:
            import webbrowser
            webbrowser.open(qr_path.as_uri())
        t0 = time.time()
        while True:
            try:
                r = self.s.get(d["lp"], timeout=10)
                if r.status_code == 200:
                    break
            except requests.exceptions.Timeout:
                pass
            if time.time() - t0 > min(timeout_s, d.get("timeout", timeout_s)):
                raise TimeoutError("QR login timed out")
        res = _json(r.text)
        self.state = {
            "userId": str(res["userId"]), "cUserId": res.get("cUserId"),
            "passToken": res["passToken"],
            "deviceId": "".join(chr(random.randint(97, 122)) for _ in range(6)),
        }
        self.ssecurity = res["ssecurity"]
        rr = self.s.get(res["location"], headers={"content-type": "application/x-www-form-urlencoded"})
        self.service_token = rr.cookies.get("serviceToken")
        if not self.service_token:
            raise RuntimeError("no serviceToken after QR login")
        self.save()
        print("Zalogowano, sesja zapisana w Pęku kluczy.")

    # ---- refresh service token from stored passToken ---------------------
    def refresh(self) -> None:
        if not self.state and not self.load():
            raise RuntimeError("not logged in - run: xiaomi_cloud.py login")
        st = self.state
        cookies = {"userId": st["userId"], "passToken": st["passToken"], "deviceId": st["deviceId"],
                   "sdkVersion": "accountsdk-18.8.15"}
        r = self.s.get("https://account.xiaomi.com/pass/serviceLogin?sid=xiaomiio&_json=true",
                       headers={"User-Agent": self.agent}, cookies=cookies)
        d = _json(r.text)
        if not d.get("ssecurity") or not d.get("location"):
            raise RuntimeError("session expired - run: xiaomi_cloud.py login")
        self.ssecurity = d["ssecurity"]
        if d.get("passToken") and d["passToken"] != st["passToken"]:
            st["passToken"] = d["passToken"]
            self.save()
        rr = self.s.get(d["location"], headers={"User-Agent": self.agent})
        self.service_token = rr.cookies.get("serviceToken")
        if not self.service_token:
            raise RuntimeError("no serviceToken - run: xiaomi_cloud.py login")

    # ---- encrypted API ----------------------------------------------------------
    @staticmethod
    def _api(country: str) -> str:
        return "https://" + ("" if country == "cn" else country + ".") + "api.io.mi.com/app"

    def _signed_nonce(self, nonce: str) -> str:
        return base64.b64encode(hashlib.sha256(base64.b64decode(self.ssecurity) + base64.b64decode(nonce)).digest()).decode()

    @staticmethod
    def _enc_sig(url: str, method: str, signed_nonce: str, params: dict) -> str:
        parts = [method.upper(), url.split("com")[1].replace("/app/", "/")]
        parts += [f"{k}={v}" for k, v in params.items()]
        parts.append(signed_nonce)
        return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()

    def call(self, country: str, path: str, data: dict):
        url = self._api(country) + path
        millis = int(time.time() * 1000)
        nonce = base64.b64encode(os.urandom(8) + (millis // 60000).to_bytes(4, "big")).decode()
        sn = self._signed_nonce(nonce)
        key = base64.b64decode(sn)
        params = {"data": json.dumps(data)}
        params["rc4_hash__"] = self._enc_sig(url, "POST", sn, params)
        params = {k: base64.b64encode(_rc4(key, v.encode())).decode() for k, v in params.items()}
        params["signature"] = self._enc_sig(url, "POST", sn, params)
        params["ssecurity"] = self.ssecurity
        params["_nonce"] = nonce
        cookies = {"userId": self.state["userId"], "yetAnotherServiceToken": self.service_token,
                   "serviceToken": self.service_token, "locale": "en_GB", "channel": "MI_APP_STORE"}
        headers = {"Accept-Encoding": "identity", "User-Agent": self.agent,
                   "Content-Type": "application/x-www-form-urlencoded",
                   "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2", "MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4"}
        r = self.s.post(url, headers=headers, cookies=cookies, params=params)
        if r.status_code != 200:
            return None
        return json.loads(_rc4(key, base64.b64decode(r.text)))

    # ---- devices ----------------------------------------------------------------------
    def ble_devices(self, servers: list[str] | None = None) -> list[dict]:
        self.refresh()
        out = []
        for srv in servers or ([self.state["server"]] if self.state.get("server") else SERVERS):
            homes = []
            h = self.call(srv, "/v2/homeroom/gethome", {"fg": True, "fetch_share": True, "fetch_share_dev": True, "limit": 300, "app_ver": 7})
            for x in ((h or {}).get("result") or {}).get("homelist") or []:
                homes.append((x["id"], self.state["userId"]))
            c = self.call(srv, "/v2/user/get_device_cnt", {"fetch_own": True, "fetch_share": True})
            for x in (((c or {}).get("result") or {}).get("share") or {}).get("share_family") or []:
                homes.append((x["home_id"], x["home_owner"]))
            for home_id, owner in homes:
                d = self.call(srv, "/v2/home/home_device_list", {"home_owner": int(owner), "home_id": int(home_id), "limit": 200, "get_split_device": True, "support_smart_home": True})
                for dev in ((d or {}).get("result") or {}).get("device_info") or []:
                    if "blt" not in str(dev.get("did", "")):
                        continue
                    bk = self.call(srv, "/v2/device/blt_get_beaconkey", {"did": dev["did"], "pdid": 1})
                    out.append({
                        "server": srv, "name": dev.get("name"), "model": dev.get("model"),
                        "did": dev.get("did"), "mac": (dev.get("mac") or "").upper(),
                        "token": dev.get("token"),
                        "bindkey": ((bk or {}).get("result") or {}).get("beaconkey"),
                    })
            if out and not self.state.get("server"):
                self.state["server"] = srv
                self.save()
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(out, indent=2))
        return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "devices"
    if cmd == "login":
        XiaomiCloud().login_qr()
    elif cmd == "logout":
        XiaomiCloud.logout()
        print("logged out")
    elif cmd == "devices":
        devs = XiaomiCloud().ble_devices()
        # print without secrets by default
        show = "--secrets" in sys.argv
        for d in devs:
            if not show:
                d = {**d, "token": "***" if d["token"] else None, "bindkey": "***" if d["bindkey"] else None}
            print(json.dumps(d))
        if not devs:
            print("no BLE devices in Mi Home account")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
