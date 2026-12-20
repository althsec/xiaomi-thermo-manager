from __future__ import annotations

import keyring
import pytest

from tests.test_pin import MemoryKeyring
from xiaomi_thermo_manager.pvvx.pin import PIN_KEYRING_SERVICE, PinStatus, PinVault
from xiaomi_thermo_manager.secret_store import delete_secret, legacy_service_for, read_secret
from xiaomi_thermo_manager.xiaomi.cloud import KEYRING_SERVICE, KEYRING_SESSION_ENTRY

MAC = "A4:C1:38:12:34:56"
STORED_PIN = '{"pin": 123456, "previous_pin": 0, "is_confirmed": true}'


@pytest.fixture
def store() -> MemoryKeyring:
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    return backend


def test_legacy_names_are_the_pre_rename_ones() -> None:
    assert legacy_service_for(PIN_KEYRING_SERVICE) == "xiaomi-thermo-pvvx-pin"
    assert legacy_service_for(KEYRING_SERVICE) == "xiaomi-thermo-pvvx"


def test_pin_saved_under_the_old_name_is_moved(store: MemoryKeyring) -> None:
    store.set_password("xiaomi-thermo-pvvx-pin", MAC, STORED_PIN)
    assert PinVault().status(MAC) == PinStatus.ENABLED
    assert store.entries == {(PIN_KEYRING_SERVICE, MAC): STORED_PIN}


def test_new_entry_wins_over_the_old_one(store: MemoryKeyring) -> None:
    store.set_password("xiaomi-thermo-pvvx", KEYRING_SESSION_ENTRY, "old")
    store.set_password(KEYRING_SERVICE, KEYRING_SESSION_ENTRY, "new")
    assert read_secret(KEYRING_SERVICE, KEYRING_SESSION_ENTRY) == "new"


def test_delete_removes_both_names(store: MemoryKeyring) -> None:
    store.set_password("xiaomi-thermo-pvvx", KEYRING_SESSION_ENTRY, "old")
    store.set_password(KEYRING_SERVICE, KEYRING_SESSION_ENTRY, "new")
    delete_secret(KEYRING_SERVICE, KEYRING_SESSION_ENTRY)
    assert store.entries == {}
