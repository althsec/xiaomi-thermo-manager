from __future__ import annotations

import pytest

from xiaomi_thermo_manager import clipboard
from xiaomi_thermo_manager.clipboard import secret_on_clipboard

SECRET = "123456"


class FakeClipboard:
    def __init__(self, *, works: bool = True) -> None:
        self.text = "something the user copied"
        self.works = works

    def copy(self, text: str) -> bool:
        if self.works:
            self.text = text
        return self.works

    def read(self) -> str | None:
        return self.text


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeClipboard:
    board = FakeClipboard()
    monkeypatch.setattr(clipboard, "copy_text", board.copy)
    monkeypatch.setattr(clipboard, "read_text", board.read)
    return board


def test_secret_is_on_clipboard_only_while_waiting(fake: FakeClipboard) -> None:
    with secret_on_clipboard(SECRET) as is_copied:
        assert is_copied
        assert fake.text == SECRET
    assert fake.text == "something the user copied"


def test_something_copied_meanwhile_is_left_alone(fake: FakeClipboard) -> None:
    with secret_on_clipboard(SECRET):
        fake.text = "user copied this meanwhile"
    assert fake.text == "user copied this meanwhile"


def test_clipboard_is_cleared_even_when_pairing_fails(fake: FakeClipboard) -> None:
    with pytest.raises(TimeoutError), secret_on_clipboard(SECRET):
        raise TimeoutError
    assert fake.text == "something the user copied"


def test_no_clipboard_tool_means_nothing_copied(monkeypatch: pytest.MonkeyPatch) -> None:
    board = FakeClipboard(works=False)
    monkeypatch.setattr(clipboard, "copy_text", board.copy)
    monkeypatch.setattr(clipboard, "read_text", board.read)
    with secret_on_clipboard(SECRET) as is_copied:
        assert not is_copied
    assert board.text == "something the user copied"


def test_clipboard_with_trailing_newline_still_counts_as_ours(fake: FakeClipboard) -> None:
    with secret_on_clipboard(SECRET):
        fake.text = SECRET + "\r\n"
    assert fake.text == "something the user copied"
