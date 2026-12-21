"""Dialogs of the terminal app. Each one returns its result through dismiss(); None means cancelled.

Names can come from devices or Mi Home, so they are always passed to widgets as rich Text (never parsed as
markup - a name like "[/]" would otherwise crash the app or turn into a clickable action) and cleaned first.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static, Switch

from xiaomi_thermo_manager.pvvx.identity import MAX_NAME_BYTES, NAME_ENCODING
from xiaomi_thermo_manager.pvvx.pin import (
    DISABLED_PIN,
    PIN_DIGIT_COUNT,
    FleetPin,
    PinStatus,
    PinVault,
    format_pin,
    parse_pin,
    pin_weakness,
)
from xiaomi_thermo_manager.safe_text import clean

Translations = dict[str, str]

DEFAULT_ADVERTISING_INTERVAL_MS = 2500
DEFAULT_MEASURE_INTERVAL = 4
DEFAULT_ADVERTISING_FORMAT = "bthome2"
SMILEY_OFF = 0
SMILEY_CHOICES = range(1, 8)
ADVERTISING_FORMAT_CHOICES = [("BTHome v2", "bthome2"), ("pvvx", "pvvx"), ("ATC1441", "atc"), ("Mijia", "mijia")]
MASKED_PIN = "•" * PIN_DIGIT_COUNT
PIN_LINE_NAME_WIDTH = 24
BUTTON_SAVE = "save"
BUTTON_OK = "ok"
BUTTON_YES = "yes"
BUTTON_GO = "go"


class PinMode(Enum):
    SHARED = "shared"
    RANDOM_EACH = "random_each"
    DISABLE = "disable"
    FORGET_PAIRING = "forget_pairing"


@dataclass(frozen=True)
class PinChoice:
    mode: PinMode
    new_shared_pin: int | None  # None with SHARED: keep using the saved shared PIN


@dataclass(frozen=True)
class NameRow:
    key: str
    label: str


MODAL_CSS = """
#buttons { height: auto; align-horizontal: right; padding-top: 1; }
#buttons Button { margin-left: 2; }
"""


class SettingsScreen(ModalScreen[dict[str, object] | None]):
    DEFAULT_CSS = (
        MODAL_CSS
        + """
    SettingsScreen { align: center middle; }
    #box { width: 72; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    #grid { grid-size: 2; grid-columns: 32 1fr; grid-rows: auto; height: auto; grid-gutter: 0 1; }
    #grid Label { padding-top: 1; }
    """
    )

    def __init__(self, texts: Translations, who: str, shown: dict[str, object]) -> None:
        super().__init__()
        self.texts, self.who, self.shown = texts, who, shown

    def compose(self) -> ComposeResult:
        texts, shown = self.texts, self.shown
        smileys = [(texts["smiley_off"], SMILEY_OFF)] + [(str(number), number) for number in SMILEY_CHOICES]
        interval = shown.get("adv_interval_ms") or DEFAULT_ADVERTISING_INTERVAL_MS
        with Vertical(id="box"):
            yield Label(Text(texts["set_title"].format(who=self.who), style="bold"))
            with Grid(id="grid"):
                yield Label(texts["s_adv"])
                yield Input(str(int(float(str(interval)))), id="adv_interval_ms", type="number")
                yield Label(texts["s_meas"])
                yield Input(
                    str(shown.get("measure_interval") or DEFAULT_MEASURE_INTERVAL),
                    id="measure_interval",
                    type="integer",
                )
                yield Label(texts["s_type"])
                yield Select(
                    ADVERTISING_FORMAT_CHOICES,
                    value=str(shown.get("adv_type") or DEFAULT_ADVERTISING_FORMAT),
                    allow_blank=False,
                    id="adv_type",
                )
                yield Label(texts["s_comfort"])
                yield Switch(bool(shown.get("comfort")), id="comfort")
                yield Label(texts["s_smiley"])
                yield Select(smileys, value=int(str(shown.get("smiley") or SMILEY_OFF)), allow_blank=False, id="smiley")
                yield Label(texts["s_batt"])
                yield Switch(bool(shown.get("show_battery")), id="show_battery")
                yield Label(texts["s_f"])
                yield Switch(bool(shown.get("fahrenheit")), id="fahrenheit")
                yield Label(texts["s_enc"])
                yield Switch(bool(shown.get("encrypted")), id="encrypted")
            with Horizontal(id="buttons"):
                yield Button(texts["cancel"], id="cancel")
                yield Button(texts["save_send"], variant="primary", id=BUTTON_SAVE)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != BUTTON_SAVE:
            self.dismiss(None)
            return
        try:
            values: dict[str, object] = {
                "adv_interval_ms": float(self.query_one("#adv_interval_ms", Input).value),
                "measure_interval": int(self.query_one("#measure_interval", Input).value),
                "adv_type": self.query_one("#adv_type", Select).value,
                "comfort": self.query_one("#comfort", Switch).value,
                "smiley": int(str(self.query_one("#smiley", Select).value)),
                "show_battery": self.query_one("#show_battery", Switch).value,
                "fahrenheit": self.query_one("#fahrenheit", Switch).value,
                "encrypted": self.query_one("#encrypted", Switch).value,
            }
        except ValueError:
            self.notify("?", severity="error")
            return
        self.dismiss(values)


class NamesScreen(ModalScreen[dict[str, str] | None]):
    """Returns {row key: new name} for every row the user filled in."""

    DEFAULT_CSS = (
        MODAL_CSS
        + """
    NamesScreen { align: center middle; }
    #box { width: 70; height: auto; max-height: 90%; border: thick $accent; background: $surface; padding: 1 2; }
    .row { height: auto; }
    .row Label { width: 26; padding-top: 1; }
    .row Input { width: 1fr; }
    """
    )

    def __init__(self, texts: Translations, title: str, rows: list[NameRow]) -> None:
        super().__init__()
        self.texts, self.title_text, self.rows = texts, title, rows

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="box"):
            yield Label(Text(self.title_text, style="bold"))
            for index, row in enumerate(self.rows):
                with Horizontal(classes="row"):
                    yield Label(Text(clean(row.label)))
                    yield Input(placeholder=clean(row.label), id=f"name{index}", max_length=MAX_NAME_BYTES)
            with Horizontal(id="buttons"):
                yield Button(self.texts["cancel"], id="cancel")
                yield Button(self.texts["ok"], variant="primary", id=BUTTON_OK)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != BUTTON_OK:
            self.dismiss(None)
            return
        names: dict[str, str] = {}
        for index, row in enumerate(self.rows):
            name = self.query_one(f"#name{index}", Input).value.strip()
            if not name:
                continue
            if len(name.encode(NAME_ENCODING)) > MAX_NAME_BYTES:
                self.notify(f"'{clean(name)}' > {MAX_NAME_BYTES} bytes", severity="error", markup=False)
                return
            names[row.key] = name
        self.dismiss(names)


class ConfirmScreen(ModalScreen[str | None]):
    """Returns the input's text (or an empty string when there is no input); None when cancelled."""

    DEFAULT_CSS = (
        MODAL_CSS
        + """
    ConfirmScreen { align: center middle; }
    #box { width: 80; height: auto; border: thick $accent; background: $surface; padding: 1 2; }
    """
    )

    def __init__(self, texts: Translations, title: str, text: str, input_value: str | None = None) -> None:
        super().__init__()
        self.texts, self.title_text, self.text, self.input_value = texts, title, text, input_value

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Label(Text(self.title_text, style="bold"))
            yield Static(self.text)
            if self.input_value is not None:
                yield Input(self.input_value, id="value")
            with Horizontal(id="buttons"):
                yield Button(self.texts["no"], id="no")
                yield Button(self.texts["yes"], variant="primary", id=BUTTON_YES)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != BUTTON_YES:
            self.dismiss(None)
        else:
            self.dismiss(self.query_one("#value", Input).value if self.input_value is not None else "")


