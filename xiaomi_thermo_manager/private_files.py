"""Files holding the user's device list, history and logs: readable by the user only, and replaced atomically
so that a reader (the terminal app polls them) never sees half-written JSON."""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path

PRIVATE_FILE_MODE = 0o600
PRIVATE_DIRECTORY_MODE = 0o700
TEXT_ENCODING = "utf-8"
IS_POSIX = os.name == "posix"


def ensure_private_directory(path: Path) -> None:
    path.mkdir(mode=PRIVATE_DIRECTORY_MODE, parents=True, exist_ok=True)
    if IS_POSIX:
        path.chmod(PRIVATE_DIRECTORY_MODE)


def write_private_text(path: Path, text: str) -> None:
    """Write next to the target, then rename into place (atomic on the same file system)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding=TEXT_ENCODING) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if IS_POSIX:
            temporary.chmod(PRIVATE_FILE_MODE)
        temporary.replace(path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            temporary.unlink()
        raise


def append_private_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, PRIVATE_FILE_MODE)
    with os.fdopen(descriptor, "a", encoding=TEXT_ENCODING) as handle:
        if IS_POSIX:
            os.fchmod(handle.fileno(), PRIVATE_FILE_MODE)
        handle.write(line + "\n")


def read_text(path: Path) -> str:
    return path.read_text(encoding=TEXT_ENCODING)
