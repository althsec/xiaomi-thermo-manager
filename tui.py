#!/usr/bin/env python3
"""Full-screen terminal app for the pvvx thermometer fleet (EN/PL).

    .venv/bin/python tui.py          (macOS: run it in Terminal.app - it holds the Bluetooth permission;
                                     menu.command does that on double-click)
Works on macOS, Linux (BlueZ) and Windows 10+ (bleak backends).
"""
from __future__ import annotations

import asyncio
import json
import locale
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

from bleak import BleakScanner
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Header, Input, Label, RichLog, Select, Static, Switch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pvvx_tool as t  # noqa: E402
from pin_code import DISABLED_PIN, PinStatus, PinVault, SetPinOutcome, format_pin, generate_pin, parse_pin  # noqa: E402

UI_FILE = HERE / "ui.json"
COLS = ("sel", "name", "temp", "hum", "batt", "rssi", "hw", "fw", "ver", "pin", "mac", "seen")
PIN_MODE_RANDOM_EACH = "random_each"
PIN_MODE_SHARED = "shared"
PIN_MODE_DISABLE = "disable"
MASKED_PIN = "••••••"

# ----------------------------------------------------------------------------- i18n
TR = {
    "en": {
        "title": "pvvx thermometers",
        "col_sel": " ", "col_name": "Name", "col_temp": "Temp", "col_hum": "Humidity", "col_batt": "Battery",
        "col_rssi": "Signal", "col_hw": "Hardware", "col_fw": "Firmware", "col_ver": "Version", "col_pin": "PIN", "col_mac": "MAC", "col_seen": "Seen", "stock": "Xiaomi (stock)",
        "pin_enabled": "🔒 on", "pin_disabled": "off", "pin_unconfirmed": "⚠ unconfirmed", "pin_unknown": "—",
        "pin_title": "Connection PIN for: {who}",
        "pin_mode": "What to do", "pin_mode_random": "Random PIN, different for each", "pin_mode_shared": "One PIN for all selected",
        "pin_mode_disable": "Remove the PIN", "pin_input": "PIN (6 digits)",
        "pin_warning": "Without the PIN nobody can connect (change settings, name, firmware). Readings for Home Assistant keep working.\n"
                       "PINs are stored in the Keychain - Shift+P shows them. The first connection afterwards makes macOS ask for the PIN once.\n"
                       "A lost PIN can only be undone by opening the thermometer (wired flasher).",
        "pin_invalid": "The PIN must be exactly 6 digits, not 000000.",
        "pin_no_mac": "no MAC known - press v first", "pin_outcome_saved": "PIN saved", "pin_outcome_unchanged": "PIN already set",
        "pin_outcome_flash_error": "device could not save it - old PIN kept", "pin_outcome_no_reply": "no reply - PIN uncertain, both kept in Keychain",
        "pin_outcome_unknown_reply": "unexpected reply - PIN uncertain", "pin_disabled_done": "PIN removed",
        "pin_after": "Done. On the next connection macOS asks for the pairing code once - Shift+P shows the PINs.",
        "pin_pairing_hint": "{names}: PIN protected - if macOS asks for a pairing code, type the PIN (Shift+P).",
        "reveal_title": "PINs (Keychain)", "reveal_show": "Show PINs", "reveal_previous": "previous: {pin}", "close": "Close",
        "keys": "[b]space[/] select  [b]a[/] all  [b]s[/] settings  [b]i[/] identify+name  [b]n[/] rename  "
                "[b]c[/] clear digits  [b]v[/] versions  [b]p[/] PIN  [b]P[/] show PINs  [b]f[/] flash new  [b]x[/] Xiaomi login  [b]l[/] PL  [b]q[/] quit",
        "status": "{mine} of my thermometers in range · {stock} stock Xiaomi nearby · selected: {sel}",
        "scan_paused": "Bluetooth busy - live readings paused",
        "never": "-", "ago": "{s}s ago", "not_in_range": "not in range",
        "targets_none": "None of the selected thermometers is in range.",
        "set_title": "Settings for: {who}", "all": "all my thermometers",
        "s_adv": "Send interval (ms)", "s_meas": "Measure every N intervals", "s_type": "Advertising format",
        "s_comfort": "Comfort indicator", "s_smiley": "Smiley", "s_batt": "Battery on display",
        "s_f": "Fahrenheit", "s_enc": "Encrypted (bindkey)",
        "save_send": "Save & send", "cancel": "Cancel", "ok": "OK", "yes": "Start", "no": "Cancel",
        "names_title": "Look at the displays and name each number (empty = keep)",
        "rename_title": "New names (max 18 bytes, empty = keep)",
        "flash_title": "Flash new thermometers",
        "flash_text": "Add them in the Mi Home app first and put them next to this computer (fresh batteries).\n"
                      "Only thermometers in YOUR Mi Home account are flashed. ~4 min each.\n\nName prefix:",
        "login_title": "Xiaomi login",
        "login_text": "A QR code will open - scan it with the Mi Home app (Profile → scanner, top right).",
        "busy": "Another operation is running.",
        "done": "Done.",
        "smiley_off": "off",
    },
    "pl": {
        "title": "Termometry pvvx",
        "col_sel": " ", "col_name": "Nazwa", "col_temp": "Temp.", "col_hum": "Wilgotność", "col_batt": "Bateria",
        "col_rssi": "Sygnał", "col_hw": "Hardware", "col_fw": "Firmware", "col_ver": "Wersja", "col_pin": "PIN", "col_mac": "MAC", "col_seen": "Widziany", "stock": "Xiaomi (fabryczny)",
        "pin_enabled": "🔒 wł.", "pin_disabled": "wył.", "pin_unconfirmed": "⚠ niepewny", "pin_unknown": "—",
        "pin_title": "PIN połączenia dla: {who}",
        "pin_mode": "Co zrobić", "pin_mode_random": "Losowy PIN, inny dla każdego", "pin_mode_shared": "Jeden PIN dla wszystkich wybranych",
        "pin_mode_disable": "Usuń PIN", "pin_input": "PIN (6 cyfr)",
        "pin_warning": "Bez PINu nikt się nie połączy (ustawienia, nazwa, firmware). Odczyty dla Home Assistanta działają dalej.\n"
                       "PINy trafiają do Pęku kluczy - Shift+P je pokazuje. Przy pierwszym połączeniu macOS raz poprosi o PIN.\n"
                       "Zgubiony PIN da się cofnąć tylko rozkręcając termometr (flasher na kabelkach).",
        "pin_invalid": "PIN musi mieć dokładnie 6 cyfr i nie może być 000000.",
        "pin_no_mac": "nieznany MAC - najpierw v", "pin_outcome_saved": "PIN zapisany", "pin_outcome_unchanged": "PIN już był ustawiony",
        "pin_outcome_flash_error": "termometr nie zapisał - zostaje stary PIN", "pin_outcome_no_reply": "brak odpowiedzi - PIN niepewny, oba w Pęku kluczy",
        "pin_outcome_unknown_reply": "dziwna odpowiedź - PIN niepewny", "pin_disabled_done": "PIN usunięty",
        "pin_after": "Gotowe. Przy następnym połączeniu macOS raz poprosi o kod parowania - Shift+P pokazuje PINy.",
        "pin_pairing_hint": "{names}: chronione PINem - jeśli macOS zapyta o kod parowania, wpisz PIN (Shift+P).",
        "reveal_title": "PINy (Pęk kluczy)", "reveal_show": "Pokaż PINy", "reveal_previous": "poprzedni: {pin}", "close": "Zamknij",
        "keys": "[b]spacja[/] zaznacz  [b]a[/] wszystkie  [b]s[/] ustawienia  [b]i[/] cyfry+nazwy  [b]n[/] nazwa  "
                "[b]c[/] wyczyść cyfry  [b]v[/] wersje  [b]p[/] PIN  [b]P[/] pokaż PINy  [b]f[/] flash nowych  [b]x[/] logowanie Xiaomi  [b]l[/] EN  [b]q[/] wyjście",
        "status": "{mine} moich termometrów w zasięgu · {stock} stockowych Xiaomi w pobliżu · zaznaczone: {sel}",
        "scan_paused": "Bluetooth zajęty - odczyty na żywo wstrzymane",
        "never": "-", "ago": "{s}s temu", "not_in_range": "poza zasięgiem",
        "targets_none": "Żaden z wybranych termometrów nie jest w zasięgu.",
        "set_title": "Ustawienia dla: {who}", "all": "wszystkich moich termometrów",
        "s_adv": "Interwał wysyłania (ms)", "s_meas": "Pomiar co N interwałów", "s_type": "Format reklam",
        "s_comfort": "Wskaźnik komfortu", "s_smiley": "Buźka", "s_batt": "Bateria na ekranie",
        "s_f": "Fahrenheit", "s_enc": "Szyfrowanie (bindkey)",
        "save_send": "Zapisz i wyślij", "cancel": "Anuluj", "ok": "OK", "yes": "Start", "no": "Anuluj",
        "names_title": "Spójrz na wyświetlacze i nazwij każdą cyfrę (puste = bez zmian)",
        "rename_title": "Nowe nazwy (max 18 bajtów, puste = bez zmian)",
        "flash_title": "Flashowanie nowych termometrów",
        "flash_text": "Najpierw dodaj je w aplikacji Mi Home i połóż przy komputerze (świeże baterie).\n"
                      "Flashowane są tylko termometry z TWOJEGO konta Mi Home. ~4 min na sztukę.\n\nPrzedrostek nazwy:",
        "login_title": "Logowanie do Xiaomi",
        "login_text": "Otworzy się kod QR - zeskanuj go aplikacją Mi Home (Profil → skaner w prawym górnym rogu).",
        "busy": "Trwa inna operacja.",
        "done": "Gotowe.",
        "smiley_off": "wył.",
    },
}


