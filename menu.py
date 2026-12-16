#!/usr/bin/env python3
"""Interactive menu for the thermometer fleet. Run it in Terminal.app (Bluetooth permission):
    ./menu.command        (double-click in Finder)  or  .venv/bin/python menu.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from argparse import Namespace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pvvx_tool as t  # noqa: E402

SCAN = 60  # seconds; thermometers advertising every 5 s need ~60 s to all show up

SETTINGS = [
    # key, label, kind, hint
    ("adv_interval_ms", "Interwał wysyłania (ms)", "float", "np. 2500, 5000, 10000"),
    ("measure_interval", "Pomiar co N interwałów", "int", "np. 4, 6"),
    ("adv_type", "Format reklam", "choice:bthome2,pvvx,atc,mijia", "bthome2 dla Home Assistant"),
    ("comfort", "Wskaźnik komfortu", "bool", "t/n"),
    ("smiley", "Buźka na ekranie", "int", "0 = wył., 1-7"),
    ("show_battery", "Bateria na ekranie", "bool", "t/n"),
    ("fahrenheit", "Stopnie Fahrenheita", "bool", "t/n"),
    ("encrypted", "Szyfrowane reklamy (bindkey)", "bool", "t/n"),
]


def ask(prompt: str, default: str = "") -> str:
    try:
        v = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        v = ""
    return v or default


def run(coro):
    try:
        asyncio.run(coro)
    except SystemExit as e:
        print(f"! {e}")
    except KeyboardInterrupt:
        print("\nprzerwano")
    except Exception as e:
        print(f"! błąd: {type(e).__name__}: {e}")


def devices() -> list[tuple[str, dict]]:
    return list(t.my_devices().items())


def pick_devices(title: str = "Które termometry?") -> str | None:
    """Returns a value for --only (comma-joined names) or None for all. '' = cancelled."""
    devs = devices()
    print(f"\n{title}")
    for i, (a, v) in enumerate(devs, 1):
        print(f"  {i}. {v.get('name', a)}")
    sel = ask("Numery po przecinku, Enter = wszystkie, q = wróć")
    if sel.lower() == "q":
        return ""
    if not sel:
        return None
    names = []
    for part in sel.replace(" ", "").split(","):
        if part.isdigit() and 1 <= int(part) <= len(devs):
            names.append(devs[int(part) - 1][1].get("name", devs[int(part) - 1][0]))
    if not names:
        print("! nic nie wybrano")
        return ""
    return ",".join(names)


# --- actions ---------------------------------------------------------------------
def a_list():
    run(t.cmd_list(Namespace(timeout=SCAN)))


def a_batch():
    print("\nFlashowanie nowych termometrów.")
    print("Najpierw dodaj je w aplikacji Mi Home i połóż blisko Maca (świeże baterie).")
    print("Flashowane są tylko termometry z Twojego konta Mi Home. ~4 min na sztukę.")
    prefix = ask("Przedrostek nazwy (nazwa = przedrostek + nazwa z Mi Home)", "Temp ")
    if ask("Start? t/n", "t").lower() != "t":
        return
    run(t.cmd_batch(Namespace(timeout=90, firmware=str(t.DEFAULT_FW), name_prefix=prefix, keep_name=False)))


def a_config_send():
    only = pick_devices("Komu wysłać ustawienia z config.json?")
    if only == "":
        return
    run(t.cmd_config_all(Namespace(timeout=SCAN, only=only, skip=None)))


def a_settings():
    cfg = json.loads(t.CONFIG_FILE.read_text()) if t.CONFIG_FILE.exists() else {}
    only = pick_devices("Zmienić ustawienia dla:")
    if only == "":
        return
    targets = only.split(",") if only else None
    while True:
        print("\nUstawienie (" + ("wszystkie" if not targets else ", ".join(targets)) + "):")
        for i, (k, label, kind, hint) in enumerate(SETTINGS, 1):
            cur = cfg.get(k)
            if targets:
                per = {cfg.get("per_device", {}).get(n, {}).get(k) for n in targets}
                per.discard(None)
                if per:
                    cur = "/".join(map(str, per))
            print(f"  {i}. {label}: {cur}")
        print("  w. Wyślij do termometrów    q. Wróć bez wysyłania")
        c = ask("Wybór").lower()
        if c == "q":
            break
        if c == "w":
            t.CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
            run(t.cmd_config_all(Namespace(timeout=SCAN, only=only, skip=None)))
            break
        if not c.isdigit() or not 1 <= int(c) <= len(SETTINGS):
            continue
        k, label, kind, hint = SETTINGS[int(c) - 1]
        raw = ask(f"{label} ({hint})")
        if not raw:
            continue
        try:
            if kind == "float":
                val = float(raw)
            elif kind == "int":
                val = int(raw)
            elif kind == "bool":
                val = raw.lower() in ("t", "tak", "y", "yes", "1", "true")
            else:
                opts = kind.split(":")[1].split(",")
                if raw not in opts:
                    print(f"! dozwolone: {', '.join(opts)}")
                    continue
                val = raw
        except ValueError:
            print("! zła wartość")
            continue
        if targets:
            for n in targets:
                cfg.setdefault("per_device", {}).setdefault(n, {})[k] = val
        else:
            cfg[k] = val
            # a change for everyone removes per-device exceptions for that setting
            for n in cfg.get("per_device", {}):
                cfg["per_device"][n].pop(k, None)
        t.CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        print("  zapisano w config.json (w = wyślij)")


def a_identify_and_name():
    only = pick_devices("Na których pokazać cyfry?")
    if only == "":
        return
    run(t.cmd_identify(Namespace(timeout=SCAN, only=only, skip=None, clear=False)))
    ident = json.loads(t.IDENT_FILE.read_text()) if t.IDENT_FILE.exists() else {}
    if not ident:
        return
    print("\nPodaj nowe nazwy (Enter = zostaw bez zmian, max 18 znaków):")
    assign, keep = [], []
    for n, v in ident.items():
        new = ask(f"  {n} (teraz: {v['name']})")
        if new and new != v["name"]:
            assign.append(f"{n}={new}")
        else:
            keep.append(v["name"])
    if assign:
        run(t.cmd_name(Namespace(assign=assign, timeout=40)))
    if keep:
        print("czyszczę cyfry na pozostałych...")
        run(t.cmd_identify(Namespace(timeout=SCAN, only=",".join(keep), skip=None, clear=True)))


def a_clear():
    only = pick_devices("Na których wyczyścić cyfry?")
    if only == "":
        return
    run(t.cmd_identify(Namespace(timeout=SCAN, only=only, skip=None, clear=True)))


def a_rename():
    devs = devices()
    only = pick_devices("Któremu zmienić nazwę?")
    if not only:
        return
    assign = []
    for n in only.split(","):
        new = ask(f"  nowa nazwa dla '{n}' (max 18 znaków)")
        if new:
            assign.append(f"{n}={new}")
    if assign:
        run(t.cmd_name(Namespace(assign=assign, timeout=40)))


def a_macs():
    for a, v in devices():
        mac = v.get("mac", "?")
        print(f"  {v.get('name', a):18s} {mac}   końcówka {mac.replace(':', '')[-4:] if mac != '?' else '?'}")
    if ask("Odczytać MAC-i z termometrów jeszcze raz? t/n", "n").lower() == "t":
        run(t.cmd_macs(Namespace(timeout=75, only=None, skip=None)))


def a_login():
    from xiaomi_cloud import XiaomiCloud
    try:
        devs = XiaomiCloud().ble_devices()
        print(f"Sesja Xiaomi działa ({len(devs)} urządzeń BLE w Mi Home).")
        if ask("Zalogować ponownie mimo to? t/n", "n").lower() != "t":
            return
    except Exception as e:
        print(f"Sesja nieaktywna: {e}")
    XiaomiCloud().login_qr()


MENU = [
    ("1", "Lista termometrów", a_list),
    ("2", "Flashuj nowe termometry (z Mi Home)", a_batch),
    ("3", "Zmień ustawienia (wszystkim / wybranym)", a_settings),
    ("4", "Wyślij aktualny config.json", a_config_send),
    ("5", "Pokaż cyfry i nadaj nazwy", a_identify_and_name),
    ("6", "Zmień nazwę", a_rename),
    ("7", "Wyczyść cyfry na ekranach", a_clear),
    ("8", "MAC-i (do Home Assistant)", a_macs),
    ("9", "Logowanie do Xiaomi (QR)", a_login),
]


def ensure_terminal_app():
    """Bluetooth only works from Terminal.app (it holds the macOS permission); relaunch there if needed."""
    import os
    import subprocess
    if sys.platform != "darwin" or os.environ.get("TERM_PROGRAM") == "Apple_Terminal":
        return
    print("To okno nie ma dostępu do Bluetootha - otwieram menu w Terminal.app...")
    subprocess.run(["open", "-a", "Terminal", str(HERE / "menu.command")], check=False)
    sys.exit(0)


def main():
    ensure_terminal_app()
    while True:
        print("\n==== Termometry pvvx ====")
        for k, label, _ in MENU:
            print(f"  {k}. {label}")
        print("  0. Wyjście")
        c = ask("Wybór")
        if c in ("0", "q"):
            return
        for k, _, fn in MENU:
            if c == k:
                fn()
                break


if __name__ == "__main__":
    main()
