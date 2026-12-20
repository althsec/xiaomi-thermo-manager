from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

FIRMWARE_DIR = PROJECT_ROOT / "firmware"
PVVX_FIRMWARE = FIRMWARE_DIR / "ATC_v59.bin"
SIGNED_ORIGINAL_FIRMWARE = FIRMWARE_DIR / "Original_OTA_Xiaomi_LYWSD03MMC_v2.1.1_0159c.bin"
XIAOMI_SIGNATURE_BLOCK = FIRMWARE_DIR / "sign_2.1.1_0159c.bin"

SETTINGS_FILE = PROJECT_ROOT / "config.json"
OWNED_DEVICES_FILE = PROJECT_ROOT / "my_devices.json"
HISTORY_FILE = PROJECT_ROOT / "devices.jsonl"
UI_PREFERENCES_FILE = PROJECT_ROOT / "ui.json"
LAUNCHER_SCRIPT = PROJECT_ROOT / "menu.command"

LOGS_DIR = PROJECT_ROOT / "logs"
IDENTIFY_MAPPING_FILE = LOGS_DIR / "identify.json"
SMOKE_TEST_REPORT = LOGS_DIR / "tui_smoke.json"
APP_LOG_FILE = LOGS_DIR / "app.log"

SECRETS_DIR = PROJECT_ROOT / "secrets"
CLOUD_DEVICE_CACHE = SECRETS_DIR / "cloud_devices.json"
