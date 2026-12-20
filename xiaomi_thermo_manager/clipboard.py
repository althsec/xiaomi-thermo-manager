"""System clipboard, used to hand a thermometer's PIN to the OS pairing dialog without showing it on screen."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager

from xiaomi_thermo_manager.host_system import HostSystem, current_host_system

TEXT_ENCODING = "utf-8"
EMPTY = ""

COPY_COMMANDS: dict[HostSystem, list[list[str]]] = {
    HostSystem.MACOS: [["pbcopy"]],
    HostSystem.WINDOWS: [["clip"]],
    HostSystem.LINUX: [["wl-copy"], ["xclip", "-selection", "clipboard"]],
}
PASTE_COMMANDS: dict[HostSystem, list[list[str]]] = {
    HostSystem.MACOS: [["pbpaste"]],
    HostSystem.WINDOWS: [["powershell", "-NoProfile", "-Command", "Get-Clipboard"]],
    HostSystem.LINUX: [["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"]],
}


def first_available(commands: list[list[str]]) -> list[str] | None:
    return next((command for command in commands if shutil.which(command[0])), None)


def copy_text(text: str) -> bool:
    """The text goes through stdin, never the command line, so it does not show up in the process list."""
    command = first_available(COPY_COMMANDS[current_host_system()])
    if command is None:
        return False
    return subprocess.run(command, input=text.encode(TEXT_ENCODING), check=False).returncode == 0


def read_text() -> str | None:
    command = first_available(PASTE_COMMANDS[current_host_system()])
    if command is None:
        return None
    result = subprocess.run(command, capture_output=True, check=False)
    return result.stdout.decode(TEXT_ENCODING, errors="replace") if result.returncode == 0 else None


@contextmanager
def secret_on_clipboard(secret: str) -> Iterator[bool]:
    """Yields whether the copy worked; afterwards puts back what was there, unless the user copied something else."""
    previous = read_text()
    copied = copy_text(secret)
    try:
        yield copied
    finally:
        current = read_text()
        if copied and current is not None and current.strip() == secret:
            copy_text(previous or EMPTY)
