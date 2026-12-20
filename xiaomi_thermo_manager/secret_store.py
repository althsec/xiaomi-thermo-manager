"""OS keyring access. Entries saved under the project's old name are moved to the new one on first read."""

from __future__ import annotations

import contextlib

import keyring
import keyring.errors

SERVICE_PREFIX = "xiaomi-thermo-manager"
LEGACY_SERVICE_PREFIX = "xiaomi-thermo-pvvx"


def legacy_service_for(service: str) -> str:
    return service.replace(SERVICE_PREFIX, LEGACY_SERVICE_PREFIX, 1)


def read_secret(service: str, entry: str) -> str | None:
    value = keyring.get_password(service, entry)
    if value is not None:
        return value
    legacy_service = legacy_service_for(service)
    legacy_value = keyring.get_password(legacy_service, entry)
    if legacy_value is None:
        return None
    keyring.set_password(service, entry, legacy_value)
    # Only drop the old copy once the new one reads back the same.
    if keyring.get_password(service, entry) == legacy_value:
        delete_quietly(legacy_service, entry)
    return legacy_value


def write_secret(service: str, entry: str, value: str) -> None:
    keyring.set_password(service, entry, value)


def delete_secret(service: str, entry: str) -> None:
    delete_quietly(service, entry)
    delete_quietly(legacy_service_for(service), entry)


def delete_quietly(service: str, entry: str) -> None:
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(service, entry)
