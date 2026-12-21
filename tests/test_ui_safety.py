"""Names are shown as plain text (never markup), and the PIN dialog refuses weak or mistyped shared PINs."""

from __future__ import annotations

import keyring
import pytest
from textual.app import App, ComposeResult
from textual.widgets import Button, Input, Label

from tests.test_pin import MemoryKeyring
from xiaomi_thermo_manager.ui.i18n import TRANSLATIONS, Language
from xiaomi_thermo_manager.ui.screens import NameRow, NamesScreen, PinChoice, PinMode, PinScreen

TEXTS = TRANSLATIONS[Language.ENGLISH]
HOSTILE_NAMES = ["Temp [/]", "[@click=app.quit]Kuchnia", "Temp [Salon]", "[link=https://x]y[/link]"]
TERMINAL_SIZE = (120, 40)  # the PIN dialog is 90 columns wide


@pytest.fixture(autouse=True)
def memory_keyring() -> None:
    keyring.set_keyring(MemoryKeyring())


class Host(App[None]):
    def compose(self) -> ComposeResult:
        yield Label("host")


async def test_hostile_names_render_literally_without_crashing() -> None:
    app = Host()
    async with app.run_test(size=TERMINAL_SIZE) as pilot:
        rows = [NameRow(str(index), f"{index}  ({name})") for index, name in enumerate(HOSTILE_NAMES, 1)]
        await app.push_screen(NamesScreen(TEXTS, "names", rows))
        await pilot.pause()
        shown = [str(label.render()) for label in app.screen.query(Label)]
        for name in HOSTILE_NAMES:
            assert any(name in text for text in shown)


async def choose(pin: str, again: str) -> PinChoice | None:
    results: list[PinChoice | None] = []
    app = Host()
    async with app.run_test(size=TERMINAL_SIZE) as pilot:
        await app.push_screen(PinScreen(TEXTS, "all"), results.append)
        await pilot.pause()
        app.screen.query_one("#pin", Input).value = pin
        app.screen.query_one("#pin_again", Input).value = again
        app.screen.query_one("#go", Button).press()
        await pilot.pause()
    return results[0] if results else None


async def test_weak_shared_pin_is_refused() -> None:
    assert await choose("123456", "123456") is None


async def test_mistyped_repeat_is_refused() -> None:
    assert await choose("482915", "482951") is None


async def test_good_shared_pin_is_accepted() -> None:
    assert await choose("482915", "482915") == PinChoice(PinMode.SHARED, 482_915)
