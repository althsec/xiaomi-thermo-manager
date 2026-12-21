"""Secrets stay in the keyring, local files are private, and the Xiaomi client cannot hang or over-share."""

from __future__ import annotations

import ast
import inspect
import os
import stat
from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend

from tests.test_pin import MemoryKeyring
from xiaomi_thermo_manager import private_files
from xiaomi_thermo_manager.private_files import append_private_line, ensure_private_directory, write_private_text
from xiaomi_thermo_manager.secret_store import InsecureKeyringError, read_secret, write_secret
from xiaomi_thermo_manager.xiaomi import cloud
from xiaomi_thermo_manager.xiaomi.cloud import CloudDevice, QrLoginPrompt, XiaomiCloud

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
MINIMUM_HTTP_CALLS = 7


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


class PlaintextKeyring(KeyringBackend):
    """Looks like keyrings.alt's plain-file backend to the check."""

    priority = 1

    def __init__(self) -> None:
        """A stand-in: no keyring backend set-up needed."""

    def get_password(self, service: str, username: str) -> str | None:
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        raise AssertionError("a secret reached the plain-text backend")

    def delete_password(self, service: str, username: str) -> None:
        pass


PlaintextKeyring.__module__ = "keyrings.alt.file"


class Chainer(MemoryKeyring):
    def __init__(self, backends: list[KeyringBackend]) -> None:
        super().__init__()
        self.backends = backends


def test_plain_text_keyring_is_refused() -> None:
    keyring.set_keyring(PlaintextKeyring())
    with pytest.raises(InsecureKeyringError):
        write_secret("xiaomi-thermo-manager", "xiaomi-session", "pass-token")
    with pytest.raises(InsecureKeyringError):
        read_secret("xiaomi-thermo-manager", "xiaomi-session")


def test_plain_text_keyring_inside_a_chain_is_refused() -> None:
    keyring.set_keyring(Chainer([MemoryKeyring(), PlaintextKeyring()]))
    with pytest.raises(InsecureKeyringError):
        write_secret("xiaomi-thermo-manager", "xiaomi-session", "pass-token")


@posix_only
def test_private_files_are_user_only_and_replaced_whole(tmp_path: Path) -> None:
    target = tmp_path / "my_devices.json"
    target.write_text("{}")
    target.chmod(0o644)
    write_private_text(target, '{"a": 1}')
    assert target.read_text() == '{"a": 1}'
    assert mode_of(target) == private_files.PRIVATE_FILE_MODE
    assert [entry.name for entry in tmp_path.iterdir()] == ["my_devices.json"]  # no temporary files left


@posix_only
def test_appended_logs_and_log_directories_are_private(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir(mode=0o755)
    ensure_private_directory(logs)
    assert mode_of(logs) == private_files.PRIVATE_DIRECTORY_MODE
    log_file = logs / "app.log"
    log_file.write_text("old\n")
    log_file.chmod(0o644)
    append_private_line(log_file, "new")
    assert log_file.read_text() == "old\nnew\n"
    assert mode_of(log_file) == private_files.PRIVATE_FILE_MODE


def test_every_xiaomi_request_has_a_timeout() -> None:
    tree = ast.parse(inspect.getsource(cloud))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"get", "post"}
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "http"
    ]
    assert len(calls) >= MINIMUM_HTTP_CALLS
    assert all(any(keyword.arg == "timeout" for keyword in call.keywords) for call in calls)


def test_device_list_goes_to_no_file_and_old_cache_is_deleted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old_cache = tmp_path / "secrets" / "cloud_devices.json"
    old_cache.parent.mkdir()
    old_cache.write_text('[{"token": "00112233445566778899aabb"}]')
    monkeypatch.setattr(cloud, "LEGACY_SECRETS_DIR", old_cache.parent)
    monkeypatch.setattr(cloud, "LEGACY_CLOUD_DEVICE_CACHE", old_cache)
    asked_regions: list[str] = []
    client = XiaomiCloud()
    client.session = {"userId": "42"}
    monkeypatch.setattr(client, "refresh", lambda: None)
    monkeypatch.setattr(client, "save_session", lambda: None)

    def home_ids(region: str) -> list[tuple[int, int]]:
        asked_regions.append(region)
        return [(1, 42)]

    def result_of(_: str, path: str, __: dict[str, object]) -> dict[str, object]:
        if path == cloud.ENDPOINT_HOME_DEVICES:
            return {"device_info": [{"did": "blt.3.abc", "mac": "a4:c1:38:00:00:01", "token": "aa" * 12}]}
        return {"beaconkey": "bb" * 16}

    monkeypatch.setattr(client, "home_ids", home_ids)
    monkeypatch.setattr(client, "result_of", result_of)

    devices = client.ble_devices()

    assert devices == [CloudDevice("de", None, None, "blt.3.abc", "A4:C1:38:00:00:01", "aa" * 12, "bb" * 16)]
    assert asked_regions == ["de"]  # the session is not sent to every other region once devices are found
    assert not old_cache.exists() and not old_cache.parent.exists()
    assert list(tmp_path.iterdir()) == []


class FakeResponse:
    def __init__(self, text: str = "", content: bytes = b"", status_code: int = 200) -> None:
        self.text, self.content, self.status_code = text, content, status_code


class QrServer:
    def get(self, url: str, **kwargs: object) -> FakeResponse:
        assert "timeout" in kwargs
        if url == cloud.QR_LOGIN_URL:
            return FakeResponse('&&&START&&&{"qr": "https://qr", "loginUrl": "https://l", "lp": "https://lp"}')
        if url == "https://qr":
            return FakeResponse(content=b"png")
        return FakeResponse(status_code=500)


@posix_only
def test_qr_image_is_private_and_deleted_even_when_login_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[Path] = []
    modes: list[tuple[int, int]] = []
    monkeypatch.setattr(cloud, "QR_RETRY_PAUSE_SECONDS", 0)

    def show_qr(prompt: QrLoginPrompt) -> None:
        shown.append(prompt.image_path)
        modes.append((mode_of(prompt.image_path), mode_of(prompt.image_path.parent)))

    client = XiaomiCloud()
    client.http = QrServer()  # type: ignore[assignment]
    with pytest.raises(TimeoutError):
        client.login_with_qr(show_qr, timeout_seconds=0)
    assert modes == [(0o600, 0o700)]
    assert not shown[0].exists() and not shown[0].parent.exists()
