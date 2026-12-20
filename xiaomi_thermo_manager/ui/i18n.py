"""Every user-visible text of the terminal app, in English and Polish."""

from __future__ import annotations

import json
import locale
import os
from enum import Enum

from xiaomi_thermo_manager.paths import UI_PREFERENCES_FILE

LANGUAGE_KEY = "lang"
POLISH_LOCALE_PREFIX = "pl"


class Language(Enum):
    ENGLISH = "en"
    POLISH = "pl"

    def other(self) -> Language:
        return Language.ENGLISH if self == Language.POLISH else Language.POLISH


TRANSLATIONS: dict[Language, dict[str, str]] = {
    Language.ENGLISH: {
        "title": "Xiaomi Thermo Manager",
        "col_sel": " ",
        "col_name": "Name",
        "col_temp": "Temp",
        "col_hum": "Humidity",
        "col_batt": "Battery",
        "col_rssi": "Signal",
        "col_hw": "Hardware",
        "col_fw": "Firmware",
        "col_ver": "Version",
        "col_pin": "PIN",
        "col_mac": "MAC",
        "col_seen": "Seen",
        "stock": "Xiaomi (stock)",
        "pin_enabled": "🔒 on",
        "pin_disabled": "off",
        "pin_unconfirmed": "⚠ unconfirmed",
        "pin_unknown": "—",
        "pin_title": "Connection PIN for: {who}",
        "pin_mode": "What to do",
        "pin_mode_random": "Random PIN, different for each",
        "pin_mode_shared": "One PIN for all selected",
        "pin_mode_disable": "Remove the PIN",
        "pin_input": "PIN (6 digits)",
        "pin_warning": "Without the PIN nobody can connect (change settings, name, firmware). Readings for Home "
        "Assistant keep working.\n"
        "PINs are stored in the Keychain - Shift+P shows them. The first connection afterwards makes macOS ask for the "
        "PIN once.\n"
        "A lost PIN can only be undone by opening the thermometer (wired flasher).",
        "pin_invalid": "The PIN must be exactly 6 digits, not 000000.",
        "pin_no_mac": "no MAC known - press v first",
        "pin_outcome_saved": "PIN saved",
        "pin_outcome_unchanged": "PIN already set",
        "pin_outcome_flash_error": "device could not save it - old PIN kept",
        "pin_outcome_no_reply": "no reply - PIN uncertain, both kept in Keychain",
        "pin_outcome_unknown_reply": "unexpected reply - PIN uncertain",
        "pin_disabled_done": "PIN removed",
        "pin_after_macos": "Done. On the next connection macOS asks for the pairing code once - "
        "Shift+P shows the PINs.",
        "pin_after_windows": "Done. Now pair each thermometer once in Settings → Bluetooth & devices → Add device, "
        "typing its PIN (Shift+P). Remove the old entry first if it is there.",
        "pin_after_linux": "Done. On the next connection the desktop Bluetooth asks for the PIN once; without a "
        "desktop pair once with bluetoothctl (remove <MAC>, then pair <MAC>) - Shift+P shows the PINs.",
        "pin_pairing_hint_macos": "{names}: PIN protected - when macOS asks for the pairing code, paste it with Cmd+V "
        "(the app puts each thermometer's PIN on the clipboard while it waits).",
        "pin_pairing_hint_windows": "{names}: PIN protected - Windows will not ask by itself; pair it first in "
        "Settings → Bluetooth & devices → Add device with the PIN (Shift+P).",
        "pin_pairing_hint_linux": "{names}: PIN protected - type the PIN (Shift+P) when the system asks; without a "
        "desktop pair first: bluetoothctl, pair <MAC>.",
        "reveal_title": "PINs (Keychain)",
        "reveal_show": "Show PINs",
        "reveal_previous": "previous: {pin}",
        "close": "Close",
        "keys": "[b]space[/] select  [b]a[/] all  [b]s[/] settings  [b]i[/] identify+name  [b]n[/] rename  "
        "[b]c[/] clear digits  [b]v[/] versions  [b]p[/] PIN  [b]P[/] show PINs  [b]f[/] flash new  [b]x[/] Xiaomi "
        "login  [b]l[/] PL  [b]q[/] quit",
        "status": "{mine} of my thermometers in range · {stock} stock Xiaomi nearby · selected: {sel}",
        "scan_paused": "Bluetooth busy - live readings paused",
        "never": "-",
        "ago": "{s}s ago",
        "not_in_range": "not in range",
        "targets_none": "None of the selected thermometers is in range.",
        "targets_out_of_range": "Skipped, not heard from in {minutes} min: {names}. Bring it closer or wait a moment.",
        "operation_problems": "Not done on: {names} - see the log below (also in logs/app.log).",
        "set_title": "Settings for: {who}",
        "all": "all my thermometers",
        "s_adv": "Send interval (ms)",
        "s_meas": "Measure every N intervals",
        "s_type": "Advertising format",
        "s_comfort": "Comfort indicator",
        "s_smiley": "Smiley",
        "s_batt": "Battery on display",
        "s_f": "Fahrenheit",
        "s_enc": "Encrypted (bindkey)",
        "save_send": "Save & send",
        "cancel": "Cancel",
        "ok": "OK",
        "yes": "Start",
        "no": "Cancel",
        "names_title": "Look at the displays and name each number (empty = keep)",
        "rename_title": "New names (max 18 bytes, empty = keep)",
        "flash_title": "Flash new thermometers",
        "flash_text": "Add them in the Mi Home app first and put them next to this computer (fresh batteries).\n"
        "Only thermometers in YOUR Mi Home account are flashed. ~4 min each.\n\nName prefix:",
        "login_title": "Xiaomi login",
        "login_text": "A QR code will open - scan it with the Mi Home app (Profile → scanner, top right).",
        "busy": "Another operation is running.",
        "done": "Done.",
        "smiley_off": "off",
        "relaunching": "This window has no Bluetooth access - opening in Terminal.app...",
    },
    Language.POLISH: {
        "title": "Xiaomi Thermo Manager",
        "col_sel": " ",
        "col_name": "Nazwa",
        "col_temp": "Temp.",
        "col_hum": "Wilgotność",
        "col_batt": "Bateria",
        "col_rssi": "Sygnał",
        "col_hw": "Hardware",
        "col_fw": "Firmware",
        "col_ver": "Wersja",
        "col_pin": "PIN",
        "col_mac": "MAC",
        "col_seen": "Widziany",
        "stock": "Xiaomi (fabryczny)",
        "pin_enabled": "🔒 wł.",
        "pin_disabled": "wył.",
        "pin_unconfirmed": "⚠ niepewny",
        "pin_unknown": "—",
        "pin_title": "PIN połączenia dla: {who}",
        "pin_mode": "Co zrobić",
        "pin_mode_random": "Losowy PIN, inny dla każdego",
        "pin_mode_shared": "Jeden PIN dla wszystkich wybranych",
        "pin_mode_disable": "Usuń PIN",
        "pin_input": "PIN (6 cyfr)",
        "pin_warning": "Bez PINu nikt się nie połączy (ustawienia, nazwa, firmware). Odczyty dla Home Assistanta "
        "działają dalej.\n"
        "PINy trafiają do Pęku kluczy - Shift+P je pokazuje. Przy pierwszym połączeniu macOS raz poprosi o PIN.\n"
        "Zgubiony PIN da się cofnąć tylko rozkręcając termometr (flasher na kabelkach).",
        "pin_invalid": "PIN musi mieć dokładnie 6 cyfr i nie może być 000000.",
        "pin_no_mac": "nieznany MAC - najpierw v",
        "pin_outcome_saved": "PIN zapisany",
        "pin_outcome_unchanged": "PIN już był ustawiony",
        "pin_outcome_flash_error": "termometr nie zapisał - zostaje stary PIN",
        "pin_outcome_no_reply": "brak odpowiedzi - PIN niepewny, oba w Pęku kluczy",
        "pin_outcome_unknown_reply": "dziwna odpowiedź - PIN niepewny",
        "pin_disabled_done": "PIN usunięty",
        "pin_after_macos": "Gotowe. Przy następnym połączeniu macOS raz poprosi o kod parowania - Shift+P pokazuje "
        "PINy.",
        "pin_after_windows": "Gotowe. Teraz raz sparuj każdy termometr w Ustawieniach → Bluetooth i urządzenia → Dodaj "
        "urządzenie, wpisując jego PIN (Shift+P). Jeśli jest stary wpis, najpierw go usuń.",
        "pin_after_linux": "Gotowe. Przy następnym połączeniu Bluetooth z pulpitu raz zapyta o PIN; bez pulpitu sparuj "
        "raz przez bluetoothctl (remove <MAC>, potem pair <MAC>) - Shift+P pokazuje PINy.",
        "pin_pairing_hint_macos": "{names}: chronione PINem - gdy macOS zapyta o kod parowania, wklej go Cmd+V "
        "(aplikacja na czas czekania kopiuje PIN danego termometru do schowka).",
        "pin_pairing_hint_windows": "{names}: chronione PINem - Windows sam nie zapyta; najpierw sparuj w Ustawieniach "
        "→ Bluetooth i urządzenia → Dodaj urządzenie, z PINem (Shift+P).",
        "pin_pairing_hint_linux": "{names}: chronione PINem - wpisz PIN (Shift+P), gdy system zapyta; bez pulpitu "
        "najpierw: bluetoothctl, pair <MAC>.",
        "reveal_title": "PINy (Pęk kluczy)",
        "reveal_show": "Pokaż PINy",
        "reveal_previous": "poprzedni: {pin}",
        "close": "Zamknij",
        "keys": "[b]spacja[/] zaznacz  [b]a[/] wszystkie  [b]s[/] ustawienia  [b]i[/] cyfry+nazwy  [b]n[/] nazwa  "
        "[b]c[/] wyczyść cyfry  [b]v[/] wersje  [b]p[/] PIN  [b]P[/] pokaż PINy  [b]f[/] flash nowych  [b]x[/] "
        "logowanie Xiaomi  [b]l[/] EN  [b]q[/] wyjście",
        "status": "{mine} moich termometrów w zasięgu · {stock} stockowych Xiaomi w pobliżu · zaznaczone: {sel}",
        "scan_paused": "Bluetooth zajęty - odczyty na żywo wstrzymane",
        "never": "-",
        "ago": "{s}s temu",
        "not_in_range": "poza zasięgiem",
        "targets_none": "Żaden z wybranych termometrów nie jest w zasięgu.",
        "targets_out_of_range": "Pominięte, brak sygnału od {minutes} min: {names}. Przybliż albo poczekaj chwilę.",
        "operation_problems": "Nie udało się na: {names} - szczegóły w logu niżej (też w logs/app.log).",
        "set_title": "Ustawienia dla: {who}",
        "all": "wszystkich moich termometrów",
        "s_adv": "Interwał wysyłania (ms)",
        "s_meas": "Pomiar co N interwałów",
        "s_type": "Format reklam",
        "s_comfort": "Wskaźnik komfortu",
        "s_smiley": "Buźka",
        "s_batt": "Bateria na ekranie",
        "s_f": "Fahrenheit",
        "s_enc": "Szyfrowanie (bindkey)",
        "save_send": "Zapisz i wyślij",
        "cancel": "Anuluj",
        "ok": "OK",
        "yes": "Start",
        "no": "Anuluj",
        "names_title": "Spójrz na wyświetlacze i nazwij każdą cyfrę (puste = bez zmian)",
        "rename_title": "Nowe nazwy (max 18 bajtów, puste = bez zmian)",
        "flash_title": "Flashowanie nowych termometrów",
        "flash_text": "Najpierw dodaj je w aplikacji Mi Home i połóż przy komputerze (świeże baterie).\n"
        "Flashowane są tylko termometry z TWOJEGO konta Mi Home. ~4 min na sztukę.\n\nPrzedrostek nazwy:",
        "login_title": "Logowanie do Xiaomi",
        "login_text": "Otworzy się kod QR - zeskanuj go aplikacją Mi Home (Profil → skaner w prawym górnym rogu).",
        "busy": "Trwa inna operacja.",
        "done": "Gotowe.",
        "smiley_off": "wył.",
        "relaunching": "To okno nie ma dostępu do Bluetooth - otwieram w Terminal.app...",
    },
}


def load_language() -> Language:
    try:
        return Language(json.loads(UI_PREFERENCES_FILE.read_text())[LANGUAGE_KEY])
    except (OSError, ValueError, KeyError):
        system_locale = (os.environ.get("LANG") or locale.getlocale()[0] or "").lower()
        return Language.POLISH if system_locale.startswith(POLISH_LOCALE_PREFIX) else Language.ENGLISH


def save_language(language: Language) -> None:
    UI_PREFERENCES_FILE.write_text(json.dumps({LANGUAGE_KEY: language.value}))
