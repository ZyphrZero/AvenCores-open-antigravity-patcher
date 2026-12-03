# AI 维护指南：`test-agy` 与 CLI 机器码门控

## 1. 模块用途

`test-agy/` 用于验证补丁引擎在 `google-antigravity/antigravity-cli` 官方最新发布版本的**全部 8 个平台构建包**（`linux` glibc/musl、`mac`、`windows` × `x64`/`arm64`）上的解耦与完整往返行为：
- 资格门控链路（`source/patcher/agy/patcher.py` 中的 `CLI_GATE`、`CLI_EMBEDDED_AUTH_GATE`），并校验其与 `ide/backend.py` 中 `transform_backend()` 的逐字节一致性且不修改 Orchestrator 门控；
- 独立 Orchestrator 角色解限链路（`CLI_ORCH_GATE` 与 `source/patcher/utils/orchestrator.py` 内嵌 Hub `main.js` 修补，通过 `transform_agy_orchestrator()` / `do_patch_agy_orchestrator()` 独立应用或与资格门控叠加）。
由于上游 Go 工具链升级或认证流程重构会导致寄存器分配和指令序列变化，本测试集可第一时间捕获未适配的新构建。

包含文件：
- `test_cli_releases.py` — 官方发布包回归测试脚本（仅使用 Python 标准库，无第三方依赖）。
- `__init__.py` — 供 `unittest discover` 识别包结构。

## 2. 运行方式

在仓库根目录执行：

```bash
python test-agy/test_cli_releases.py
python -m unittest discover -s test-agy -v
```

支持的环境变量：
- `AGY_RELEASE_TAG` — 指定测试某个版本标签而非 `latest`（例如 `1.5.22`）。
- `AGY_TEST_CACHE` — 指定发布包归档与解压缓存目录（8 个构建包压缩体积约 700 MB，建议本地复用缓存）。
- `GITHUB_TOKEN` — 避免触发 GitHub REST API 匿名速率限制。

**切勿将下载的二进制或缓存目录提交至版本库。** 测试仅在临时副本上验证补丁与还原往返，不修改缓存原件。

## 3. 门控架构与签名约定

- `Gate(sig, patched, fix, offset, desc, sig_anchor, arch)`：
  - `sig` / `patched` 为字节级正则（开启 `re.S`，使 `.` 可匹配包含 `0x0a` 在内的任意位移字节）。
  - `fix` 必须与被替换字节**严格等长**（绝不改变二进制文件体积与节偏移），且寄存器编号需与上下文 ABI 一致。
  - `sig_anchor` 为相对匹配起点固定偏移 `offset` 处的原始字面量字节，通过 C 级 `data.find` 预筛将 250 MB+ 二进制扫描速度提升百倍以上。
  - `arch`（`"x64"` / `"arm64"`）配合 PE/ELF/Mach-O 文件头预判跳过异构子门控，同时对无文件头的微型测试缓冲区保持全量扫描兼容。
