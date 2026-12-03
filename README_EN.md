<div align="center">

# 🔑 Open AG Patcher

[简体中文](./README.md) | **English**

[![Python](https://img.shields.io/badge/Python-3.x-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54)](https://www.python.org/)
[![Version](https://img.shields.io/badge/Version-1.5.0-2ea44f?style=for-the-badge)](./source/patcher/constants.py)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-555555?style=for-the-badge)](#requirements)
[![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)](./LICENSE)

An open-source client-side eligibility/region-gate and Orchestrator role-unlock patcher for **Antigravity APP**, **Antigravity IDE**, **Antigravity CLI (`agy`)**, and the **Google Antigravity VS Code extension**, with automatic backups and one-click restore.

</div>

---

## Table of Contents

- [Features](#-features)
- [Quick Start](#-quick-start)
  - [Interactive Menu](#interactive-menu)
  - [Running from Command Line](#running-from-command-line)
  - [macOS Usage](#macos-usage)
- [How It Works](#-how-it-works)
  - [Antigravity IDE (`main.js` & 2.9+ Bundled Backend)](#1-antigravity-ide-mainjs--29-bundled-backend)
  - [Antigravity APP (`language_server`)](#2-antigravity-app-language_server)
  - [Antigravity CLI (`agy`)](#3-antigravity-cli-agy)
  - [Google Antigravity VS Code Extension](#4-google-antigravity-vs-code-extension)
  - [Orchestrator Role Unlock (Standalone)](#5-orchestrator-role-unlock-standalone)
- [Auto-Discovery & Version Detection](#-auto-discovery--version-detection)
- [Privilege Elevation & macOS Signing](#-privilege-elevation--macos-signing)
- [Troubleshooting](#-troubleshooting)
- [Requirements & Building from Source](#-requirements--building-from-source)
- [Project Structure](#-project-structure)
- [License & Attribution](#-license--attribution)

---

## 🌟 Features

- **Multi-target auto-discovery**: Automatically scans standard installation paths, `PATH`, and the Windows Registry to locate Antigravity APP, Antigravity IDE, Antigravity CLI (`agy`), and the `google.google-antigravity` VS Code extension.
- **Antigravity APP (`language_server`) dual-gate patch**:
  - Machine-code signature patch (`hasValidAuth=true`) for both x86-64 and ARM64;
  - Client-side eligibility gate patch for **Antigravity APP 2.35.1+ (verified through 2.37.0)**: renames `ineligible` to equal-length `inexigible` (10 bytes -> 10 bytes), preserving binary size and all offsets;
  - Detects `partial` patch states and fills in any missing gate without overwriting an existing pristine `.agybak` backup.
- **Antigravity IDE (`main.js` + 2.9+ bundled backend) patch**: Bypasses `isGoogleInternal` and clears VS Code bytecode caches; on **Antigravity IDE 2.9+**, also patches the bundled extension loader (`extensions/agy/vscode/extension.js`) and `~/.gemini/bin/agy` backend (`hasValidAuth` + CLI eligibility gates), with non-interactive `--check-ide` / `--patch-ide` / `--restore-ide` CLI flags.
- **Antigravity CLI (`agy`) multi-gate patch**: Removes "Eligibility Check" gates at the machine-code level via `MultiGate` across x86-64 and ARM64 (**verified through CLI 1.5.22** on Linux glibc/musl, macOS, and Windows), covering `IneligibilityFromResult` (`rax` / `w4` / `w8`), inline `handleAuthResult.func1` (`rcx` / `w2`), `(*AuthStatus).EligibilityError`, and embedded `language_server` auth (`hasValidAuth=true`).
- **VS Code extension patch (1.12 / 1.13+ minified support)**: Supports both legacy and **minified 1.12.0 / 1.13.0+** `extension.js` installers while patching `hasValidAuth` and CLI eligibility gates in `~/.gemini/bin/agy` (`antigravity`).
- **Orchestrator role candidate unlock (standalone, menu `5` / `O`)**: Completely decoupled from eligibility `PATCH` (`1`–`4`); can be applied alone or in any order before/after `PATCH` while preserving pristine `.agybak` backups:
  - **Antigravity APP**: patches the embedded ZIP renderer `main.js` in place (removing the `orchestrator-model-roles` Set filter while preserving `disabled` / `Custom` / coordinator exclusions and per-role default resolution);
  - **Antigravity CLI (`agy`) & IDE / VS Code bundled backend (`~/.gemini/bin/agy`)**: patches `cli/store/store.newOrchestratorRole` via `AtomicGateGroup` on x86-64 and ARM64 into two disjoint passes (`base == allowed[0]` first to preserve Google's default role model and `high` effort, followed by `base != allowed[0]` to offer all remaining eligible models without duplicates) and patches the embedded `remote-control` Hub `main.js` ZIP in place.
- **Safe & reversible**: Creates backups (`.bak` / `.agybak` / `.vscodebak`) before modifying files; uses atomic replacement (`tempfile.mkstemp` + `fsync` + `os.replace`) on Linux/macOS (preserves permissions/ownership, refuses symlinks, does not fail on running binaries); automatically ad-hoc re-signs patched binaries/bundles and removes quarantine flags on macOS.
- **Cross-platform elevation, bilingual UI & update checks**: Built-in **English / Simplified Chinese (`简体中文`)** live UI switching (auto-detects OS locale on first run, toggles anytime via menu `14` / `L` with persistent user settings, or via `--lang en` / `--lang zh`); automatic UAC prompt on Windows, `sudo` relaunch prompt on Linux/macOS, and GitHub release update checks.

---

## 🚀 Quick Start

1. Close any running Antigravity IDE or Antigravity APP instances (on Windows, the patcher can also offer to close them automatically).
2. Run the prebuilt executable or launch from source with administrator/root privileges when required.
3. Choose the desired action from the interactive menu.

### Interactive Menu

| Option | Item | Description |
| --- | --- | --- |
| **PATCH** | | |
| `1` | Antigravity IDE patch | Patch Antigravity IDE `main.js` (plus 2.9+ bundled installer & `~/.gemini/bin/agy` eligibility gates) |
| `2` | Antigravity APP patch | Patch Antigravity APP `language_server` (auth + client eligibility gates) |
| `3` | Antigravity CLI (agy) patch | Patch `agy` / `agy.exe` binary (remove multi-gate Eligibility Check & embedded server auth) |
| `4` | Antigravity VS Code Patch | Patch `google.google-antigravity` (including 1.12/1.13+) `extension.js` + `~/.gemini/bin/agy` eligibility gates |
| **ORCHESTRATOR** | | |
| `5` / `O` | Orchestrator role unlock | **Standalone submenu**: unlock Orchestrator model picker roles individually or in batch for APP (`language_server`), CLI (`agy`), and IDE / VS Code bundled backend (`~/.gemini/bin/agy`), or restore from `.agybak` |
| **RESTORE** | | |
| `6` | Antigravity IDE | Restore original `main.js` (and 2.9+ bundled backend) from backup |
| `7` | Antigravity APP | Restore original `language_server` from `.agybak` |
| `8` | Antigravity CLI | Restore original `agy` / `agy.exe` from `.agybak` |
| `9` | Antigravity VS Code extension | Restore `extension.js` from `.vscodebak` (and optionally `~/.gemini/bin` binary) |
| **TOOLS** | | |
| `10` | Check for updates | Check GitHub for newer releases |
| `11` | Open GitHub repository | Open the project repository in your browser |
| `12` | Select custom path | Manually specify the target path (IDE / APP / CLI / VS Code extension) |
| `13` | About program | Display version and project info |
| `14` / `L` | Language / 语言切换 | Switch UI between **English** and **Simplified Chinese (`简体中文`)** (saved persistently) |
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

# Non-interactive Antigravity IDE flags (check / patch / restore)
python main.py --check-ide
python main.py --patch-ide "C:\Users\<username>\AppData\Local\Programs\Antigravity IDE"
python main.py --restore-ide "C:\Users\<username>\AppData\Local\Programs\Antigravity IDE"

# Explicitly select UI language (English / Simplified Chinese)
python main.py --lang en
python main.py --lang zh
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

### 1. Antigravity IDE (`main.js` & 2.9+ Bundled Backend)

Replaces the `isGoogleInternal` guard right after `resetIsTierGCPTos()` with an unconditional `true`:

```text
resetIsTierGCPTos(),this.XXX.isGoogleInternal  ->  resetIsTierGCPTos(),true
```

- **IDE 2.9+ bundled backend**: Starting in Antigravity IDE 2.9, the bundled extension `extensions/agy/vscode/extension.js` downloads and spawns `~/.gemini/bin/agy`. The patcher validates all signatures upfront, injects a `.agybak`-guarded early return into the bundled loader (preventing background updates from overwriting the patched binary), and patches both `MANAGER_GATE` (`hasValidAuth=true`) and `CLI_GATE` in `~/.gemini/bin/agy`.
- **Safe backups & cache cleanup**: Automatically clears `CachedData` and `Code Cache/js`; archives previous backups as `main.js.bak.<timestamp>` when the IDE updates; reversible via **RESTORE → `6`** (or `--restore-ide`).

### 2. Antigravity APP (`language_server`)

`language_server` / `language_server.exe` is the compiled Go backend bundled inside Antigravity APP. The eligibility patch (**PATCH → `2`**) handles two gates together:

1. **Gate 1 — `hasValidAuth=true` (machine-code signature patch via `MultiGate`)**
   - **x86-64** (Windows / Linux x64 / Intel Mac): Replaces `cmp byte ptr [rax+8], 0; je short` with `mov byte ptr [rax+8], 1; nop; nop` (`\xc6\x40\x08\x01\x90\x90`).
   - **ARM64** (Linux arm64 / Apple Silicon macOS): Replaces `ldrb w3, [x0, #8]; tbz w3, #0, skip` with `mov w3, #1; strb w3, [x0, #8]` (`\x23\x00\x80\x52\x03\x20\x00\x39`).
2. **Gate 2 — `ineligible -> inexigible` (Antigravity APP 2.35.1+ client gate)**
   - Starting in 2.35.1, the client additionally refuses sign-in with `failure_kind=ineligible` when it matches the `ineligible` protobuf/JSON field, even if `hasValidAuth` is patched.
   - The patcher renames all `ineligible` literals in read-only data to the equal-length `inexigible` (10 bytes -> 10 bytes), keeping the PE/ELF/Mach-O size and all offsets unchanged. Older builds without the literal are left untouched.
   - **Partial state & backup safety**: If an earlier patcher applied only Gate 1, `get_status()` reports `partial`; running **PATCH → `2`** fills in Gate 2 while **preserving the existing pristine `.agybak`** and without clobbering any standalone Orchestrator unlock.

Verified Antigravity APP builds (for reference only — the patcher scans signatures dynamically):

| Antigravity APP Version | `hasValidAuth` Offset (x64) | `ineligible` Occurrences |
| --- | --- | --- |
| `2.35.1` | `0x306462a` | 13 |
| `2.35.2` | `0x306462a` | 13 |
| `2.37.0` | `0x324f4aa` | 23 |

> For an in-depth Antigravity APP 2.37.0 PE layout, Go `pclntab` call chain, and per-occurrence `.rdata` audit, see [docs/antigravity-2.37.0-technical-summary.md](./docs/antigravity-2.37.0-technical-summary.md) (in Chinese).

### 3. Antigravity CLI (`agy`)

`agy` / `agy.exe` is a standalone Go binary patched at the machine-code level via `MultiGate.resolve_all()` across x86-64 and ARM64 (Linux glibc/musl, macOS, Windows — **verified through 1.5.22**):

- **x86-64**:
  - `CLI_GATE_X64` (`IneligibilityFromResult`): Replaces `cmp byte ptr [rax+8], 0` with `test rax, rax; nop` (`48 85 c0 90`);
  - `CLI_GATE_X64_RCX` (CLI 1.5.x+ inline `handleAuthResult.func1`): Replaces `cmp byte ptr [rcx+8], 0` with `test rcx, rcx; nop` (`48 85 c9 90`) so the caller immediately takes the eligible branch;
  - `CLI_GATE_ELIG_ERR_X64` (CLI 1.5.x+ `(*AuthStatus).EligibilityError`): Writes `xor eax, eax; xor ebx, ebx; ret` (`31 c0 31 db c3`) at function entry so local wait/TUI/`agy -p` paths always receive `nil`.
- **ARM64**:
  - Covers legacy `w1`, CLI 1.2.7+ inline `w2` (`mov w2, #1` / `22 00 80 52`), helper `w4` (`mov w4, #1` / `24 00 80 52`), and **CLI 1.5.22+** helper `w8` (`mov w8, #1` / `28 00 80 52`);
  - `CLI_GATE_ELIG_ERR_ARM64` (CLI 1.5.x+ `(*AuthStatus).EligibilityError`): Writes `mov x0, xzr; mov x1, xzr; ret` (`e0 03 1f aa e1 03 1f aa c0 03 5f d6`) at function entry.
- **Embedded `language_server` & Authenticode note**: When the monolithic `agy` binary embeds `authclient.(*PersonalAuthValidator).Validate` (present across all 1.5.21 / 1.5.22 builds), the patcher also sets `hasValidAuth=true` to cover `agy remote-control` (Hub / browser view) and `agy acp` server flows. Note that official Windows `agy.exe` builds carry a `Google LLC` Authenticode signature, which is invalidated when bytes are modified (restore from `.agybak` on systems enforcing strict Smart App Control or AppLocker code-signing policies).
- **Partial-state & backup safety**: Binaries patched by older single-gate patchers report `partial` and are upgraded in place while **preserving the pristine `.agybak`**; reversible via **RESTORE → `8`**. Official CLI release compatibility can be verified via `test-agy/test_cli_releases.py`.

> For an in-depth `agy` CLI 1.5.21 / 1.5.22 dual-chain architecture, Go `pclntab` symbol table, and cross-platform multi-gate offset baseline, see [docs/agy-cli-technical-summary.md](./docs/agy-cli-technical-summary.md) (in Chinese).

### 4. Google Antigravity VS Code Extension

The `google.google-antigravity` extension checks for updates and re-downloads its backend binary on startup and in the background. Both legacy and **minified 1.12.0 / 1.13.0+** `extension.js` builds are supported:

1. **Overwrite guard**:
   - **1.12.0 / 1.13.0+ (minified loader)**: Injects an early return in `acquire()` whenever both the target binary and its `.agybak` backup exist, bypassing manifest/sidecar checks and background overwrites;
   - **Legacy (`< 1.12`)**: Injects a skip-download check after `Checking Antigravity releases...` and forces `isChannelChanged = false`.
2. **Backend binary patch (`~/.gemini/bin`)**: Patches both `MANAGER_GATE` (`hasValidAuth=true`) and `CLI_GATE` on the downloaded `~/.gemini/bin/agy` (or `antigravity`) binary.

Creates `extension.js.vscodebak` before editing. Run **Developer: Reload Window** in VS Code afterward. Reversible via **RESTORE → `9`**.

### 5. Orchestrator Role Unlock (Standalone)

Orchestrator role candidate unlocking lives in its own dedicated **`ORCHESTRATOR` → `5` / `O`** menu section and reports an independent **`Orch:`** status line under each applicable target, completely decoupled from regular eligibility **`PATCH` (`1`–`4`)**:

- **Independent & order-agnostic**: Can be applied on its own without running `PATCH`, or combined in either order (`PATCH` first or Orchestrator unlock first). Both workflows share and preserve the single pristine `.agybak` backup, so **RESTORE** always recovers exact original bytes from any state.
- **Antigravity APP (`language_server` embedded renderer `main.js`)**:
  - Locates the unique deflate-compressed `main.js` inside `language_server`'s embedded ZIP archive and strips the `orchestrator-model-roles` Set check (`var d=new Set(...); ... && d.has(...)`) while keeping `!disabled`, `!isCustom`, `!== UNSPECIFIED`, coordinator exclusions, and default role model resolution intact;
  - Recompresses `main.js` into the existing ZIP slot with zero-padding and updated local/central CRC32 & size headers so file size and section offsets never change. Pre-Orchestrator builds are skipped automatically (`not_applicable`).
- **Antigravity CLI (`agy`) & IDE / VS Code bundled backend (`~/.gemini/bin/agy`)**:
  - **Go CLI (`CLI_ORCH_GATE` / `AtomicGateGroup`)**: Equal-length x86-64 and ARM64 patches on `cli/store/store.newOrchestratorRole` partition eligible catalogue models (`eligibleOrchestratorCandidate` continues to exclude `Custom`, `BYOM`, `MODEL_UNSPECIFIED`, and `gemini-pro-coordinator`/`gemini-pro-orchestrator*`) into two disjoint passes: pass 0 collects `base == allowed[0]` to preserve each role's default model (preferring `high` effort), and pass 1 collects `base != allowed[0]` so every other eligible chat model is offered in both pickers without duplicates. Older CLI builds without Orchestrator skip this gate automatically;
  - **Embedded Hub UI**: Applies the same in-place `main.js` ZIP role-filter patch to the monolithic `agy` binary to cover `agy remote-control` Hub / browser views.

---

## 🔍 Auto-Discovery & Version Detection

### Discovery Order

- **Antigravity IDE (`main.js`)**: CLI argument → current directory (`./main.js`) → standard paths (Windows `%LOCALAPPDATA%\Programs\Antigravity IDE`; Linux `/usr/share/antigravity-ide`, `/opt/Antigravity IDE`; macOS `/Applications/Antigravity IDE.app`, `~/Applications/Antigravity IDE.app`) → Windows Uninstall Registry key `{AA73B3E3-C6C8-45C8-B1DC-4AE56C751432}_is1`.
- **Antigravity APP (`language_server`)**: `PATH` → standard installation paths / Scoop / Registry on Windows, `/opt`, `/usr`, `~/.local/share` on Linux, and `/Applications`, `~/Applications` on macOS (`resources/bin/language_server(.exe)`). When multiple copies exist, the newest by mtime is chosen.
- **Antigravity CLI (`agy`)**: CLI argument / custom path → `PATH` → standard paths & Scoop on Windows; `/usr/local/bin`, `/opt/antigravity/bin`, `~/.local/bin` on POSIX.
- **VS Code extension (`extension.js`)**: `VSCODE_EXTENSIONS` env var or `~/.vscode/extensions`, `~/.vscode-insiders/extensions`, `~/.vscode-oss/extensions`, `~/.vscode-server/extensions`, matching the newest `google.google-antigravity-*` directory.

### Version Detection

| Target / Platform | Method | Minimum Supported Version |
| --- | --- | --- |
| **Antigravity APP** | Reads `version` from `package.json` inside `app.asar` (or `.antigravity-server/bin/<ver>`) | `>= 2.15.0` |
| **Antigravity IDE (All OSes)** | Reads `ideVersion` from target `product.json` first, falling back to Windows Registry / `Info.plist` / `dpkg` / `rpm` | `>= 2.5.5` |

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

> Note: The data folder is named `Antigravity` for Antigravity APP and `Antigravity IDE` for Antigravity IDE.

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
Almost always caused by auto-discovery picking up an unrelated `main.js` (e.g., from another project in the current working directory). Verify the `Target` path shown in the menu, or use **TOOLS → `12`** to point to the real Antigravity IDE folder.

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

# Run Antigravity APP client-gate unit tests
python -m unittest test_manager_ineligible -v

# Run IDE, bundled backend, and CLI multi-gate unit tests from repo root
cd ..
python -m unittest discover -s tests -v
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
- **Automated multi-platform CI & GitHub Release** ([.github/workflows/release.yml](./.github/workflows/release.yml)):
  Pushing a version tag (e.g. `git tag v1.5.0 && git push origin v1.5.0`) or running the `Build & Release` workflow via `workflow_dispatch` builds, smoke-tests, and publishes all 5 standalone binaries (`Open_AG_Patcher_Windows.exe`, `Open_AG_Patcher_Windows_arm64.exe`, `Open_AG_Patcher_Linux`, `Open_AG_Patcher_Linux_arm64`, `Open_AG_Patcher_macOS` Universal2) plus `SHA256SUMS.txt`.

---

## 📁 Project Structure

```text
.
├── README.md                                   # Simplified Chinese README
├── README_EN.md                                # English README
├── LICENSE                                     # GPL-3.0 License
├── .github/workflows/release.yml               # Multi-platform matrix build & GitHub Release workflow
├── docs/
│   ├── agy-cli-technical-summary.md            # Antigravity CLI (agy) dual-chain & multi-gate summary
│   └── antigravity-2.37.0-technical-summary.md # Antigravity APP 2.37.0 technical analysis baseline
├── source/
│   ├── main.py                                 # Entry point (privilege elevation & CLI launch)
│   ├── requirements.txt                        # Runtime & build dependencies
│   ├── build.txt                               # Per-OS PyInstaller build commands
│   ├── version.txt                             # Windows PE version info
│   ├── icon.ico                                # Application icon
│   ├── test_manager_ineligible.py              # Antigravity APP 2.35.1+ client-gate unit tests
│   └── patcher/
│       ├── constants.py                        # Version constants & registry keys
│       ├── i18n.py                             # English / Simplified Chinese i18n & settings persistence
│       ├── cli.py                              # Interactive CLI menu & user prompts
│       ├── ide/                                # Antigravity IDE (main.js, 2.9+ bundled backend & direct CLI flags)
│       ├── manager/                            # Antigravity APP (language_server) discovery, dual-gate & standalone Orchestrator unlock
│       ├── agy/                                # Antigravity CLI (agy) discovery, eligibility & standalone Orchestrator unlock
│       ├── vscode/                             # VS Code extension & ~/.gemini/bin patcher
│       └── utils/                              # Elevation, atomic replace, embedded UI unlock, signing & updater
├── tests/                                      # IDE, bundled backend, Orchestrator, i18n & CLI unit tests
│   ├── test_backend.py
│   ├── test_i18n.py
│   ├── test_ide.py
│   └── test_orchestrator.py
└── test-agy/
    ├── AGENTS.md                               # CLI signature verification & reverse-engineering guide
    └── test_cli_releases.py                    # Official CLI release signature regression test
```

---

## 📜 License & Attribution

- Licensed under **GPL-3.0**. See [LICENSE](./LICENSE) for the full text.
- Upstream project: [AvenCores/open-antigravity-patcher](https://github.com/AvenCores/open-antigravity-patcher) / [trustybird/AvenCores-open-antigravity-patcher](https://github.com/trustybird/AvenCores-open-antigravity-patcher).
- Portions of this project incorporate ideas and solutions from [QNIX-Dev/eligibility-antigravity-patcher](https://github.com/QNIX-Dev/eligibility-antigravity-patcher) (MIT License), [Fanch-hui/agy-lab](https://github.com/Fanch-hui/agy-lab) (MIT License, in-place embedded renderer ZIP `main.js` patching concept), [Tupopika228/AvenCores-open-antigravity-patcher](https://github.com/Tupopika228/AvenCores-open-antigravity-patcher), and [Fussion-puff/AvenCores-open-antigravity-patcher](https://github.com/Fussion-puff/AvenCores-open-antigravity-patcher) (GPL-3.0), retaining original copyright notices and attribution.
