"""OS keyring access. Entries saved under the project's old name are moved to the new one on first read.

The keyring holds the Xiaomi session (equivalent to the whole Mi Home account) and the thermometer PINs, so a
backend that stores them in a plain file is refused instead of used silently. On Linux without a desktop that
means installing a Secret Service (gnome-keyring or KWallet), not `keyrings.alt`.
"""

from __future__ import annotations

import contextlib

import keyring
import keyring.errors
from keyring.backend import KeyringBackend

SERVICE_PREFIX = "xiaomi-thermo-manager"
LEGACY_SERVICE_PREFIX = "xiaomi-thermo-pvvx"

# (module, class) of backends that keep secrets readable on disk or do not keep them at all.
INSECURE_BACKENDS = frozenset(
    {
        ("keyrings.alt.file", "PlaintextKeyring"),
        ("keyring.backends.null", "Keyring"),
    }
)


class InsecureKeyringError(RuntimeError):
    pass


def backends_in_use(backend: KeyringBackend) -> list[KeyringBackend]:
    """The chainer backend tries several keyrings in turn; every one of them has to be safe."""
    inner = getattr(backend, "backends", None)
    if isinstance(inner, list):
        return [found for nested in inner for found in backends_in_use(nested)]
    return [backend]


def ensure_secure_keyring() -> None:
    for backend in backends_in_use(keyring.get_keyring()):
        kind = (type(backend).__module__, type(backend).__name__)
        if kind in INSECURE_BACKENDS:
            raise InsecureKeyringError(
                f"refusing to store secrets with {kind[0]}.{kind[1]} (plain file or no storage) - use the macOS "
                "Keychain, Windows Credential Manager or a Linux Secret Service (gnome-keyring / KWallet)"
            )


def legacy_service_for(service: str) -> str:
    return service.replace(SERVICE_PREFIX, LEGACY_SERVICE_PREFIX, 1)


def read_secret(service: str, entry: str) -> str | None:
    ensure_secure_keyring()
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
    ensure_secure_keyring()
    keyring.set_password(service, entry, value)


def delete_secret(service: str, entry: str) -> None:
    delete_quietly(service, entry)
    delete_quietly(legacy_service_for(service), entry)


def delete_quietly(service: str, entry: str) -> None:
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(service, entry)
