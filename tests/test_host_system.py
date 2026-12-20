from __future__ import annotations

import sys

import pytest

from xiaomi_thermo_manager.fleet.operations import PAIRING_INSTRUCTIONS
from xiaomi_thermo_manager.host_system import HostSystem, current_host_system
from xiaomi_thermo_manager.ui.i18n import TRANSLATIONS, Language


@pytest.mark.parametrize(
    ("platform", "expected"), [("darwin", HostSystem.MACOS), ("win32", HostSystem.WINDOWS), ("linux", HostSystem.LINUX)]
)
def test_platform_is_recognised(platform: str, expected: HostSystem, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    assert current_host_system() == expected


@pytest.mark.parametrize("language", list(Language))
def test_every_system_has_pairing_texts(language: Language) -> None:
    for system in HostSystem:
        assert TRANSLATIONS[language]["pin_after_" + system.value]
        assert "{names}" in TRANSLATIONS[language]["pin_pairing_hint_" + system.value]
        assert PAIRING_INSTRUCTIONS[system]