def load_lang() -> str:
    try:
        return json.loads(UI_FILE.read_text())["lang"]
    except Exception:
        loc = (os.environ.get("LANG") or locale.getlocale()[0] or "").lower()
        return "pl" if loc.startswith("pl") else "en"


# ----------------------------------------------------------------------------- BTHome v2
# object id -> payload length (https://bthome.io/format/)
BTHOME_LEN = {0x00: 1, 0x01: 1, 0x02: 2, 0x03: 2, 0x04: 3, 0x05: 3, 0x06: 2, 0x07: 2, 0x08: 2, 0x09: 1,
              0x0A: 3, 0x0B: 3, 0x0C: 2, 0x0D: 2, 0x0E: 2, 0x0F: 1, 0x10: 1, 0x11: 1, 0x12: 2, 0x13: 2,
              0x14: 2, 0x15: 1, 0x16: 1, 0x17: 1, 0x18: 1, 0x19: 1, 0x1A: 1, 0x1B: 1, 0x1C: 1, 0x1D: 1,
              0x1E: 1, 0x1F: 1, 0x20: 1, 0x21: 1, 0x22: 1, 0x23: 1, 0x24: 1, 0x25: 1, 0x26: 1, 0x27: 1,
              0x28: 1, 0x29: 1, 0x2A: 1, 0x2B: 1, 0x2C: 1, 0x2D: 1, 0x2E: 1, 0x2F: 1, 0x3A: 1, 0x3C: 2,
              0x3D: 2, 0x3E: 4, 0x3F: 2, 0x40: 2, 0x41: 2, 0x42: 3, 0x43: 2, 0x44: 2, 0x45: 2, 0x46: 1,
              0x47: 2, 0x48: 2, 0x49: 2, 0x4A: 2, 0x4B: 3, 0x4C: 4, 0x4D: 4, 0x4E: 4, 0x4F: 4, 0x50: 4,
              0x51: 2, 0x52: 2}


