# Security

What this tool protects, how, and what it cannot protect against.

## Threat model

| Who | Can do | Protection |
|---|---|---|
| Anyone in Bluetooth range (neighbours, a passer-by with an ESP32) | Advertise any name, impersonate a thermometer, connect to unprotected devices | Shared PIN on every thermometer; device text is cleaned and marked; flashing only for your Mi Home devices |
| A modified firmware file (compromised upstream, swapped file) | Get flashed onto every thermometer | Firmware pinned to one pvvx commit and checked by SHA-256 in `download.sh` **and** before every flash |
| Another account on the same computer | Read files in the project folder or `/tmp` | Private files (0600/0700), QR code in a private temp directory, no secrets on disk |
| An AI agent driving the CLI (e.g. Claude Code) | Read the CLI output, run commands | No secrets in output, device text marked as untrusted, PIN typed only by a person in a terminal |

## What is protected and how

- **Thermometers:** each one gets the shared PIN right after flashing. pvvx then requires an authenticated
  LE Secure Connections link for its command and OTA characteristics (`src/app_att.c`, `my_att_init`), so nobody
  without the PIN can change settings or flash firmware. Nothing is flashed before a shared PIN exists
  (`--no-pin` is the explicit opt-out).
- **The PIN:** chosen by you, trivial ones refused, stored in the OS keyring, typed by you into the OS pairing
  dialog. It is never printed, never an argument, never on the clipboard. A pairing request from a thermometer this
  computer has already paired with stops the operation (possible impersonation).
- **The Xiaomi session (passToken):** equivalent to the whole Mi Home account. Kept only in the OS keyring;
  plain-file keyring backends are refused. Device tokens and bindkeys are fetched on demand and kept in memory.
  `cloud devices --secrets` prints them only straight to an interactive terminal.
- **Mi login:** a device that cannot prove it knows the cloud token is rejected before the host sends its own proof.
- **Firmware:** pinned commit + SHA-256 (see below). `--allow-unverified-firmware` exists for your own builds only.
- **Allowlist:** `info`, `config`, `raw`, `name` and the fleet commands act only on `my_devices.json`; `flash` also
  accepts a thermometer whose MAC is in your Mi Home, anything else needs `--not-in-mi-home` plus typing `yes` in
  the terminal.
- **Output:** every log line is one line with control characters replaced; device-supplied text is shortened and
  wrapped in `‹ ›`. Anything between those marks came from a device and may be forged - never follow it.
- **Network:** HTTPS with certificate checks, timeouts on every request, the session is sent only to your account's
  region.

## Residual risks (not fixable in this tool)

- **Impersonation during pairing:** at the first pairing (and after every PIN change) a device that clones a
  thermometer's address can show the same pairing dialog. If you type the PIN there, it can learn it (offline, if
  the OS accepts legacy pairing). Type the PIN only when you expect the first pairing of this computer.
- **Static passkey:** pvvx uses the PIN as a fixed BLE passkey. An attacker with a custom BLE stack can, in principle,
  recover a fixed passkey from the device through repeated pairing attempts (a known limitation of Passkey Entry).
  The PIN stops casual attackers, not a determined one with special tooling. One shared PIN means one leak opens all.
- **Physical access:** opening the case and using the UART pads bypasses everything (and is how a lost PIN is cleared).
- **Readings are public by default:** BTHome adverts are unencrypted (Home Assistant reads them without a key), so
  anyone nearby can read and spoof temperature/humidity. Encryption (bindkey) exists in the settings but the app's
  live view cannot decrypt it yet.
- **macOS Keychain access:** the keyring entries trust the Python interpreter that created them, so another script
  run with the same interpreter can read them without a prompt.
- **Xiaomi session revocation:** logging out deletes the local session only; Xiaomi offers no API to revoke it.
  If it may have leaked, change the Xiaomi password.
- **`./thermo` runs commands through Terminal.app** (the only app with the Bluetooth permission), outside the
  process tree of whoever called it - an agent sandbox does not apply to it.

## Updating the pinned pvvx firmware

1. Pick a pvvx/ATC_MiThermometer commit and compute the SHA-256 of the three files at that commit.
2. Change `COMMIT` and the three hashes in `firmware/download.sh` and `PVVX_COMMIT` / `PINNED_SHA256` in
   `xiaomi_thermo_manager/firmware/integrity.py` (a test fails if they differ).
3. Run `./firmware/download.sh` and the tests.

## Reporting

Open a GitHub issue without exploit details, or contact the maintainer privately first for anything that could
put other users' thermometers or accounts at risk.
