# Xbox Firmware Manager (Decky Loader Plugin)

A Steam Deck **Decky Loader** plugin that automatically checks connected Xbox controllers over **Bluetooth** and **USB**, diagnoses firmware issues, updates controller firmware natively on SteamOS over USB using the open-source **[XPadZap](https://github.com/NerdZap/XPadZap)** Rust engine, and verifies that the update succeeded.

---

## Features

- **Automatic Detection (Bluetooth + USB):**
  - Watches for Xbox controllers over **Bluetooth LE** (via BlueZ D-Bus GATT Device Information Service `0x180A` / Firmware Revision `0x2A26`) and **USB** (passively via `/sys/bus/usb/devices`, without interrupting gameplay).
  - Pops a native **SteamOS toast notification** whenever a connected controller needs a firmware update or has a detected issue.
- **Firmware Issue Diagnostics:**
  - Compares your controller's firmware against Microsoft's official `pc_ga` catalogue (`https://aka.ms/xboxaccessoriesfwcdnpcga`).
  - Detects **known SteamOS/Linux Bluetooth regressions** (such as Series X|S firmware `< 5.13` pairing/disconnect loops and One S `< 5.11` legacy Bluetooth Classic mode).
  - Detects **mismatched/unfinished multi-stage firmware** (via `xpadzap version`) and **interrupted previous update journals** with recovery guidance.
  - Flags transport/setup issues (Bluetooth-only connection, multiple USB controllers plugged in at once, missing USB permissions, missing `xpad`/`xone` driver, or corrupt cached firmware files).
- **In-Plugin Firmware Updating & Safety Guard Rails:**
  - Downloads official firmware directly from Microsoft's servers (never bundled or redistributed) and verifies SHA-256 checksums + binary flash layouts before writing.
  - Requires a read-only **Safe Check** (`xpadzap probe`) before unlocking flashing on `limited` / `unverified` models, plus a SteamOS confirmation dialog.
  - Includes a **Dry-Run Mode** toggle to test the entire download + validation pipeline without writing a single byte to controller flash.
  - Never writes protected bootloader stages and refuses unsafe downgrades.
- **Automatic Post-Update Verification:**
  - Confirms USB re-enumeration reports the expected target version after controller reboot.
  - Re-queries the controller's exact `A.B.C` firmware version across all internal stages (`unfinished == false`) and verifies the SteamOS gamepad device returned.
  - Includes a one-click **Verify Inputs & Pulse Rumble** button right in the verification result panel.

---

## Supported Controllers

| Model | USB PID | Bluetooth PID(s) | XPadZap Safety Level | Downgrades |
| --- | --- | --- | --- | --- |
| **Xbox One S (Model 1708)** | `0x02EA` | `0x02E0`, `0x02FD`, `0x0B20` | Verified | Allowed |
| **Xbox Series X\|S (Model 1914)** | `0x0B12` | `0x0B13` | Limited (upgrade-only, Safe Check first) | Blocked |
| **Xbox Elite Series 2 (Model 1797)** | `0x0B00` | `0x0B05`, `0x0B22` | Experimental (Safe Check required) | Blocked |
| **Xbox Adaptive Controller** | `0x0B0A` | `0x0B0C`, `0x0B21` | Experimental (Safe Check required) | Blocked |

> **Hardware Requirement:** Microsoft Xbox controllers **cannot** be flashed over Bluetooth or the Xbox Wireless Adapter. Detection and alerts work wirelessly over Bluetooth, and when an update is needed you simply plug the controller into your Steam Deck (or dock) with a **USB data cable** (not a charge-only cable) to flash.

---

## Building the Plugin

### Prerequisites
- **Node.js 20+** (`npm` or `pnpm`) to bundle the Decky frontend (`dist/index.js`)
- **Rust (`cargo`)** OR **Podman / Docker** (uses `ghcr.io/steamdeckhomebrew/holo-toolchain-rust:latest`) to compile the native `bin/xpadzap` engine with `--features flash`
- **Python 3.10+** (for running the test suite)

### 1. Build Frontend Bundle
```bash
npm install
npm run typecheck
npm run build
```

### 2. Build Native XPadZap Rust Engine (`bin/xpadzap`)
```bash
npm run build:backend
# or directly:
bash scripts/build-backend.sh
```

### 3. Run Automated Tests
```bash
npm run test:py
```

### 4. Package Deployable Steam Deck Zip
```bash
npm run package
# Produces: out/xbox-firmware-manager.zip
```

---

## Installing on Your Steam Deck

### Option 1: Install Directly from GitHub Release URL (Easiest)
1. Ensure **[Decky Loader](https://decky.xyz/)** is installed on your Steam Deck.
2. In Game Mode, open **Quick Access Menu (`...`) → Decky → Settings (gear icon) → Developer**.
3. Select **Install Plugin from URL** and paste the latest release `.zip` URL:
   `https://github.com/sunnylella/xbox-firmware-manager/releases/latest/download/xbox-firmware-manager.zip`
4. Open **Decky → Xbox Firmware Manager** in Game Mode!

### Option 2: Install from Local ZIP
1. Copy `out/xbox-firmware-manager.zip` to your Steam Deck (via USB, Warpinator, or `scp`).
2. Open **Quick Access Menu (`...`) → Decky → Settings (gear icon) → Developer → Install Plugin from ZIP** and select `xbox-firmware-manager.zip`.
3. Open **Decky → Xbox Firmware Manager** in Game Mode!

---

## Safety & License

- Updating controller firmware always carries inherent risk if power or USB is interrupted mid-write. Do **not** unplug the USB cable or sleep your Steam Deck while an update is active. If an update is interrupted, see [backend/xpadzap/RECOVERY.md](backend/xpadzap/RECOVERY.md).
- Released under **GNU General Public License v3.0** (`LICENSE`), integrating the GPL-3.0 Rust core of **[XPadZap](https://github.com/NerdZap/XPadZap)**. See [NOTICE](NOTICE) for full attributions.