class PinScreen(ModalScreen[PinChoice | None]):
    """Shared PIN (default), random per thermometer, removal, or 'pair again' after removing a system pairing.

    A new shared PIN is typed twice into password fields; trivial PINs are refused. With a saved shared PIN the
    fields may stay empty to put the saved one on the selected thermometers. `only_shared` is used before
    flashing, when a shared PIN has to exist first.
    """

    DEFAULT_CSS = (
        MODAL_CSS
        + """
    PinScreen { align: center middle; }
    #box { width: 90; height: auto; border: thick $warning; background: $surface; padding: 1 2; }
    .pin_row { height: auto; padding-top: 1; }
    .pin_row Label { width: 26; padding-top: 1; }
    #hint { padding-top: 1; color: $text-muted; }
    #warning { padding-top: 1; color: $warning; }
    """
    )

    def __init__(self, texts: Translations, who: str, *, only_shared: bool = False) -> None:
        super().__init__()
        self.texts, self.who, self.only_shared = texts, who, only_shared
        self.has_saved_shared = FleetPin().load() is not None

    def compose(self) -> ComposeResult:
        texts = self.texts
        modes = [(texts["pin_mode_shared"], PinMode.SHARED.value)]
        if not self.only_shared:
            modes += [
                (texts["pin_mode_random"], PinMode.RANDOM_EACH.value),
                (texts["pin_mode_disable"], PinMode.DISABLE.value),
                (texts["pin_mode_forget"], PinMode.FORGET_PAIRING.value),
            ]
        title = texts["pin_set_first"] if self.only_shared else texts["pin_title"].format(who=self.who)
        with Vertical(id="box"):
            yield Label(Text(title, style="bold"))
            yield Label(texts["pin_mode"])
            yield Select(modes, value=PinMode.SHARED.value, allow_blank=False, id="mode")
            with Horizontal(classes="pin_row"):
                yield Label(texts["pin_input"])
                yield Input(password=True, max_length=PIN_DIGIT_COUNT, restrict=r"[0-9]*", id="pin")
            with Horizontal(classes="pin_row"):
                yield Label(texts["pin_repeat"])
                yield Input(password=True, max_length=PIN_DIGIT_COUNT, restrict=r"[0-9]*", id="pin_again")
            yield Static(texts["pin_keep_saved"] if self.has_saved_shared else texts["pin_rules"], id="hint")
            yield Static(texts["pin_warning"], id="warning")
            with Horizontal(id="buttons"):
                yield Button(texts["cancel"], id="cancel")
                yield Button(texts["yes"], variant="warning", id=BUTTON_GO)

    def on_select_changed(self, event: Select.Changed) -> None:
        is_shared = event.value == PinMode.SHARED.value
        for field_id in ("#pin", "#pin_again"):
            self.query_one(field_id, Input).disabled = not is_shared

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != BUTTON_GO:
            self.dismiss(None)
            return
        mode = PinMode(str(self.query_one("#mode", Select).value))
        if mode != PinMode.SHARED:
            self.dismiss(PinChoice(mode, None))
            return
        first, second = self.query_one("#pin", Input).value, self.query_one("#pin_again", Input).value
        if not first and not second and self.has_saved_shared:
            self.dismiss(PinChoice(PinMode.SHARED, None))
            return
        pin = parse_pin(first)
        if pin is None or pin == DISABLED_PIN:
            self.notify(self.texts["pin_invalid"], severity="error")
            return
        weakness = pin_weakness(pin)
        if weakness is not None:
            self.notify(self.texts["pin_weak_" + weakness.value], severity="error")
            return
        if parse_pin(second) != pin:
            self.notify(self.texts["pin_mismatch"], severity="error")
            return
        self.dismiss(PinChoice(PinMode.SHARED, pin))


