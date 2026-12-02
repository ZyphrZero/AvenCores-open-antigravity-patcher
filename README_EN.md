<div align="center">

# 🔑 Open AG Patcher

[简体中文](./README.md) | **English**

[![Python](https://img.shields.io/badge/Python-3.x-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54)](https://www.python.org/)
[![Version](https://img.shields.io/badge/Version-1.3.9-2ea44f?style=for-the-badge)](./source/patcher/constants.py)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-555555?style=for-the-badge)](#requirements)
[![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)](./LICENSE)

An open-source client-side eligibility/region-gate patcher for **Antigravity 2.0 (Manager)**, **Antigravity IDE**, **Antigravity CLI (`agy`)**, and the **Google Antigravity VS Code extension**, with automatic backups and one-click restore.

</div>

---

## Table of Contents

- [Features](#-features)
- [Quick Start](#-quick-start)
  - [Interactive Menu](#interactive-menu)
  - [Running from Command Line](#running-from-command-line)
  - [macOS Usage](#macos-usage)
- [How It Works](#-how-it-works)
  - [Antigravity IDE (`main.js`)](#1-antigravity-ide-mainjs)
  - [Antigravity 2.0 / Manager (`language_server`)](#2-antigravity-20--manager-language_server)
  - [Antigravity CLI (`agy`)](#3-antigravity-cli-agy)
  - [Google Antigravity VS Code Extension](#4-google-antigravity-vs-code-extension)
- [Auto-Discovery & Version Detection](#-auto-discovery--version-detection)
- [Privilege Elevation & macOS Signing](#-privilege-elevation--macos-signing)
- [Troubleshooting](#-troubleshooting)
- [Requirements & Building from Source](#-requirements--building-from-source)
- [Project Structure](#-project-structure)
- [License & Attribution](#-license--attribution)

---

## 🌟 Features

- **Multi-target auto-discovery**: Automatically scans standard installation paths, `PATH`, and the Windows Registry to locate Antigravity 2.0, Antigravity IDE, Antigravity CLI (`agy`), and the `google.google-antigravity` VS Code extension.
- **Antigravity 2.0 / Manager (`language_server`) dual-gate patch**:
  - Machine-code signature patch (`hasValidAuth=true`) for both x86-64 and ARM64;
  - Client-side eligibility gate patch for **Antigravity 2.35.1+ (verified through 2.37.0)**: renames `ineligible` to equal-length `inexigible` (10 bytes -> 10 bytes), preserving binary size and all offsets;
  - Detects `partial` patch states and fills in the missing gate without overwriting an existing pristine `.agybak` backup.
- **Antigravity IDE (`main.js`) patch**: Bypasses the `isGoogleInternal` check and clears VS Code bytecode caches (`CachedData`, `Code Cache/js`), supporting both `resources/app/out/main.js` and `resources/app/main.js`.
- **Antigravity CLI (`agy`) patch**: Removes the "Eligibility Check" gate at the machine-code level via `MultiGate` for x86-64 and ARM64 (including CLI 1.2.7+ ARM64 `w2`/`w4` multi-site patching).
- **VS Code extension patch**: Injects a re-download guard into `extension.js`, disables `isChannelChanged` overwrite checks, and patches the downloaded `~/.gemini/bin/antigravity` binary with the CLI patch.
- **Safe & reversible**: Creates backups (`.bak` / `.agybak` / `.vscodebak`) before modifying files; uses atomic replacement (`tempfile.mkstemp` + `fsync` + `os.replace`) on Linux/macOS (preserves permissions/ownership, refuses symlinks, does not fail on running binaries); automatically ad-hoc re-signs patched binaries/bundles and removes quarantine flags on macOS.
- **Cross-platform elevation & update checks**: Automatic UAC prompt on Windows, `sudo` relaunch prompt on Linux/macOS, and built-in GitHub release update checks.

---

## 🚀 Quick Start

1. Close any running Antigravity IDE or Antigravity 2.0 instances (on Windows, the patcher can also offer to close them automatically).
2. Run the prebuilt executable or launch from source with administrator/root privileges when required.
3. Choose the desired action from the interactive menu.

### Interactive Menu

| Option | Item | Description |
| --- | --- | --- |
| **PATCH** | | |
| `1` | Antigravity IDE patch | Patch Antigravity IDE `main.js` (`isGoogleInternal` bypass) |
| `2` | Antigravity 2.0 patch | Patch Antigravity Manager `language_server` (`hasValidAuth` + 2.35.1+ `ineligible` dual gate) |
| `3` | Antigravity CLI (agy) patch | Patch `agy` / `agy.exe` binary (remove Eligibility Check) |
| `4` | Antigravity VS Code Patch | Patch `google.google-antigravity` `extension.js` + `~/.gemini/bin/antigravity` (requires patched Antigravity 2.0) |
| **RESTORE** | | |
| `5` | Antigravity IDE | Restore original `main.js` from backup |
| `6` | Antigravity 2.0 | Restore original `language_server` from `.agybak` |
| `7` | Antigravity CLI | Restore original `agy` / `agy.exe` from `.agybak` |
| `8` | Antigravity VS Code extension | Restore `extension.js` from `.vscodebak` (and optionally `~/.gemini/bin` binary) |
| **TOOLS** | | |
| `9` | Check for updates | Check GitHub for newer releases |
| `10` | Open GitHub repository | Open the project repository in your browser |
| `11` | Select custom path | Manually specify the target path (IDE / 2.0 / CLI / VS Code extension) |
| `12` | About program | Display version and project info |
| **`0`** | **Exit** | Quit the patcher |

### Running from Command Line

Launch from source:

```bash
cd source
python main.py
```

Or pass an explicit installation folder or target binary path:

```bash
# Windows
python main.py "C:\Users\<username>\AppData\Local\Programs\Antigravity IDE"
python main.py "C:\Users\<username>\AppData\Local\Programs\Antigravity\resources\bin\language_server.exe"
python main.py "C:\Users\<username>\AppData\Local\agy\bin\agy.exe"

# Linux
python3 main.py /usr/share/antigravity-ide
python3 main.py /opt/Antigravity/resources/bin/language_server
python3 main.py /usr/local/bin/agy

# macOS
python3 main.py "/Applications/Antigravity IDE.app"
python3 main.py "/Applications/Antigravity.app"
python3 main.py /usr/local/bin/agy
```

> If a `main.js` file exists in the current working directory, the patcher will pick it up first. Avoid launching `python main.py` from a directory containing an unrelated `main.js`.

### macOS Usage

1. **Run from source (recommended)**:
   ```bash
   cd source
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python3 main.py "/Applications/Antigravity.app"
   ```
   If the app is installed in `/Applications`, the script will prompt to elevate via `sudo`. Installs under `~/Applications` typically do not require `sudo`.
2. **Run a self-built binary**:
   ```bash
   cd source/dist
   chmod +x Open_AG_Patcher_macOS
   xattr -dr com.apple.quarantine Open_AG_Patcher_macOS
   sudo ./Open_AG_Patcher_macOS
   ```
3. **Verify ad-hoc re-signing**:
   ```bash
   codesign -dv /Applications/Antigravity.app 2>&1 | grep Signature
   # Expected output: Signature=adhoc
   ```

---

## 🔬 How It Works

> ⚠️ **Scope notice**: This patcher modifies local client files only to remove client-side gates. It **cannot** bypass Google server-side license checks or IP-based location enforcement; a supported-region network egress and valid account state are still required.

### 1. Antigravity IDE (`main.js`)

Replaces the `isGoogleInternal` guard right after `resetIsTierGCPTos()` with an unconditional `true`:

```text
resetIsTierGCPTos(),this.XXX.isGoogleInternal  ->  resetIsTierGCPTos(),true
```

After patching, VS Code bytecode caches (`CachedData` and `Code Cache/js`) are cleared automatically. The original file is backed up as `main.js.bak` and can be restored via **RESTORE → `5`**.

### 2. Antigravity 2.0 / Manager (`language_server`)

`language_server` / `language_server.exe` is the compiled Go backend bundled inside Antigravity 2.0. The patcher handles two gates together:

1. **Gate 1 — `hasValidAuth=true` (machine-code signature patch via `MultiGate`)**
   - **x86-64** (Windows / Linux x64 / Intel Mac): Replaces `cmp byte ptr [rax+8], 0; je short` with `mov byte ptr [rax+8], 1; nop; nop` (`\xc6\x40\x08\x01\x90\x90`).
   - **ARM64** (Linux arm64 / Apple Silicon macOS): Replaces `ldrb w3, [x0, #8]; tbz w3, #0, skip` with `mov w3, #1; strb w3, [x0, #8]` (`\x23\x00\x80\x52\x03\x20\x00\x39`).
2. **Gate 2 — `ineligible -> inexigible` (Antigravity 2.35.1+ client gate)**
   - Starting in 2.35.1, the client additionally refuses sign-in with `failure_kind=ineligible` when it matches the `ineligible` protobuf/JSON field, even if `hasValidAuth` is patched.
   - The patcher renames all `ineligible` literals in read-only data to the equal-length `inexigible` (10 bytes -> 10 bytes), keeping the PE/ELF/Mach-O size and all offsets unchanged. Older builds without the literal are left untouched.
   - **Partial state & backup safety**: If only Gate 1 was previously applied, `get_status()` reports `partial`; running **PATCH → `2`** fills in the missing gate while **preserving the existing pristine `.agybak`**.

Verified Antigravity 2.0 builds (for reference only — the patcher scans signatures dynamically):

| Antigravity Version | `hasValidAuth` Offset (x64) | `ineligible` Occurrences |
| --- | --- | --- |
| `2.35.1` | `0x306462a` | 13 |
| `2.35.2` | `0x306462a` | 13 |
| `2.37.0` | `0x324f4aa` | 23 |

> For an in-depth 2.37.0 PE layout, Go `pclntab` call chain, and per-occurrence `.rdata` audit, see [docs/antigravity-2.37.0-technical-summary.md](./docs/antigravity-2.37.0-technical-summary.md) (in Chinese).

### 3. Antigravity CLI (`agy`)

`agy` / `agy.exe` is a standalone Go binary patched at the machine-code level via `MultiGate.resolve_all()`:

- **x86-64**: Matches `test rax, rax; je; cmp byte ptr [rax+8], 0; jne; call` and replaces `cmp byte ptr [rax+8], 0` with `test rax, rax; nop` (`48 85 c0 90`), making the branch always take the eligible path.
- **ARM64**: Supports both legacy `w1` builds and CLI 1.2.7+ inline `w2` (`mov w2, #1` / `22 00 80 52`) + helper `w4` (`mov w4, #1` / `24 00 80 52`) sites, patching all matches.
- **Safety**: Refuses to patch if no signature matches; validates bounds and equal length before writing; refuses symlinks; reversible via **RESTORE → `7`**. Official CLI release compatibility can be verified via `test-agy/test_cli_releases.py`.

### 4. Google Antigravity VS Code Extension

> ⚠️ **Prerequisite**: Install Antigravity 2.0 and apply **PATCH → `2`** before running **PATCH → `4`**.

The `google.google-antigravity` extension checks for updates and re-downloads its backend binary on startup. The patch applies two edits to `extension.js`:

1. **Re-download guard**: Injects a check after `outputChannel.appendLine('[INSTALL] Checking Antigravity releases...')` that immediately returns an existing binary (`targetPathOverride` or `~/.gemini/bin`) to skip version checks and re-downloads.
2. **Disable channel-change overwrite**: Replaces `const isChannelChanged = manifestFetched && lastInstalledUrl !== releaseBaseUrl;` with `const isChannelChanged = false;`.
3. **CLI binary patch**: Applies the `agy` patch to the downloaded binary in `~/.gemini/bin/antigravity` (or `agy`).

Creates `extension.js.vscodebak` before editing. Run **Developer: Reload Window** in VS Code afterward. Reversible via **RESTORE → `8`**.

---

## 🔍 Auto-Discovery & Version Detection

### Discovery Order

- **Antigravity IDE (`main.js`)**: CLI argument → current directory (`./main.js`) → standard paths (Windows `%LOCALAPPDATA%\Programs\Antigravity IDE`; Linux `/usr/share/antigravity-ide`, `/opt/Antigravity IDE`; macOS `/Applications/Antigravity IDE.app`, `~/Applications/Antigravity IDE.app`) → Windows Uninstall Registry key `{AA73B3E3-C6C8-45C8-B1DC-4AE56C751432}_is1`.
- **Antigravity 2.0 (`language_server`)**: `PATH` → standard installation paths / Scoop / Registry on Windows, `/opt`, `/usr`, `~/.local/share` on Linux, and `/Applications`, `~/Applications` on macOS (`resources/bin/language_server(.exe)`). When multiple copies exist, the newest by mtime is chosen.
- **Antigravity CLI (`agy`)**: CLI argument / custom path → `PATH` → standard paths & Scoop on Windows; `/usr/local/bin`, `/opt/antigravity/bin`, `~/.local/bin` on POSIX.
- **VS Code extension (`extension.js`)**: `VSCODE_EXTENSIONS` env var or `~/.vscode/extensions`, `~/.vscode-insiders/extensions`, `~/.vscode-oss/extensions`, `~/.vscode-server/extensions`, matching the newest `google.google-antigravity-*` directory.

### Version Detection

| Target / Platform | Method | Minimum Supported Version |
| --- | --- | --- |
| **Antigravity 2.0** | Reads `version` from `package.json` inside `app.asar` | `>= 2.15.0` |
| **Antigravity IDE (Windows)** | Registry `DisplayVersion` | `>= 2.5.5` |
| **Antigravity IDE (Linux)** | `dpkg-query` / `rpm` / sibling `package.json` | `>= 2.5.5` |
| **Antigravity IDE (macOS)** | `.app/Contents/Resources/app/package.json` | `>= 2.5.5` |

---

## 🛡️ Privilege Elevation & macOS Signing

- **Windows**: Automatically requests UAC elevation via `ShellExecuteW(..., "runas")` when not running as administrator (set `SKIP_ELEVATION=1` to skip).
- **Linux / macOS**: Prompts to relaunch with `sudo` when not running as root; user-level configuration resolves the invoking user (`SUDO_USER` / `SUDO_UID`) instead of `/root`.
- **macOS re-signing & permissions**:
  - Modifying files inside a signed `.app` invalidates its signature and prevents Hardened Runtime apps from launching. After patching or restoring, the tool automatically runs `codesign --force --deep --sign -` and `xattr -dr com.apple.quarantine` (requires Xcode Command Line Tools: `xcode-select --install`).
  - If you encounter `Errno 1 Operation not permitted`, grant your terminal **Full Disk Access** under **System Settings → Privacy & Security → Full Disk Access**, and clear quarantine via `sudo xattr -rd com.apple.quarantine /Applications/Antigravity\ IDE.app`.
  - On macOS, signed Mach-O binaries are read into memory instead of using `mmap` to avoid kernel `CODESIGNING SIGKILL` crashes during verification.

---

## ⚠️ Troubleshooting

### 1. `HTTP 403 Forbidden` / `SUBSCRIPTION_REQUIRED (#3501)` / `You do not have a valid license`
This is a Google API account/licensing error rather than a local patch issue. Local patches cannot grant licenses or alter Google API account entitlements; switch to an eligible account or obtain an active plan.

### 2. `HTTP 500 Internal Server Error`
A server-side internal error typically tied to account region or session state. Try another Google account from a supported region.

### 3. `HTTP 400 Bad Request` (`User location is not supported for the API use`)
Google detected an unsupported egress location (some VPN/proxy IPs are also flagged). Ensure the relevant patch is applied and switch to a clean supported-region network egress or smart DNS.

### 4. `HTTP 429 Too Many Requests` / `RESOURCE_EXHAUSTED`
Resetting the app data directory clears stale tokens and quota bindings; you can optionally restore chat history afterward (do **not** copy back `settings.json`):

> Note: The data folder is named `Antigravity` for Antigravity 2.0 and `Antigravity IDE` for Antigravity IDE.

- **Windows (PowerShell)**: Quit the app completely, then run:
  ```powershell
  Move-Item "$env:APPDATA\Antigravity" "$env:USERPROFILE\Desktop\Antigravity-backup"
  # Relaunch, sign in, verify prompts work, then quit again to optionally restore chats:
  Remove-Item -Recurse -Force "$env:APPDATA\Antigravity\User\globalStorage", "$env:APPDATA\Antigravity\User\workspaceStorage"
  Copy-Item -Recurse "$env:USERPROFILE\Desktop\Antigravity-backup\User\globalStorage" "$env:APPDATA\Antigravity\User\"
  Copy-Item -Recurse "$env:USERPROFILE\Desktop\Antigravity-backup\User\workspaceStorage" "$env:APPDATA\Antigravity\User\"
  ```
- **macOS**: Data folder is `~/Library/Application Support/Antigravity` — move aside, re-login, then copy back only `User/globalStorage` and `User/workspaceStorage`.
- **Linux**: Data folder is `${XDG_CONFIG_HOME:-~/.config}/Antigravity` — same workflow.
- Resetting user data does not revert patched `main.js` or `language_server` files.

### 5. `✗ isGoogleInternal -> true (auth) — pattern not found`
Almost always caused by auto-discovery picking up an unrelated `main.js` (e.g., from another project in the current working directory). Verify the `Target` path shown in the menu, or use **TOOLS → `11`** to point to the real Antigravity IDE folder.

---

## 🛠️ Requirements & Building from Source

### Requirements

- **Python** `3.x`
- **Dependencies**: `packaging` (plus `pyinstaller` for building binaries; see [source/requirements.txt](./source/requirements.txt))
- **OS**: Windows / Linux / macOS (macOS requires Xcode Command Line Tools for `codesign`)

### Setup & Running Tests

```bash
cd source
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt

# Run Manager client-gate unit tests
python -m unittest test_manager_ineligible -v
```

Verify signatures against the latest official `agy` CLI releases (downloads release archives; see [test-agy/AGENTS.md](./test-agy/AGENTS.md)):

```bash
python -m unittest discover -s test-agy -v
```

### Building Executables with PyInstaller

From `source/` with your virtual environment activated (commands also listed in [source/build.txt](./source/build.txt)):

- **Windows**:
  ```bash
  pyinstaller --onefile --uac-admin --icon=icon.ico --name="Open_AG_Patcher_Windows" --noupx --clean --version-file=version.txt --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```
- **Linux**:
  ```bash
  pyinstaller --onefile --icon=icon.ico --name="Open_AG_Patcher_Linux" --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```
- **macOS (Universal2)**:
  ```bash
  pyinstaller --onefile --name="Open_AG_Patcher_macOS" --target-arch universal2 --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```

---

## 📁 Project Structure

```text
.
├── README.md                                   # Simplified Chinese README
├── README_EN.md                                # English README
├── LICENSE                                     # GPL-3.0 License
├── docs/
│   └── antigravity-2.37.0-technical-summary.md # Antigravity 2.37.0 technical analysis baseline
├── source/
│   ├── main.py                                 # Entry point (privilege elevation & CLI launch)
│   ├── requirements.txt                        # Runtime & build dependencies
│   ├── build.txt                               # Per-OS PyInstaller build commands
│   ├── version.txt                             # Windows PE version info
│   ├── icon.ico                                # Application icon
│   ├── test_manager_ineligible.py              # Manager 2.35.1+ client-gate unit tests
│   └── patcher/
│       ├── constants.py                        # Version constants & registry keys
│       ├── cli.py                              # Interactive CLI menu & user prompts
│       ├── ide/                                # Antigravity IDE (main.js) discovery & patcher
│       ├── manager/                            # Antigravity 2.0 (language_server) discovery & dual-gate patcher
│       ├── agy/                                # Antigravity CLI (agy) discovery & machine-code patcher
│       ├── vscode/                             # VS Code extension & ~/.gemini/bin patcher
│       └── utils/                              # Elevation, atomic replace, macOS signing, hashing & updater
└── test-agy/
    ├── AGENTS.md                               # CLI signature verification & reverse-engineering guide
    └── test_cli_releases.py                    # Official CLI release signature regression test
```

---

## 📜 License & Attribution

- Licensed under **GPL-3.0**. See [LICENSE](./LICENSE) for the full text.
- Upstream project: [AvenCores/open-antigravity-patcher](https://github.com/AvenCores/open-antigravity-patcher) / [trustybird/AvenCores-open-antigravity-patcher](https://github.com/trustybird/AvenCores-open-antigravity-patcher).
- Portions of this project incorporate ideas and solutions from [QNIX-Dev/eligibility-antigravity-patcher](https://github.com/QNIX-Dev/eligibility-antigravity-patcher) (MIT License), retaining original copyright notices and attribution.
