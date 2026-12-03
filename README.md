<div align="center">

# 🔑 Open AG Patcher

**简体中文** | [English](./README_EN.md)

[![Python](https://img.shields.io/badge/Python-3.x-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54)](https://www.python.org/)
[![Version](https://img.shields.io/badge/Version-1.5.0-2ea44f?style=for-the-badge)](./source/patcher/constants.py)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-555555?style=for-the-badge)](#环境要求)
[![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=for-the-badge)](./LICENSE)

面向 **Antigravity APP**、**Antigravity IDE**、**Antigravity CLI (`agy`)** 与 **Google Antigravity VS Code 扩展** 的开源客户端地区/资格检查与 Orchestrator 角色解限补丁工具，支持备份与一键还原。

</div>

---

## 目录

- [功能特性](#-功能特性)
- [快速开始](#-快速开始)
  - [交互菜单说明](#交互菜单说明)
  - [命令行运行](#命令行运行)
  - [macOS 使用说明](#macos-使用说明)
- [补丁原理](#-补丁原理)
  - [Antigravity IDE (`main.js` & 2.9+ 捆绑后端)](#1-antigravity-ide-mainjs--29-捆绑后端)
  - [Antigravity APP (`language_server`)](#2-antigravity-app-language_server)
  - [Antigravity CLI (`agy`)](#3-antigravity-cli-agy)
  - [Google Antigravity VS Code 扩展](#4-google-antigravity-vs-code-扩展)
  - [Orchestrator 角色解限（独立功能）](#5-orchestrator-角色解限独立功能)
- [自动发现与版本检测](#-自动发现与版本检测)
- [权限提升与 macOS 签名说明](#-权限提升与-macos-签名说明)
- [常见错误排查](#-常见错误排查)
- [环境要求与从源码构建](#-环境要求与从源码构建)
- [项目结构](#-项目结构)
- [许可证与致谢](#-许可证与致谢)

---

## 🌟 功能特性

- **多目标自动发现**：自动扫描 Windows 注册表、标准安装目录及 `PATH`，定位 Antigravity APP、Antigravity IDE、Antigravity CLI (`agy`) 及 VS Code `google.google-antigravity` 扩展。
- **Antigravity APP (`language_server`) 双门控补丁**：
  - 基于 x86-64 / ARM64 机器码签名修补 `hasValidAuth=true`；
  - 针对 **Antigravity APP 2.35.1+（已验证至 2.37.0）** 新增客户端门控 `ineligible -> inexigible`（10 字节等长替换，不改变文件大小和偏移）；
  - 支持 `partial`（半补丁）状态识别与增量补齐，重打补丁时自动保护原始 `.agybak` 备份不被覆盖。
- **Antigravity IDE (`main.js` + 2.9+ 捆绑后端) 补丁**：绕过 `isGoogleInternal` 检查并自动清理 VS Code 字节码缓存；针对 **Antigravity IDE 2.9+** 同步修补内置扩展加载器（`extensions/agy/vscode/extension.js`）及捆绑后端 `~/.gemini/bin/agy`（同时解除 `hasValidAuth` 与 CLI 资格门控），支持 `--check-ide` / `--patch-ide` / `--restore-ide` 非交互命令。
- **Antigravity CLI (`agy`) 全架构多门控补丁**：通过 `MultiGate` 在机器码层面移除 x86-64 / ARM64 的「Eligibility Check」拦截，完整覆盖 **CLI 1.5.21 / 1.5.22+**（Linux glibc/musl、macOS、Windows）：x86-64 同步修补 `IneligibilityFromResult` (`rax`)、`handleAuthResult.func1` (`rcx`)、`(*AuthStatus).EligibilityError` 与内嵌 `language_server` 认证门控；ARM64 同步修补 `w1`/`w2`/`w4`/`w8`、`(*AuthStatus).EligibilityError` 与内嵌 `language_server` 认证门控。
- **VS Code 扩展补丁（支持 1.12 / 1.13+ 压缩版）**：同时兼容旧版与 **1.12.0 / 1.13.0+ 压缩混淆版** `extension.js` 防覆写保护，并对 `~/.gemini/bin` 中的后端二进制同步应用 `hasValidAuth` 与 CLI 资格门控补丁。
- **Orchestrator 角色候选解限（独立功能，主菜单 `5` / `O`）**：与常规地区/资格 `PATCH`（`1`–`4`）完全解耦，可独立按需启用、与 `PATCH` 任意先后组合且自动保留纯净原始 `.agybak` 备份：
  - **Antigravity APP**：原地修补 `language_server` 内嵌 ZIP 中的渲染器 `main.js`，移除 `orchestrator-model-roles` 集合过滤，保留 `disabled` / `Custom` / 编排器自身等安全排除项及原默认首选模型；
  - **Antigravity CLI (`agy`) 与 IDE / VS Code 捆绑后端 (`~/.gemini/bin/agy`)**：通过 `AtomicGateGroup` 对 `cli/store/store.newOrchestratorRole` 实施 x86-64 / ARM64 二阶段无重复划分修补（保留各角色 `allowed[0]` 默认首选模型与 `high` 档位，同时放开其余全部合规模型），并同步修补单体二进制内嵌的 `remote-control` Hub 前端 `main.js`。
- **安全可逆**：修改前自动备份（`.bak` / `.agybak` / `.vscodebak`）；Linux/macOS 使用同目录临时文件 + `fsync` + `os.replace` 原子替换（保留权限与属主，拒绝修改符号链接，运行中进程不阻塞替换）；macOS 修改后自动执行 ad-hoc 重签名并移除 quarantine 属性。
- **跨平台提权、中英双语切换与更新检查**：内置 **简体中文 / English** 界面实时切换（支持自动识别系统语言、主菜单 `14` / `L` 键一键切换并持久化保存，以及 `--lang zh` / `--lang en` 启动参数）；Windows 自动请求 UAC，Linux/macOS 提示 `sudo` 提权；支持启动自动检查和手动检查更新。

---

## 🚀 快速开始

1. 先完全退出正在运行的 Antigravity IDE 或 Antigravity APP（Windows 也可在提示时由补丁工具自动结束相关进程）。
2. 运行已构建的可执行文件（或从源码启动），按提示授予管理员/root 权限。
3. 在主菜单中选择对应的补丁或恢复项。

### 交互菜单说明

| 菜单编号 | 菜单项 | 说明 |
| --- | --- | --- |
| **PATCH** | | |
| `1` | Antigravity IDE patch | 修补 Antigravity IDE 的 `main.js`（及 2.9+ 内置扩展与 `~/.gemini/bin/agy` 捆绑后端资格门控） |
| `2` | Antigravity APP patch | 修补 Antigravity APP 的 `language_server`（认证与客户端资格双门控） |
| `3` | Antigravity CLI (agy) patch | 修补 `agy` / `agy.exe` 二进制（移除全平台 Eligibility Check 与内嵌服务认证门控） |
| `4` | Antigravity VS Code Patch | 修补 `google.google-antigravity`（含 1.12/1.13+）的 `extension.js` 及 `~/.gemini/bin/agy` 资格门控 |
| **ORCHESTRATOR** | | |
| `5` / `O` | Orchestrator role unlock | **独立功能子菜单**：分别或一键解限 APP (`language_server`)、CLI (`agy`) 与 IDE / VS Code 捆绑后端 (`~/.gemini/bin/agy`) 的 Orchestrator 角色候选限制，也可直接从 `.agybak` 还原 |
| **RESTORE** | | |
| `6` | Antigravity IDE | 从备份恢复原始 `main.js`（及 2.9+ 捆绑后端） |
| `7` | Antigravity APP | 从 `.agybak` 恢复原始 `language_server` |
| `8` | Antigravity CLI | 从 `.agybak` 恢复原始 `agy` / `agy.exe` |
| `9` | Antigravity VS Code extension | 从 `.vscodebak` 恢复 `extension.js`（并可选恢复 `~/.gemini/bin` 二进制） |
| **TOOLS** | | |
| `10` | Check for updates | 检查 GitHub 最新版本 |
| `11` | Open GitHub repository | 在浏览器中打开项目仓库 |
| `12` | Select custom path | 手动指定 IDE / APP / CLI / VS Code 扩展的目标路径 |
| `13` | About program | 查看程序版本与相关信息 |
| `14` / `L` | Language / 语言切换 | 在 **简体中文** 与 **English** 界面之间实时切换并自动记住偏好 |
| **`0`** | **Exit** | 退出程序 |

### 命令行运行

从源码目录启动：

```bash
cd source
python main.py
```

也可以直接通过命令行参数指定安装目录或目标文件：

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

# Antigravity IDE 非交互直连命令（检查 / 修补 / 还原）
python main.py --check-ide
python main.py --patch-ide "C:\Users\<username>\AppData\Local\Programs\Antigravity IDE"
python main.py --restore-ide "C:\Users\<username>\AppData\Local\Programs\Antigravity IDE"

# 显式指定界面语言（简体中文 / English）
python main.py --lang zh
python main.py --lang en
```

> 若当前工作目录中直接存在 `main.js`，工具会优先使用该文件，请避免在包含其他项目 `main.js` 的目录直接运行 `python main.py`。

### macOS 使用说明

1. **从源码运行（推荐）**：
   ```bash
   cd source
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python3 main.py "/Applications/Antigravity.app"
   ```
   若应用位于 `/Applications`，脚本会自动提示通过 `sudo` 提权；位于 `~/Applications` 时一般无需 `sudo`。
2. **自行构建可执行文件后运行**：
   ```bash
   cd source/dist
   chmod +x Open_AG_Patcher_macOS
   xattr -dr com.apple.quarantine Open_AG_Patcher_macOS
   sudo ./Open_AG_Patcher_macOS
   ```
3. **验证重签名结果**：
   补丁或还原完成后工具会自动执行 ad-hoc 重签名，可通过以下命令确认：
   ```bash
   codesign -dv /Applications/Antigravity.app 2>&1 | grep Signature
   # 预期输出：Signature=adhoc
   ```

---

## 🔬 补丁原理

> ⚠️ **作用范围说明**：本工具仅修改本地客户端文件以移除客户端侧门控，**无法**绕过 Google 服务端基于账户许可或 IP 出口地区的校验。使用服务端接口仍需受支持地区的网络出口与有效账号状态。

### 1. Antigravity IDE (`main.js` & 2.9+ 捆绑后端)

将认证流程中 `resetIsTierGCPTos()` 之后的 `this.<var>.isGoogleInternal` 检查替换为无条件 `true`：

```text
resetIsTierGCPTos(),this.XXX.isGoogleInternal  ->  resetIsTierGCPTos(),true
```

- **IDE 2.9+ 捆绑后端联动修补**：自 Antigravity IDE 2.9 起，内置扩展 `extensions/agy/vscode/extension.js` 会下载并拉起独立后端 `~/.gemini/bin/agy`。补丁在写入前会统一校验全部签名：为内置加载器注入 `.agybak` 存在性守卫（防止后台更新覆写已修补二进制），并对 `~/.gemini/bin/agy` 同时应用 `MANAGER_GATE`（`hasValidAuth=true`）与对应架构的 `CLI_GATE`。
- **安全备份与缓存清理**：应用补丁后自动清理 `CachedData` 与 `Code Cache/js` 缓存目录；IDE 版本升级后重打补丁会自动将旧备份归档为 `main.js.bak.<timestamp>` 并保存新版纯净备份，可通过 **RESTORE → `6`**（或 `--restore-ide`）完整还原。

### 2. Antigravity APP (`language_server`)

`language_server` / `language_server.exe` 是 Antigravity APP 的 Go 后端服务。资格补丁（**PATCH → `2`**）同步处理两道门控：

1. **Gate 1 — `hasValidAuth=true`（机器码签名修补）**
   - **x86-64**（Windows / Linux x64 / Intel Mac）：将 `cmp byte ptr [rax+8], 0; je short` 替换为 `mov byte ptr [rax+8], 1; nop; nop`（`\xc6\x40\x08\x01\x90\x90`）。
   - **ARM64**（Linux arm64 / Apple Silicon macOS）：将 `ldrb w3, [x0, #8]; tbz w3, #0, skip` 替换为 `mov w3, #1; strb w3, [x0, #8]`（`\x23\x00\x80\x52\x03\x20\x00\x39`）。
2. **Gate 2 — `ineligible -> inexigible`（Antigravity APP 2.35.1+ 客户端门控）**
   - 从 2.35.1 起，即使 `hasValidAuth` 已被置为 `true`，客户端仍会因响应中的 `ineligible` 字段停止并报 `failure_kind=ineligible`。
   - 补丁将只读数据段中的全部 `ineligible` 字面量等长替换为 `inexigible`（10 字节 → 10 字节），保持 PE/ELF/Mach-O 大小和所有偏移不变；对不含该字面量的旧版本自动跳过。
   - **状态与备份保护**：若旧版补丁仅修补了 Gate 1，`get_status()` 会识别为 `partial`，再次执行 **PATCH → `2`** 会自动补全 Gate 2 并**保留已有的纯净 `.agybak`**，且不会破坏已单独应用的 Orchestrator 角色解限。

已验证的 Antigravity APP 版本参考（工具按签名动态定位，不硬编码偏移或次数）：

| Antigravity APP 版本 | `hasValidAuth` 偏移 (x64) | `ineligible` 出现次数 |
| --- | --- | --- |
| `2.35.1` | `0x306462a` | 13 |
| `2.35.2` | `0x306462a` | 13 |
| `2.37.0` | `0x324f4aa` | 23 |

> 关于 Antigravity APP 2.37.0 的 PE 布局、Go `pclntab` 调用链与 23 处 `.rdata` 偏移逐条审计，可参阅技术文档：[docs/antigravity-2.37.0-technical-summary.md](./docs/antigravity-2.37.0-technical-summary.md)。

### 3. Antigravity CLI (`agy`)

`agy` / `agy.exe` 为独立 Go 可执行文件，通过 `MultiGate.resolve_all()` 支持 x86-64 与 ARM64（Linux glibc/musl、macOS、Windows，已验证至 **1.5.22**）多点机器码修补：

- **x86-64**：
  - `CLI_GATE_X64`（`IneligibilityFromResult`）：将 `cmp byte ptr [rax+8], 0` 替换为 `test rax, rax; nop`（`48 85 c0 90`）；
  - `CLI_GATE_X64_RCX`（CLI 1.5.x+ `handleAuthResult.func1` 内联检查）：将调用方 `cmp byte ptr [rcx+8], 0` 替换为 `test rcx, rcx; nop`（`48 85 c9 90`），使认证流程直接进入 `eligible` 分支；
  - `CLI_GATE_ELIG_ERR_X64`（CLI 1.5.x+ `(*AuthStatus).EligibilityError`）：在函数入口写入 `xor eax, eax; xor ebx, ebx; ret`（`31 c0 31 db c3`），令本地等待/TUI/打印模式（`agy -p`）恒返回 `nil`。
- **ARM64**：
  - 覆盖旧版 `w1`、CLI 1.2.7+ 内联 `w2`（`mov w2, #1` / `22 00 80 52`）、辅助函数 `w4`（`mov w4, #1` / `24 00 80 52`）及 **CLI 1.5.22+** 重编译后的 `w8`（`mov w8, #1` / `28 00 80 52`）；
  - `CLI_GATE_ELIG_ERR_ARM64`（CLI 1.5.x+ `(*AuthStatus).EligibilityError`）：在函数入口写入 `mov x0, xzr; mov x1, xzr; ret`（`e0 03 1f aa e1 03 1f aa c0 03 5f d6`），与 x86-64 保持完全对等。
- **内嵌 `language_server` 联动与数字签名说明**：若单体 `agy` 二进制内嵌了 `authclient.(*PersonalAuthValidator).Validate`（`1.5.21` / `1.5.22` 全平台均含），补丁会同步将其置为 `hasValidAuth=true`，覆盖 `agy remote-control`（Hub / 浏览器视图）与 `agy acp` 服务链路。注意官方 Windows 版 `agy.exe` 附带 `Google LLC` Authenticode 签名，修补后原数字签名失效（若系统启用了强制签名的 Smart App Control / AppLocker 策略，可通过 `.agybak` 还原）。
- **半补丁保护与安全校验**：旧版单门控补丁过的二进制会被识别为 `partial`，重打补丁时仅补齐缺失门控并**保留原始纯净 `.agybak`**；通过 **RESTORE → `8`** 从 `.agybak` 还原。可使用 `test-agy/test_cli_releases.py` 对官方最新 CLI 全平台发布包进行回归校验。

> 关于 `agy` CLI 1.5.21 / 1.5.22 的双链路认证架构、Go `pclntab` 符号表与跨平台多门控偏移基线，可参阅技术文档：[docs/agy-cli-technical-summary.md](./docs/agy-cli-technical-summary.md)。

### 4. Google Antigravity VS Code 扩展

扩展 `google.google-antigravity` 启动及后台检查更新时会校验并重新下载后端二进制。补丁兼容经典版与 **1.12.0 / 1.13.0+ 压缩混淆版** `extension.js`：

1. **注入防覆写保护**：
   - **1.12.0 / 1.13.0+（压缩版加载器）**：在 `acquire()` 解析目标路径后注入守卫，当目标二进制与其 `.agybak` 备份同时存在时直接返回本地路径，跳过 manifest/sidecar 校验与后台覆写；
   - **旧版（`< 1.12`）**：在 `Checking Antigravity releases...` 后注入跳过下载逻辑，并将 `isChannelChanged` 置为 `false`。
2. **联动修补 `~/.gemini/bin` 后端二进制**：自动定位最新的 `~/.gemini/bin/agy`（或 `antigravity`），同步应用 `MANAGER_GATE`（`hasValidAuth=true`）与全套 `CLI_GATE`。

原文件备份为 `extension.js.vscodebak`，修改后需在 VS Code 中执行 **Developer: Reload Window** 生效，可通过 **RESTORE → `9`** 还原。

### 5. Orchestrator 角色解限（独立功能）

Orchestrator 角色解限位于主菜单独立的 **`ORCHESTRATOR` → `5` / `O`** 入口，并在主界面的每个适用目标下通过独立的 **`编排器:` (`Orch:`)** 状态行展示，与常规地区/资格补丁 **`PATCH`（`1`–`4`）** 完全解耦：

- **可单独使用或任意先后组合**：用户可仅运行 Orchestrator 角色解限而不应用资格补丁，也可按任意顺序（先 `PATCH` 后解限，或先解限后 `PATCH`）叠加；两种流程共享同一份原始纯净 `.agybak` 备份且互不覆写，**RESTORE** 可从任意中间状态完整还原为官方原版。
- **Antigravity APP（`language_server` 内嵌渲染器 `main.js`）**：
  - 定位 `language_server` 内嵌 ZIP 归档中唯一的 Deflate 压缩 `main.js`，移除角色下拉框中的 `orchestrator-model-roles` 集合白名单过滤（`var d=new Set(...); ... && d.has(...)`），保留 `!disabled`、`!isCustom`、`!== UNSPECIFIED`、编排器自身虚拟项排除与原有的默认模型解析逻辑；
  - 重压缩后原地写回原槽位并零字节填充，同步更新 ZIP Local Header 与 Central Directory 的 CRC32 和大小元数据，保持文件体积与所有节偏移不变；对不含 Orchestrator 模块的旧版自动按 `not_applicable` 跳过。
- **Antigravity CLI（`agy`）与 IDE / VS Code 捆绑后端（`~/.gemini/bin/agy`）**：
  - **Go 终端侧（`CLI_ORCH_GATE` / `AtomicGateGroup`）**：针对 `cli/store/store.newOrchestratorRole` 实施 x86-64 与 ARM64 等长机器码修补，将合规候选集（经 `eligibleOrchestratorCandidate` 排除 `Custom`、`BYOM`、`MODEL_UNSPECIFIED` 与 `gemini-pro-coordinator`/`gemini-pro-orchestrator*`）划分为不重叠的两轮：第 0 轮收集 `base == allowed[0]` 以保持官方为 Orchestrator 与 Executor 分别设定的默认首选模型（优先 `high` 档位），第 1 轮收集 `base != allowed[0]` 纳入账号下其余全部对话模型，无重复条目且在早期版本中自动跳过；
  - **内嵌 Hub 视图侧**：同步对单体 `agy` 二进制内嵌的 `main.js` ZIP 应用原地角色过滤移除补丁，覆盖 `agy remote-control` Hub / 浏览器视图。

---

## 🔍 自动发现与版本检测

### 目标查找顺序

- **Antigravity IDE (`main.js`)**：命令行参数 → 当前目录 `./main.js` → 标准目录（Windows `%LOCALAPPDATA%\Programs\Antigravity IDE`；Linux `/usr/share/antigravity-ide`、`/opt/Antigravity IDE`；macOS `/Applications/Antigravity IDE.app`、`~/Applications/Antigravity IDE.app`）→ Windows 卸载注册表键 `{AA73B3E3-C6C8-45C8-B1DC-4AE56C751432}_is1`。
- **Antigravity APP (`language_server`)**：`PATH` → Windows 标准安装目录 / Scoop / 注册表、Linux `/opt` & `/usr` & `~/.local/share`、macOS `/Applications` & `~/Applications` 下的 `resources/bin/language_server(.exe)`；多个版本并存时按修改时间选择最新。
- **Antigravity CLI (`agy`)**：命令行参数 / 自定义路径 → `PATH` → Windows 标准目录与 Scoop、POSIX `/usr/local/bin`、`/opt/antigravity/bin`、`~/.local/bin` 等。
- **VS Code 扩展 (`extension.js`)**：`VSCODE_EXTENSIONS` 环境变量或 `~/.vscode/extensions`、`~/.vscode-insiders/extensions`、`~/.vscode-oss/extensions`、`~/.vscode-server/extensions` 等目录下的最新 `google.google-antigravity-*`。

### 版本检测方式

| 目标 / 平台 | 检测方式 | 最低版本要求 |
| --- | --- | --- |
| **Antigravity APP** | 读取 `app.asar` 内 `package.json` 的 `version`（或 `.antigravity-server/bin/<ver>`） | `>= 2.15.0` |
| **Antigravity IDE（全平台）** | 优先读取目标目录 `product.json` 的 `ideVersion`，回退至 Windows 注册表 / `Info.plist` / `dpkg` / `rpm` | `>= 2.5.5` |

---

## 🛡️ 权限提升与 macOS 签名说明

- **Windows**：未处于管理员权限时自动通过 `ShellExecuteW(..., "runas")` 请求 UAC 提权（可设置环境变量 `SKIP_ELEVATION=1` 跳过）。
- **Linux / macOS**：非 root 运行时提示通过 `sudo` 重新启动；用户配置写入会自动定位到原始调用用户（`SUDO_USER` / `SUDO_UID`），而非 `/root`。
- **macOS 重签名与权限故障**：
  - 修改 `.app` 内文件会破坏原有代码签名，Hardened Runtime 会阻止应用启动。工具在补丁与还原后均会自动执行 `codesign --force --deep --sign -` 与 `xattr -dr com.apple.quarantine`（需要 Xcode Command Line Tools：`xcode-select --install`）。
  - 若遇 `Errno 1 Operation not permitted`：请在 **系统设置 → 隐私与安全性 → 完全磁盘访问权限** 中授权终端，并对 `.app` 执行 `sudo xattr -rd com.apple.quarantine /Applications/Antigravity\ IDE.app`。
  - 扫描已签名 Mach-O 二进制时工具自动改用内存读取而非 `mmap`，避免触发内核 `CODESIGNING SIGKILL`。

---

## ⚠️ 常见错误排查

### 1. `HTTP 403 Forbidden` / `SUBSCRIPTION_REQUIRED (#3501)` / `You do not have a valid license`
属于 Google 服务端账户许可或地区策略限制，并非本地补丁失效。本地补丁无法授予账号许可，请切换至受支持地区的 Google 账号或配置有效订阅。

### 2. `HTTP 500 Internal Server Error`
服务端内部异常，通常与当前账号地区或会话状态有关；建议更换受支持地区的 Google 账号重试。

### 3. `HTTP 400 Bad Request` (`User location is not supported for the API use`)
服务端识别到当前网络出口位于不受支持地区（部分常规 VPN/代理节点也可能被识别）。请确认：
- 已应用对应产品的补丁；
- 更换干净的受支持地区网络出口或专用分流 DNS。

### 4. `HTTP 429 Too Many Requests` / `RESOURCE_EXHAUSTED`
配额/会话缓存受限时，可重置客户端数据目录以获取新会话，并选择性保留聊天记录（不要复制旧 `settings.json`）：

> 提示：Antigravity APP 数据目录名为 `Antigravity`，Antigravity IDE 为 `Antigravity IDE`，请按实际目录名替换。

- **Windows (PowerShell)**：完全退出应用后执行：
  ```powershell
  Move-Item "$env:APPDATA\Antigravity" "$env:USERPROFILE\Desktop\Antigravity-backup"
  # 重新启动并登录验证正常后，再次退出应用，按需恢复聊天记录：
  Remove-Item -Recurse -Force "$env:APPDATA\Antigravity\User\globalStorage", "$env:APPDATA\Antigravity\User\workspaceStorage"
  Copy-Item -Recurse "$env:USERPROFILE\Desktop\Antigravity-backup\User\globalStorage" "$env:APPDATA\Antigravity\User\"
  Copy-Item -Recurse "$env:USERPROFILE\Desktop\Antigravity-backup\User\workspaceStorage" "$env:APPDATA\Antigravity\User\"
  ```
- **macOS**：数据目录为 `~/Library/Application Support/Antigravity`，先 `mv` 备份并重登，再按需仅拷回 `User/globalStorage` 与 `User/workspaceStorage`。
- **Linux**：数据目录为 `${XDG_CONFIG_HOME:-~/.config}/Antigravity`，流程同上。
- 重置数据目录不会破坏已修补的 `main.js` 或 `language_server`。

### 5. `✗ isGoogleInternal -> true (auth) — pattern not found`
绝大多数情况下是自动定位到了错误的 `main.js`（例如当前目录存在其他 Electron/Node 项目的 `main.js`）。请在菜单中核对 `Target` 路径，或使用 **TOOLS → `12`** 手动指定真实的 Antigravity IDE 目录。

---

## 🛠️ 环境要求与从源码构建

### 环境要求

- **Python** `3.x`
- **依赖包**：`packaging`（构建可执行文件另需 `pyinstaller`，见 [source/requirements.txt](./source/requirements.txt)）
- **操作系统**：Windows / Linux / macOS（macOS 需安装 Xcode Command Line Tools 以提供 `codesign`）

### 安装依赖与运行测试

```bash
cd source
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt

# 运行 Antigravity APP 客户端门控单元测试
python -m unittest test_manager_ineligible -v

# 在仓库根目录运行 IDE、捆绑后端与 CLI 多门控单元测试
cd ..
python -m unittest discover -s tests -v
```

校验官方最新 `agy` CLI 发布包签名（需联网下载发布包，详见 [test-agy/AGENTS.md](./test-agy/AGENTS.md)）：

```bash
python -m unittest discover -s test-agy -v
```

### 使用 PyInstaller 构建可执行文件

在 `source/` 目录激活虚拟环境后按平台执行（完整命令见 [source/build.txt](./source/build.txt)）：

- **Windows**：
  ```bash
  pyinstaller --onefile --uac-admin --icon=icon.ico --name="Open_AG_Patcher_Windows" --noupx --clean --version-file=version.txt --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```
- **Linux**：
  ```bash
  pyinstaller --onefile --icon=icon.ico --name="Open_AG_Patcher_Linux" --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```
- **macOS (Universal2)**：
  ```bash
  pyinstaller --onefile --name="Open_AG_Patcher_macOS" --target-arch universal2 --hidden-import=packaging --hidden-import=packaging.version --hidden-import=packaging.specifiers --hidden-import=packaging.requirements main.py
  ```
- **GitHub Actions 自动多平台打包与发版**（[.github/workflows/release.yml](./.github/workflows/release.yml)）：
  推送版本标签（如 `git tag v1.5.0 && git push origin v1.5.0`）或在 Actions 页面手动触发 `Build & Release` 工作流，即可并行构建并通过冒烟测试后自动发布 5 个全平台产物（`Open_AG_Patcher_Windows.exe`、`Open_AG_Patcher_Windows_arm64.exe`、`Open_AG_Patcher_Linux`、`Open_AG_Patcher_Linux_arm64`、`Open_AG_Patcher_macOS` Universal2）及 `SHA256SUMS.txt`。

---

## 📁 项目结构

```text
.
├── README.md                                  # 简体中文文档
├── README_EN.md                               # English documentation
├── LICENSE                                    # GPL-3.0 许可证
├── .github/workflows/release.yml              # 全平台矩阵打包与自动发版工作流
├── docs/
│   ├── agy-cli-technical-summary.md           # Antigravity CLI (agy) 双链路架构与多门控技术总结
│   └── antigravity-2.37.0-technical-summary.md # Antigravity APP 2.37.0 深度技术分析与维护基线
├── source/
│   ├── main.py                                # 入口（权限检查与 CLI 启动）
│   ├── requirements.txt                       # 运行与构建依赖
│   ├── build.txt                              # 各平台 PyInstaller 构建命令
│   ├── version.txt                            # Windows PE 版本资源信息
│   ├── icon.ico                               # 应用图标
│   ├── test_manager_ineligible.py             # Antigravity APP 2.35.1+ 客户端门控单元测试
│   └── patcher/
│       ├── constants.py                       # 版本号、最低版本与常量定义
│       ├── i18n.py                            # 简体中文 / English 双语切换与偏好持久化
│       ├── cli.py                             # 交互式菜单与控制台流程
│       ├── ide/                               # Antigravity IDE (main.js、2.9+ 捆绑后端与直连 CLI 命令)
│       ├── manager/                           # Antigravity APP (language_server) 发现、双门控与独立 Orchestrator 解限
│       ├── agy/                               # Antigravity CLI (agy) 发现、资格与独立 Orchestrator 解限
│       ├── vscode/                            # VS Code 扩展与 ~/.gemini/bin 修补
│       └── utils/                             # 提权、原子替换、内嵌前端解限、重签名与更新检查
├── tests/                                     # IDE、捆绑后端、Orchestrator、i18n 与 CLI 单元测试
│   ├── test_backend.py
│   ├── test_i18n.py
│   ├── test_ide.py
│   └── test_orchestrator.py
└── test-agy/
    ├── AGENTS.md                              # CLI 签名验证与逆向维护指南
    └── test_cli_releases.py                   # 官方 CLI 全平台发布包签名回归测试
```

---

## 📜 许可证与致谢

- 本项目基于 **GPL-3.0** 协议开源，详见 [LICENSE](./LICENSE)。
- 上游项目源自 [AvenCores/open-antigravity-patcher](https://github.com/AvenCores/open-antigravity-patcher) / [trustybird/AvenCores-open-antigravity-patcher](https://github.com/trustybird/AvenCores-open-antigravity-patcher)。
- 部分实现参考并整合自 [QNIX-Dev/eligibility-antigravity-patcher](https://github.com/QNIX-Dev/eligibility-antigravity-patcher)（MIT License）、[Fanch-hui/agy-lab](https://github.com/Fanch-hui/agy-lab)（MIT License，内嵌渲染器 ZIP `main.js` 原地修补思路）、[Tupopika228/AvenCores-open-antigravity-patcher](https://github.com/Tupopika228/AvenCores-open-antigravity-patcher) 与 [Fussion-puff/AvenCores-open-antigravity-patcher](https://github.com/Fussion-puff/AvenCores-open-antigravity-patcher)（GPL-3.0），均保留原始版权与来源归属。