@dataclass(frozen=True)
class PinRevealRow:
    name: str
    mac: str


class PinRevealScreen(ModalScreen[None]):
    """The shared PIN and per-thermometer PIN states; masked until the user flips the switch (sessions may be
    streamed or recorded)."""

    DEFAULT_CSS = """
    PinRevealScreen { align: center middle; }
    #box { width: 70; height: auto; max-height: 90%; border: thick $accent; background: $surface; padding: 1 2; }
    #toggle_row { height: auto; padding-bottom: 1; }
    #toggle_row Label { padding: 1 1 0 0; }
    .pin_line { height: 1; }
    #buttons { height: auto; align-horizontal: right; padding-top: 1; }
    """

    def __init__(self, texts: Translations, rows: list[PinRevealRow]) -> None:
        super().__init__()
        self.texts, self.rows = texts, rows

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="box"):
            yield Label(Text(self.texts["reveal_title"], style="bold"))
            with Horizontal(id="toggle_row"):
                yield Label(self.texts["reveal_show"])
                yield Switch(value=False, id="show")
            yield Static(id="shared_line", classes="pin_line")
            for index in range(len(self.rows)):
                yield Static(id=f"line{index}", classes="pin_line")
            with Horizontal(id="buttons"):
                yield Button(self.texts["close"], variant="primary", id="close")

    def on_mount(self) -> None:
        self.show_pin_lines(is_revealed=False)

    def on_switch_changed(self, event: Switch.Changed) -> None:
        self.show_pin_lines(is_revealed=event.value)

    def show_pin_lines(self, *, is_revealed: bool) -> None:
        shared = FleetPin().load()
        shared_line = Text(f"{self.texts['reveal_shared']:{PIN_LINE_NAME_WIDTH}}", style="bold")
        if shared is None:
            shared_line.append(self.texts["pin_unknown"], style="dim")
        else:
            shared_line.append(format_pin(shared) if is_revealed else MASKED_PIN, style="bold green")
        self.query_one("#shared_line", Static).update(shared_line)
        vault = PinVault()
        for index, row in enumerate(self.rows):
            stored = vault.load(row.mac) if row.mac else None
            line = Text(f"{clean(row.name):{PIN_LINE_NAME_WIDTH}}")
            if stored is None or stored.status == PinStatus.DISABLED:
                line.append(self.texts["pin_disabled"] if stored else self.texts["pin_unknown"], style="dim")
            else:
                line.append(format_pin(stored.pin) if is_revealed else MASKED_PIN, style="bold green")
                if stored.status == PinStatus.UNCONFIRMED:
                    previous = format_pin(stored.previous_pin) if is_revealed else MASKED_PIN
                    line.append("  " + self.texts["reveal_previous"].format(pin=previous), style="yellow")
            self.query_one(f"#line{index}", Static).update(line)

    def on_button_pressed(self, _: Button.Pressed) -> None:
        self.dismiss(None)
