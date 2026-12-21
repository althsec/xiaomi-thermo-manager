from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FIRMWARE_DIR = PROJECT_ROOT / "firmware"
PVVX_FIRMWARE = FIRMWARE_DIR / "ATC_v59.bin"
SIGNED_ORIGINAL_FIRMWARE = FIRMWARE_DIR / "Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin"
XIAOMI_SIGNATURE_BLOCK = FIRMWARE_DIR / "sign_2.1.1_0159c.bin"
FIRMWARE_DOWNLOAD_SCRIPT = FIRMWARE_DIR / "download.sh"

SETTINGS_FILE = PROJECT_ROOT / "config.json"
OWNED_DEVICES_FILE = PROJECT_ROOT / "my_devices.json"
HISTORY_FILE = PROJECT_ROOT / "devices.jsonl"
UI_PREFERENCES_FILE = PROJECT_ROOT / "ui.json"
# Which thermometers this computer has paired with. Per machine: never copy it to another computer.
PAIRING_STATE_FILE = PROJECT_ROOT / "pairing.json"
LAUNCHER_SCRIPT = PROJECT_ROOT / "menu.command"

LOGS_DIR = PROJECT_ROOT / "logs"
IDENTIFY_MAPPING_FILE = LOGS_DIR / "identify.json"
SMOKE_TEST_REPORT = LOGS_DIR / "tui_smoke.json"
APP_LOG_FILE = LOGS_DIR / "app.log"

# Older versions wrote every Mi token and bindkey here in plain text; it is deleted whenever the cloud is used.
LEGACY_SECRETS_DIR = PROJECT_ROOT / "secrets"
LEGACY_CLOUD_DEVICE_CACHE = LEGACY_SECRETS_DIR / "cloud_devices.json"