def parse_bthome(data: bytes) -> dict:
    out = {}
    if not data or data[0] & 1:  # encrypted - cannot read without bindkey
        return out
    i = 1
    while i < len(data):
        oid = data[i]
        ln = BTHOME_LEN.get(oid)
        if ln is None or i + 1 + ln > len(data):
            break
        v = data[i + 1:i + 1 + ln]
        if oid == 0x01:
            out["batt"] = v[0]
        elif oid == 0x02:
            out["temp"] = struct.unpack("<h", v)[0] / 100
        elif oid == 0x45:
            out["temp"] = struct.unpack("<h", v)[0] / 10
        elif oid == 0x03:
            out["hum"] = struct.unpack("<H", v)[0] / 100
        elif oid == 0x2E:
            out["hum"] = float(v[0])
        elif oid == 0x0C:
            out["volt"] = struct.unpack("<H", v)[0] / 1000
        i += 1 + ln
    return out


# ----------------------------------------------------------------------------- dialogs
class SettingsScreen(ModalScreen):
    DEFAULT_CSS = """
    SettingsScreen { align: center middle; }
    #box { width: 72; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    #grid { grid-size: 2; grid-columns: 32 1fr; grid-rows: auto; height: auto; grid-gutter: 0 1; }
    #grid Label { padding-top: 1; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    #buttons Button { margin-left: 2; }
    """

    def __init__(self, tr: dict, who: str, cfg: dict):
        super().__init__()
        self.tr, self.who, self.cfg = tr, who, cfg

    def compose(self) -> ComposeResult:
        tr, c = self.tr, self.cfg
        smileys = [(tr["smiley_off"], 0)] + [(str(i), i) for i in range(1, 8)]
        with Vertical(id="box"):
            yield Label(Text(tr["set_title"].format(who=self.who), style="bold"))
            with Grid(id="grid"):
                yield Label(tr["s_adv"]); yield Input(str(int(c.get("adv_interval_ms") or 2500)), id="adv_interval_ms", type="number")
                yield Label(tr["s_meas"]); yield Input(str(c.get("measure_interval") or 4), id="measure_interval", type="integer")
                yield Label(tr["s_type"]); yield Select([("BTHome v2", "bthome2"), ("pvvx", "pvvx"), ("ATC1441", "atc"), ("Mijia", "mijia")],
                                                        value=c.get("adv_type") or "bthome2", allow_blank=False, id="adv_type")
                yield Label(tr["s_comfort"]); yield Switch(bool(c.get("comfort")), id="comfort")
                yield Label(tr["s_smiley"]); yield Select(smileys, value=int(c.get("smiley") or 0), allow_blank=False, id="smiley")
                yield Label(tr["s_batt"]); yield Switch(bool(c.get("show_battery")), id="show_battery")
                yield Label(tr["s_f"]); yield Switch(bool(c.get("fahrenheit")), id="fahrenheit")
                yield Label(tr["s_enc"]); yield Switch(bool(c.get("encrypted")), id="encrypted")
            with Horizontal(id="buttons"):
                yield Button(tr["cancel"], id="cancel")
                yield Button(tr["save_send"], variant="primary", id="save")

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id != "save":
            self.dismiss(None)
            return
        try:
            res = {
                "adv_interval_ms": float(self.query_one("#adv_interval_ms", Input).value),
                "measure_interval": int(self.query_one("#measure_interval", Input).value),
                "adv_type": self.query_one("#adv_type", Select).value,
                "comfort": self.query_one("#comfort", Switch).value,
                "smiley": int(self.query_one("#smiley", Select).value),
                "show_battery": self.query_one("#show_battery", Switch).value,
                "fahrenheit": self.query_one("#fahrenheit", Switch).value,
                "encrypted": self.query_one("#encrypted", Switch).value,
            }
        except ValueError:
            self.notify("?", severity="error")
            return
        self.dismiss(res)


