"""Showing text that came from outside the program.

Bluetooth names, Device Information strings and Mi Home names are chosen by whoever sends them: any device in
radio range can advertise any name, and a thermometer that someone reflashed can report anything as its
"hardware revision". Such text is printed, logged and put into error messages only through these helpers, so it
cannot move the terminal cursor, fake a log line, carry markup or run on for hundreds of characters.

`quoted()` also wraps it in single angle quotation marks (U+2039 ... U+203A) that the text itself can never
contain: whoever reads a log - a person or an AI agent driving the CLI - can always tell where device-supplied
text starts and ends.
"""

from __future__ import annotations

DEVICE_TEXT_LIMIT = 40
ERROR_TEXT_LIMIT = 300
REPLACEMENT = "?"
ELLIPSIS = "…"
OPEN_MARK = "\u2039"  # single left-pointing angle quotation mark
CLOSE_MARK = "\u203a"  # single right-pointing angle quotation mark


def printable(text: str) -> str:
    """One line with nothing a terminal would act on: control and invisible format characters become '?'."""
    return "".join(character if character.isprintable() else REPLACEMENT for character in text)


def clean(value: object, limit: int = DEVICE_TEXT_LIMIT) -> str:
    text = printable("" if value is None else str(value))
    return text if len(text) <= limit else text[: limit - 1] + ELLIPSIS


def quoted(value: object, limit: int = DEVICE_TEXT_LIMIT) -> str:
    text = clean(value, limit).replace(OPEN_MARK, REPLACEMENT).replace(CLOSE_MARK, REPLACEMENT)
    return OPEN_MARK + text + CLOSE_MARK


def error_text(error: BaseException) -> str:
    """An exception for the log: its message may quote a device, so it is cleaned and cut like device text."""
    return clean(f"{type(error).__name__}: {error}", ERROR_TEXT_LIMIT)
