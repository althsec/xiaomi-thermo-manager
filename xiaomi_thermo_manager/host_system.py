"""Which operating system we run on: Bluetooth pairing works differently on each."""

from __future__ import annotations

import sys
from enum import Enum

MACOS_PLATFORM = "darwin"
WINDOWS_PLATFORM = "win32"


class HostSystem(Enum):
    MACOS = "macos"
    WINDOWS = "windows"
    LINUX = "linux"


def current_host_system() -> HostSystem:
    if sys.platform == MACOS_PLATFORM:
        return HostSystem.MACOS
    if sys.platform == WINDOWS_PLATFORM:
        return HostSystem.WINDOWS
    return HostSystem.LINUX