- `MultiGate(...)`：将同一逻辑门控在不同架构或版本下的子签名聚合为一组。同一二进制可能同时命中多个同架构子门控（例如 x64 1.5.21+ 同时命中 `IneligibilityFromResult`、`handleAuthResult.func1` 与 `EligibilityError`），`resolve_all(data)` 会返回全部命中项并统一修补。
- 当前已注册门控（详见 `source/patcher/agy/patcher.py`）：
  - `CLI_GATE_X64` — x64 `IneligibilityFromResult`：`test rax,rax; je; cmp byte[rax+8],0; jne`，修补为 `48 85 c0 90`。
  - `CLI_GATE_X64_RCX` — x64（CLI 1.5.21+）外层 `(*ServerBackend).handleAuthResult.func1` 内联检查：`test rcx,rcx; je; cmp byte[rcx+8],0; jne; mov rax,rcx`，修补为 `48 85 c9 90`。
  - `CLI_GATE_ELIG_ERR_X64` — x64（CLI 1.5.x+）`(*AuthStatus).EligibilityError` 函数入口：`xor eax,eax; xor ebx,ebx; ret`（`31 c0 31 db c3`，Go amd64 `ABIInternal` 返回 `nil` error）。
  - `CLI_GATE_ARM64` — 早期 ARM64 构建（`w1` + 双栈溢出变体），修补为 `21 00 80 52`（`mov w1, #1`）。
  - `CLI_GATE_ARM64_W2` — ARM64（CLI 1.2.7+）外层 `handleAuthResult.func1` 内联主门控（`w2`），修补为 `22 00 80 52`。
  - `CLI_GATE_ARM64_W4` — ARM64（CLI 1.2.7–1.5.21）`IneligibilityFromResult` 辅助函数（`w4`），修补为 `24 00 80 52`。
  - `CLI_GATE_ARM64_W8` — ARM64（CLI 1.5.22+）重编译后的 `IneligibilityFromResult`（`w8` + `ldp x8,x9,[x0,#0x48]`），修补为 `28 00 80 52`。
  - `CLI_GATE_ELIG_ERR_ARM64` — ARM64（CLI 1.5.x+）`(*AuthStatus).EligibilityError` 函数入口：`mov x0,xzr; mov x1,xzr; ret`（`e0 03 1f aa e1 03 1f aa c0 03 5f d6`）。
  - `CLI_EMBEDDED_AUTH_GATE`（`OPTIONAL_GATES`）— 单体 CLI 内嵌 `language_server` 的 `authclient.(*PersonalAuthValidator).Validate`（x64 / arm64），供 `agy remote-control` 与 `agy acp` 链路使用。
  - `CLI_ORCH_GATE`（独立 Orchestrator 门控，不在 `OPTIONAL_GATES` 中，由 `AtomicGateGroup` 组合）— 单体 CLI 的 `cli/store/store.newOrchestratorRole` 二阶段无重复候选划分补丁（x64: `CLI_ORCH_HEAD_X64` + `CLI_ORCH_SEEN_X64` + `CLI_ORCH_CMP_X64`；ARM64: `CLI_ORCH_HEAD_ARM64` + `CLI_ORCH_CMP1_ARM64` + `CLI_ORCH_CMP2_ARM64`）；若组内仅部分子门控命中则抛出 `ValueError` 拒绝半修补，且不影响资格补丁。
  - 内嵌 Hub `main.js` 角色过滤移除（`utils/orchestrator.py`）— 由独立的 `transform_agy_orchestrator()` / `do_patch_agy_orchestrator()` 调用，原地重压缩单体 CLI 内嵌 ZIP 中的 `main.js`，移除 `orchestrator-model-roles` 集合过滤并写入 `/*agy-orch*/` 标记。

## 4. 当出现 `signature not found` 或门控漏检时的标准排查流程

1. 解压对应版本的问题构建包（`antigravity` / `antigravity.exe`）。
2. **优先解析 Go `pclntab` 符号表**：Go 1.20+ 的 `pcHeader` 魔数为 `\xf1\xff\xff\xff\x00\x00`（小端 `0xfffffff1`），即使无 DWARF 符号也可直接定位以下关键函数的精确文件偏移与大小：
   - `google3/third_party/jetski/cli/backend/backend.(*ServerBackend).handleAuthResult.func1`
   - `google3/third_party/jetski/cli/backend/backend.IneligibilityFromResult`
   - `google3/third_party/jetski/cli/backend/backend.(*AuthStatus).EligibilityError`
   - `google3/third_party/jetski/language_server/auth_client/authclient.(*PersonalAuthValidator).Validate`
   - `google3/third_party/jetski/cli/store/store.newOrchestratorRole`
3. 核对目标函数内读取 `HasValidAuth`（`[reg+8]`）的寄存器编号、分支跳转极性（`je`/`jne` 或 `tbz`/`tbnz`）以及 Go `ABIInternal` 返回约定。
4. 构造严格签名：仅对跳转位移等可变字节使用通配符，提取固定偏移处的 `sig_anchor`，并在**全部 8 个官方构建包**中确认目标架构精确命中 `1` 次、异构架构命中 `0` 次。
5. 注册新 `Gate`，同步更新 `README.md`、`README_EN.md` 与本文件，使用 `AGY_TEST_CACHE` 跑通全套 `tests/` 与 `test-agy/` 测试。

## 5. 注意事项与常见陷阱

- **ELF 节与段偏移**：64 位 ELF 的 `e_phoff` 位于偏移 `0x20`；PIE 可执行段通过 `p_type == PT_LOAD` 且含 `PF_X` 定位；静态 `musl` 构建可能将只读数据合并进同一段。
- **`tbz` 与 `tbnz` 极性相反**：ARM64 中 `tbz` 在比特为 `0` 时跳转，`tbnz` 在比特为 `1` 时跳转，切勿仅凭泛化的 `ldrb; tbz; bl` 搜索替代符号表或错误字符串锚点（`Unable to verify account eligibility.`）。
- **Windows PE Authenticode 数字签名**：官方 Windows 版 `agy.exe` 带有 `Google LLC` Authenticode 签名（`IMAGE_DIRECTORY_ENTRY_SECURITY`），字节级修补会使签名失效；补丁器会自动检测并输出提示。
- **代码语言约定**：源码注释与测试代码统一使用英文，仓库技术文档使用简体中文（`README_EN.md` 提供英文对照），不再引入俄语内容。