class NamesScreen(ModalScreen):
    DEFAULT_CSS = """
    NamesScreen { align: center middle; }
    #box { width: 70; height: auto; max-height: 90%; border: thick $accent; background: $surface; padding: 1 2; }
    .row { height: auto; }
    .row Label { width: 26; padding-top: 1; }
    .row Input { width: 1fr; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    #buttons Button { margin-left: 2; }
    """

    def __init__(self, tr: dict, title: str, rows: list[tuple[str, str]]):
        super().__init__()
        self.tr, self.title_text, self.rows = tr, title, rows  # rows: (key, label)

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="box"):
            yield Label(Text(self.title_text, style="bold"))
            for i, (key, label) in enumerate(self.rows):
                with Horizontal(classes="row"):
                    yield Label(label)
                    yield Input(placeholder=label, id=f"n{i}", max_length=18)
            with Horizontal(id="buttons"):
                yield Button(self.tr["cancel"], id="cancel")
                yield Button(self.tr["ok"], variant="primary", id="ok")

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id != "ok":
            self.dismiss(None)
            return
        out = {}
        for i, (key, _) in enumerate(self.rows):
            v = self.query_one(f"#n{i}", Input).value.strip()
            if v:
                if len(v.encode()) > 18:
                    self.notify(f"'{v}' > 18 bytes", severity="error")
                    return
                out[key] = v
        self.dismiss(out)


class ConfirmScreen(ModalScreen):
    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    #box { width: 80; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    #buttons Button { margin-left: 2; }
    """

    def __init__(self, tr: dict, title: str, text: str, input_value: str | None = None):
        super().__init__()
        self.tr, self.title_text, self.text, self.input_value = tr, title, text, input_value

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Label(Text(self.title_text, style="bold"))
            yield Static(self.text)
            if self.input_value is not None:
                yield Input(self.input_value, id="val")
            with Horizontal(id="buttons"):
                yield Button(self.tr["no"], id="no")
                yield Button(self.tr["yes"], variant="primary", id="yes")

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id != "yes":
            self.dismiss(None)
        else:
            self.dismiss(self.query_one("#val", Input).value if self.input_value is not None else True)


def pin_cell(tr: dict, mac: str | None) -> Text:
    status = PinVault().status(mac) if mac else PinStatus.UNKNOWN
    styles = {PinStatus.ENABLED: "bold green", PinStatus.DISABLED: "dim", PinStatus.UNCONFIRMED: "bold yellow", PinStatus.UNKNOWN: "dim"}
    return Text(tr["pin_" + status.value], style=styles[status])


class PinScreen(ModalScreen):
    DEFAULT_CSS = """
    PinScreen { align: center middle; }
    #box { width: 90; height: auto; border: thick $warning; background: $surface; padding: 1 2; }
    #pin_row { height: auto; padding-top: 1; }
    #pin_row Label { width: 26; padding-top: 1; }
    #warning { padding-top: 1; color: $warning; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    #buttons Button { margin-left: 2; }
    """

    def __init__(self, tr: dict, who: str):
        super().__init__()
        self.tr, self.who = tr, who

    def compose(self) -> ComposeResult:
        tr = self.tr
        with Vertical(id="box"):
            yield Label(Text(tr["pin_title"].format(who=self.who), style="bold"))
            yield Label(tr["pin_mode"])
            yield Select([(tr["pin_mode_random"], PIN_MODE_RANDOM_EACH), (tr["pin_mode_shared"], PIN_MODE_SHARED),
                          (tr["pin_mode_disable"], PIN_MODE_DISABLE)], value=PIN_MODE_RANDOM_EACH, allow_blank=False, id="mode")
            with Horizontal(id="pin_row"):
                yield Label(tr["pin_input"])
                yield Input(password=True, max_length=6, restrict=r"[0-9]*", id="pin", disabled=True)
            yield Static(tr["pin_warning"], id="warning")
            with Horizontal(id="buttons"):
                yield Button(tr["cancel"], id="cancel")
                yield Button(tr["yes"], variant="warning", id="go")

    def on_select_changed(self, ev: Select.Changed) -> None:
        self.query_one("#pin", Input).disabled = ev.value != PIN_MODE_SHARED

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id != "go":
            self.dismiss(None)
            return
        mode = self.query_one("#mode", Select).value
        shared_pin = None
        if mode == PIN_MODE_SHARED:
            shared_pin = parse_pin(self.query_one("#pin", Input).value)
            if shared_pin is None or shared_pin == DISABLED_PIN:
                self.notify(self.tr["pin_invalid"], severity="error")
                return
        self.dismiss((mode, shared_pin))


class PinRevealScreen(ModalScreen):
    DEFAULT_CSS = """
    PinRevealScreen { align: center middle; }
    #box { width: 70; height: auto; max-height: 90%; border: thick $accent; background: $surface; padding: 1 2; }
    #toggle_row { height: auto; padding-bottom: 1; }
    #toggle_row Label { padding: 1 1 0 0; }
    .pin_line { height: 1; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    """

    def __init__(self, tr: dict, rows: list[tuple[str, str]]):
        super().__init__()
        self.tr, self.rows = tr, rows  # (name, mac)

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="box"):
            yield Label(Text(self.tr["reveal_title"], style="bold"))
            with Horizontal(id="toggle_row"):
                yield Label(self.tr["reveal_show"])
                yield Switch(False, id="show")
            for index in range(len(self.rows)):
                yield Static(id=f"line{index}", classes="pin_line")
            with Horizontal(id="buttons"):
                yield Button(self.tr["close"], variant="primary", id="close")

    def on_mount(self) -> None:
        self.show_pin_lines(is_revealed=False)

    def on_switch_changed(self, ev: Switch.Changed) -> None:
        self.show_pin_lines(is_revealed=ev.value)

    def show_pin_lines(self, is_revealed: bool) -> None:
        vault = PinVault()
        for index, (name, mac) in enumerate(self.rows):
            stored = vault.load(mac) if mac else None
            line = Text(f"{name:24}")
            if stored is None or stored.status == PinStatus.DISABLED:
                line.append(self.tr["pin_disabled"] if stored else self.tr["pin_unknown"], style="dim")
            else:
                line.append(format_pin(stored.pin) if is_revealed else MASKED_PIN, style="bold green")
                if stored.status == PinStatus.UNCONFIRMED:
                    previous = format_pin(stored.previous_pin) if is_revealed else MASKED_PIN
                    line.append("  " + self.tr["reveal_previous"].format(pin=previous), style="yellow")
            self.query_one(f"#line{index}", Static).update(line)

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        self.dismiss(None)


# ----------------------------------------------------------------------------- app
class ThermoApp(App):
    CSS = """
    #table { height: 1fr; }
    #status { height: 1; padding: 0 1; background: $boost; }
    #log { height: 12; border-top: solid $accent; }
    #keys { height: auto; padding: 0 1; background: $panel; }
    """
    BINDINGS = [
        Binding("space", "toggle", show=False), Binding("a", "select_all", show=False),
        Binding("s", "settings", show=False), Binding("i", "identify", show=False),
        Binding("n", "rename", show=False), Binding("c", "clear_digits", show=False),
        Binding("f", "flash", show=False), Binding("v", "versions", show=False), Binding("x", "login", show=False),
        Binding("p", "pin", show=False), Binding("P", "reveal_pins", show=False), Binding("l", "lang", show=False), Binding("q", "quit", show=False),
    ]

    def __init__(self):
        super().__init__()
        self.lang = load_lang()
        self.live: dict[str, dict] = {}       # address -> {name, rssi, seen, temp, hum, batt}
        self.stock: dict[str, float] = {}     # stock Xiaomi seen nearby
        self.selected: set[str] = set()
        self.scanner: BleakScanner | None = None
        self.busy = False

    @property
    def tr(self) -> dict:
        return TR[self.lang]

    # ---- layout
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
        yield Static(id="status")
        yield RichLog(id="log", wrap=True, markup=False)
        yield Static(id="keys")

    async def on_mount(self) -> None:
        t.log = self.log_line  # route pvvx_tool's log into the TUI
        self.build_table()
        self.set_interval(1.0, self.refresh_rows)
        await self.start_scanner()
        if os.environ.get("THERMO_SMOKE"):  # self-test: collect live data, dump it, exit
            self.set_timer(float(os.environ["THERMO_SMOKE"]), self.smoke_dump)

    async def smoke_dump(self) -> None:
        if os.environ.get("THERMO_SMOKE_VERSIONS"):  # also read HW/SW from all in range
            async def fn(c, addr, name):
                return "ok"
            await self.run_op(t.for_each_pvvx(self.targets(), fn))
        only = os.environ.get("THERMO_SMOKE_CFG")  # also run the settings pipeline on one thermometer
        if only:
            self.selected = {a for a, v in t.my_devices().items() if only.lower() in v.get("name", "").lower()}

            async def fn(c, addr, name):
                out = await t.apply_cfg(c, t.desired_cfg_for(name))
                return f"ok ({out['adv_type']}, {out['adv_interval_ms']:.0f} ms)"
            await self.run_op(t.for_each_pvvx(self.targets(), fn))
            await asyncio.sleep(15)
        (HERE / "logs").mkdir(exist_ok=True)
        (HERE / "logs" / "tui_smoke.json").write_text(json.dumps(
            {"live": self.live, "stock": len(self.stock), "status": str(self.query_one("#status", Static).render()),
             "log": [str(l.text) if hasattr(l, "text") else str(l) for l in self.query_one("#log", RichLog).lines]},
            indent=1, ensure_ascii=False, default=str))
        await self.action_quit()

    def build_table(self) -> None:
        tr = self.tr
        self.title = tr["title"]
        tbl = self.query_one("#table", DataTable)
        tbl.clear(columns=True)
        for key in COLS:
            tbl.add_column(tr["col_" + key], key=key)
        for addr, v in t.my_devices().items():
            tbl.add_row(*["" for _ in COLS], key=addr)
        self.query_one("#keys", Static).update(Text.from_markup(tr["keys"]))
        self.refresh_rows()

    def log_line(self, msg: str) -> None:
        self.query_one("#log", RichLog).write(f"{time.strftime('%H:%M:%S')} {msg}")

    # ---- live scanning
    def _adv(self, dev, adv) -> None:
        t.DEVCACHE[dev.address] = dev
        sd = adv.service_data or {}
        if t.UUID_FE95 in sd and (adv.local_name or dev.name or "").startswith("LYWSD03MMC"):
            self.stock[dev.address] = time.time()
        if not t.is_mine(dev.address):
            return
        e = self.live.setdefault(dev.address, {})
        e.update(name=adv.local_name or e.get("name"), rssi=adv.rssi, seen=time.time())
        bt = sd.get(t.u16(0xFCD2))
        if bt:
            e.update(parse_bthome(bytes(bt)), bthome=True)

    async def start_scanner(self) -> None:
        if os.environ.get("THERMO_NO_BT"):  # UI tests without Bluetooth
            return
        if self.scanner is None:
            self.scanner = BleakScanner(self._adv)
            await self.scanner.start()

    async def stop_scanner(self) -> None:
        if self.scanner is not None:
            try:
                await self.scanner.stop()
            finally:
                self.scanner = None

    def refresh_rows(self) -> None:
        tbl = self.query_one("#table", DataTable)
        tr, now = self.tr, time.time()
        mine = t.my_devices()
        for addr, v in mine.items():
            if addr not in tbl.rows:
                tbl.add_row(*["" for _ in COLS], key=addr)
            e = self.live.get(addr, {})
            seen = e.get("seen")
            fresh = seen and now - seen < 120
            dim = "" if fresh else "dim"
            temp = e.get("temp")
            firmware, ver = v.get("firmware"), v.get("version")
            if not firmware and e.get("bthome"):  # BTHome adverts come only from pvvx
                firmware = "pvvx"
            fw_cell = (Text("pvvx", style="bold green") if firmware == "pvvx"
                       else Text(tr["stock"], style="bold yellow") if firmware == "xiaomi" else Text("?", style="dim"))
            tcol = "cyan" if temp is not None and temp < 18 else ("red" if temp is not None and temp > 26 else "green")
            cells = {
                "sel": Text("●" if addr in self.selected else "○", style="bold yellow" if addr in self.selected else "dim"),
                "name": Text(v.get("name", addr), style="bold " + dim),
                "temp": Text(f"{temp:.1f} °C" if temp is not None else "-", style=(tcol if fresh else "dim")),
                "hum": Text(f"{e['hum']:.0f} %" if e.get("hum") is not None else "-", style=dim),
                "batt": Text(f"{e['batt']} %" if e.get("batt") is not None else "-",
                             style=("red" if (e.get("batt") or 100) < 20 else dim)),
                "rssi": Text(f"{e['rssi']} dBm" if e.get("rssi") is not None else "-", style=dim),
                "hw": Text(v.get("hw") or "?", style="dim" if not v.get("hw") else ""),
                "fw": fw_cell,
                "ver": Text(ver or "?", style="" if ver else "dim"),
                "pin": pin_cell(tr, v.get("mac")),
                "mac": Text(v.get("mac", "?"), style="dim"),
                "seen": Text(tr["ago"].format(s=int(now - seen)) if seen else tr["not_in_range"], style=dim),
            }
            for k, val in cells.items():
                tbl.update_cell(addr, k, val, update_width=True)
        in_range = sum(1 for a in mine if (self.live.get(a, {}).get("seen") or 0) > now - 120)
        stock = sum(1 for ts in self.stock.values() if ts > now - 120)
        st = self.tr["status"].format(mine=in_range, stock=stock, sel=len(self.selected) or "-")
        if self.busy:
            st = self.tr["scan_paused"] + " · " + st
        self.query_one("#status", Static).update(st)

    # ---- selection
    def current_addr(self) -> str | None:
        tbl = self.query_one("#table", DataTable)
        if not tbl.row_count:
            return None
        return tbl.coordinate_to_cell_key(tbl.cursor_coordinate).row_key.value

    def action_toggle(self) -> None:
        a = self.current_addr()
        if a:
            self.selected.symmetric_difference_update({a})
            self.refresh_rows()

    def action_select_all(self) -> None:
        mine = set(t.my_devices())
        self.selected = set() if self.selected == mine else mine
        self.refresh_rows()

    def targets(self) -> list[tuple[str, str, int]]:
        """(address, name, rssi) of selected (or all) my thermometers currently in range."""
        mine = t.my_devices()
        addrs = self.selected or set(mine)
        now = time.time()
        out = [(a, mine[a].get("name", a), self.live[a].get("rssi", 0)) for a in addrs
               if a in mine and (self.live.get(a, {}).get("seen") or 0) > now - 180]
        if not out:
            self.notify(self.tr["targets_none"], severity="warning")
        protected = [name for addr, name, _ in out if t.is_pin_protected(addr)]
        if protected:
            self.notify(self.tr["pin_pairing_hint"].format(names=", ".join(protected)), timeout=15)
        return sorted(out, key=lambda x: -x[2])

    def who(self) -> str:
        mine = t.my_devices()
        return ", ".join(mine[a].get("name", a) for a in self.selected if a in mine) if self.selected else self.tr["all"]

    def action_lang(self) -> None:
        self.lang = "en" if self.lang == "pl" else "pl"
        UI_FILE.write_text(json.dumps({"lang": self.lang}))
        self.build_table()

    # ---- operations (run as workers, Bluetooth scanner paused meanwhile)
    async def run_op(self, coro) -> None:
        self.busy = True
        await self.stop_scanner()
        try:
            await coro
            self.log_line(self.tr["done"])
        except SystemExit as e:
            self.log_line(f"! {e}")
        except Exception as e:
            self.log_line(f"! {type(e).__name__}: {e}")
        finally:
            self.busy = False
            await self.start_scanner()
            self.build_table()

    @work(exclusive=True, group="op")
    async def action_settings(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        cfg = json.loads(t.CONFIG_FILE.read_text()) if t.CONFIG_FILE.exists() else {}
        mine = t.my_devices()
        names = [mine[a].get("name", a) for a in self.selected if a in mine]
        shown = dict(cfg)
        if names:
            shown.update(cfg.get("per_device", {}).get(names[0], {}))
        res = await self.push_screen_wait(SettingsScreen(self.tr, self.who(), shown))
        if not res:
            return
        if names:  # stays applied for these thermometers on later runs
            for n in names:
                pd = cfg.setdefault("per_device", {}).setdefault(n, {})
                for k, v in res.items():
                    if cfg.get(k) == v:
                        pd.pop(k, None)
                    else:
                        pd[k] = v
        else:
            cfg.update(res)
            for n in cfg.get("per_device", {}):
                for k in res:
                    cfg["per_device"][n].pop(k, None)
        t.CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        targets = self.targets()
        if not targets:
            return

        async def fn(c, addr, name):
            out = await t.apply_cfg(c, t.desired_cfg_for(name))
            t.record({"address": addr, "name": name, "event": "config", "cfg": out})
            return f"ok ({out['adv_type']}, {out['adv_interval_ms']:.0f} ms)"
        await self.run_op(t.for_each_pvvx(targets, fn))

    @work(exclusive=True, group="op")
    async def action_identify(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        targets = self.targets()
        if not targets:
            return
        shown: list[tuple[str, str]] = []

        async def show(c, addr, name):
            n = len(shown) + 1
            hver = t.decode_cfg(await t.read_cfg(c))["hver"]
            await t.set_ext_show(c, n, 0xFFFF, hver)
            shown.append((addr, name))
            return f"{n}"
        await self.run_op(t.for_each_pvvx(targets, show))
        if not shown:
            return
        res = await self.push_screen_wait(NamesScreen(
            self.tr, self.tr["names_title"], [(a, f"{i}  ({n})") for i, (a, n) in enumerate(shown, 1)]))
        res = res or {}

        async def finish(c, addr, name):
            hver = t.decode_cfg(await t.read_cfg(c))["hver"]
            if addr in res:
                await t.custom_cmd(c, b"\x01" + res[addr].encode())
                got = await t.custom_cmd(c, b"\x01", want=0x01)
                new = got[1:].decode(errors="replace") if got else "?"
                if new == res[addr]:
                    t.add_my_device(addr, name=new)
                    t.record({"address": addr, "event": "name", "old": name, "name": new})
            await t.set_ext_show(c, 0, 0, hver)
            return f"{name} -> {res.get(addr, name)}"
        await self.run_op(t.for_each_pvvx([(a, n, 0) for a, n in shown], finish))

    @work(exclusive=True, group="op")
    async def action_rename(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        targets = self.targets()
        if not targets:
            return
        res = await self.push_screen_wait(NamesScreen(self.tr, self.tr["rename_title"], [(a, n) for a, n, _ in targets]))
        if not res:
            return

        async def fn(c, addr, name):
            if addr not in res:
                return "-"
            await t.custom_cmd(c, b"\x01" + res[addr].encode())
            got = await t.custom_cmd(c, b"\x01", want=0x01)
            new = got[1:].decode(errors="replace") if got else "?"
            if new == res[addr]:
                t.add_my_device(addr, name=new)
                t.record({"address": addr, "event": "name", "old": name, "name": new})
            return new
        await self.run_op(t.for_each_pvvx([x for x in targets if x[0] in res], fn))

    @work(exclusive=True, group="op")
    async def action_clear_digits(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        targets = self.targets()
        if not targets:
            return

        async def fn(c, addr, name):
            hver = t.decode_cfg(await t.read_cfg(c))["hver"]
            await t.set_ext_show(c, 0, 0, hver)
            return "ok"
        await self.run_op(t.for_each_pvvx(targets, fn))

    @work(exclusive=True, group="op")
    async def action_versions(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        targets = self.targets()
        if not targets:
            return

        async def fn(c, addr, name):  # for_each_pvvx already reads and stores HW/SW
            v = t.my_devices().get(addr, {})
            return f"{v.get('hw')} · {v.get('firmware')} {v.get('version')}"
        await self.run_op(t.for_each_pvvx(targets, fn))

    @work(exclusive=True, group="op")
    async def action_pin(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        choice = await self.push_screen_wait(PinScreen(self.tr, self.who()))
        if not choice:
            return
        mode, shared_pin = choice
        targets = self.targets()
        if not targets:
            return
        outcome_text = {
            SetPinOutcome.SAVED: self.tr["pin_outcome_saved"], SetPinOutcome.UNCHANGED: self.tr["pin_outcome_unchanged"],
            SetPinOutcome.FLASH_ERROR: self.tr["pin_outcome_flash_error"], SetPinOutcome.NO_REPLY: self.tr["pin_outcome_no_reply"],
            SetPinOutcome.UNKNOWN_REPLY: self.tr["pin_outcome_unknown_reply"],
        }

        async def fn(c, addr, name):
            mac = t.my_devices().get(addr, {}).get("mac")
            if not mac:
                return self.tr["pin_no_mac"]
            new_pin = {PIN_MODE_DISABLE: DISABLED_PIN, PIN_MODE_SHARED: shared_pin}.get(mode) or generate_pin()
            outcome = await t.set_pin_on(c, mac, new_pin)
            t.record({"address": addr, "name": name, "event": "pin", "outcome": outcome.value, "enabled": new_pin != DISABLED_PIN})
            if mode == PIN_MODE_DISABLE and outcome == SetPinOutcome.SAVED:
                return self.tr["pin_disabled_done"]
            return outcome_text[outcome]
        await self.run_op(t.for_each_pvvx(targets, fn))
        self.notify(self.tr["pin_after"], timeout=20)

    def action_reveal_pins(self) -> None:
        mine = t.my_devices()
        addrs = self.selected or set(mine)
        rows = [(mine[a].get("name", a), mine[a].get("mac", "")) for a in sorted(addrs, key=lambda a: mine[a].get("name", a))]
        self.push_screen(PinRevealScreen(self.tr, rows))

    @work(exclusive=True, group="op")
    async def action_flash(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        prefix = await self.push_screen_wait(ConfirmScreen(self.tr, self.tr["flash_title"], self.tr["flash_text"], "Temp "))
        if prefix is None:
            return
        from argparse import Namespace
        await self.run_op(t.cmd_batch(Namespace(timeout=60, firmware=str(t.DEFAULT_FW), name_prefix=prefix,
                                                keep_name=False, force_hw=False)))

    @work(exclusive=True, group="op")
    async def action_login(self) -> None:
        if self.busy:
            return self.notify(self.tr["busy"])
        if not await self.push_screen_wait(ConfirmScreen(self.tr, self.tr["login_title"], self.tr["login_text"])):
            return
        import xiaomi_cloud
        xiaomi_cloud.print = lambda *a, **k: self.call_from_thread(self.log_line, " ".join(map(str, a)))
        self.busy = True
        try:
            await asyncio.to_thread(lambda: xiaomi_cloud.XiaomiCloud().login_qr())
            devs = await asyncio.to_thread(lambda: xiaomi_cloud.XiaomiCloud().ble_devices())
            self.log_line(f"Mi Home: {len(devs)} BLE")
        except Exception as e:
            self.log_line(f"! {type(e).__name__}: {e}")
        finally:
            self.busy = False

    async def action_quit(self) -> None:
        await self.stop_scanner()
        self.exit()


def ensure_terminal_app() -> None:
    """macOS: Bluetooth only works from Terminal.app (it holds the permission) - relaunch there."""
    if sys.platform != "darwin" or os.environ.get("TERM_PROGRAM") == "Apple_Terminal" or os.environ.get("THERMO_NO_RELAUNCH"):
        return
    print("This window has no Bluetooth access - opening in Terminal.app... / Otwieram w Terminal.app...")
    subprocess.run(["open", "-a", "Terminal", str(HERE / "menu.command")], check=False)
    sys.exit(0)


if __name__ == "__main__":
    ensure_terminal_app()
    ThermoApp().run()
