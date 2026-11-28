# 鸣潮 DX11 / DX12 双模式启动器 PRD

- 文档版本：v1.0
- 日期：2026-11-22
- 目标平台：Windows 10/11 x64
- 关系：本文档扩展并替代 `wuwa-dx12-launcher-prd.md` 中“只做 DX12”的范围；DX11 链路按用户当前配置保留。

## 0. 已确认的需求决策

| # | 决策 | 用户选择 |
|---|---|---|
| D1 | DX11 插帧来源 | **RenoDX DLSS addon** |
| D2 | DX11 启动链 | **复用 XXMI 自身注入链**：`XXMI Launcher.exe -x WWMI -n`（无窗口启动），不接管 3dmloader、不改 `extra_libraries`、不改 `d3dx.ini` |
| D3 | DX12 Mod 层 | **WWMI-DX12 + ReShade**，切换时替换 Win64 文件 |
| D4 | 自动测试边界 | **分层自动化**：单测/集成用模拟环境；真实游戏 E2E 以预提升权限运行，检查进程/模块/日志，不做视觉确认 |
| D5 | 切换时进程处理 | **自动结束游戏和 XXMI**，再换文件、启动 |
| D6 | DX11 插帧验收信号 | **ReShade.log 中 RenoDX DLSS add-on 注册成功 + `observed NVIDIA SR create`；`nvngx_dlssg.dll`/`sl.dlss_g.dll` 作为可选报告字段** |

---

## 1. 背景与问题

### 1.1 当前 DX11 配置

- 游戏：`F:\Wuthering Waves\Wuthering Waves Game`
- Win64：`Client\Binaries\Win64`
- XXMI：`F:\XXMI`
- WWMI：`F:\XXMI\WWMI`
- 主 WWMI DLL：`F:\XXMI\WWMI\d3d11.dll`
- 额外库 ReShade：`F:\XXMI\WWMI\reshade\d3d12.dll`（ReShade 6.8.0.3 UNOFFICIAL，支持完整 add-on）
- RenoDX DLSS addon：`F:\XXMI\WWMI\reshade\renodx-dlss-ShortFuse-261017汉化版.addon64`
- DLSS/Streamline 依赖：`nvngx_dlssg.dll`、`sl.dlss_g.dll` 等，位于 `F:\XXMI\WWMI\reshade`
- 3dmloader：`F:\XXMI\Resources\Packages\XXMI\3dmloader.dll`（备用 `F:\XXMI\3dmloader.dll`）
- `d3dx.ini`：`F:\XXMI\WWMI\d3dx.ini`，其中 `[Loader] loader = XXMI Launcher.exe`
- XXMI 配置：`F:\XXMI\XXMI Launcher Config.json`
  - `extra_libraries_enabled = True`
  - `extra_libraries = F:\XXMI\WWMI\reshade\d3d12.dll` + `F:\XXMI\WWMI\d3d11.dll`
  - `xxmi_dll_inject_mode = DIRECT`

### 1.2 已有证据

- `F:\XXMI\WWMI\reshade\ReShade.log` 最近运行出现过：
  - `[RenoDX DLSS] RenoDX DLSS observed NVIDIA SR create: handle=..., input=1708x1068, output=2560x1600`
  - 说明 RenoDX DLSS add-on 在 ReShade 注入后可工作。
- 同一日志也出现过：
  - `Failed to load add-on ... renodx-dlss... error code 1114`
  - 说明 RenoDX add-on 的加载依赖/顺序需要启动器做前置校验，不能假定总能成功。
- XXMI 的 `extra_libraries` 同时包含主 `d3d11.dll` 和 ReShade `d3d12.dll`：
  - `d3d11.dll` 是主 DLL，XXMI 在 `DIRECT` 下还会再注入一次；
  - 结果可能是“额外库 d3d11 注入失败”，或 `SKIP` 模式下的 `1114 DLL 初始化失败`。
- 当前 Win64 已恢复旧 DX12 代理：
  - `dxgi.dll` 36,439,040 字节
  - `d3d12.dll` 39,424 字节
  - `dxcompiler.dll` 28,079,968 字节
  - 旧代理配置 `overtone.settings.json` 11,794 字节
- DX12 模式如果直接复用这套旧代理，只能启动 DX12，但无法使用 WWMI-DX12/ReShade add-on；如果切到 WWMI-DX12/ReShade，则必须替换 `dxgi.dll`/`d3d12.dll`，否则旧代理与 ReShade 冲突。

### 1.3 问题定义

1. **DX11 当前配置需要点 XXMI UI**：当前可用的注入链已经在 XXMI 内，缺的是无窗口启动入口；XXMI 自带 `--nogui`（`-n`）与 `--xxmi WWMI`（`-x`）参数，可直接复用，避免重复注入导致 1114。
2. **DX12 与 DX11 的文件布局冲突**：DX11 旧代理 `dxgi.dll`/`d3d12.dll` 与 DX12 的 ReShade `dxgi.dll` 不能共存。
3. **切换需要人工换文件/开 XXMI**：不满足“无缝切换”。
4. **测试依赖人工点 UAC/XXMI/游戏**：不满足“全自动、无人工干预”。

---

## 2. 目标 / 非目标

### 2.1 目标

| ID | 目标 | 验收 |
|---|---|---|
| G1 | DX11 全自动启动，保留当前组件链 | 启动器执行 `XXMI Launcher.exe -x WWMI -n`；不打开 XXMI UI；`extra_libraries`/签名/`d3dx.ini` 原样 |
| G2 | DX11 插帧可用 | ReShade.log 中 RenoDX DLSS add-on 注册成功；进程加载 `nvngx_dlssg.dll`/`sl.dlss_g.dll` |
| G3 | DX12 全自动启动 | 切换为 WWMI-DX12/ReShade 文件布局，`-dx12` 启动；ReShade 加载 `wwmi_dx12.addon64` |
| G4 | 双模式无缝切换 | 一次点击完成“结束进程→备份→换文件→校验→启动”，无需手工复制/改名 |
| G5 | 失败可回滚 | 切换/注入失败自动恢复到切换前状态 |
| G6 | 全自动测试 | 单测/集成 + 真实游戏 E2E 全部脚本化；E2E 以预提升权限运行，无 UAC/UI 人工点击 |
| G7 | 可诊断 | 每个失败有错误码、模式状态、文件清单、日志路径 |

### 2.2 非目标

- 不修复 Mod 内容本身（例如莉莉婚纱多版本同时启用导致的部分闪烁属于 Mod 配置问题）。
- 不做反作弊对抗、进程隐藏、内存修改。
- 不验证“肉眼看到的插帧效果”；自动化只验证 add-on 注册与模块加载，视觉/帧时间验证不在本期。
- 不做两种模式同时运行。
- 不做游戏本体更新/修复。
- 不做 Linux/Wine、Google Play Games。
- 不在测试中自动登录游戏账号或进入战斗；E2E 只验证到进程/模块/日志层。

---

## 3. 用户故事

| ID | 故事 | 验收 |
|---|---|---|
| US1 | 我用 DX11 玩，点一次就启动，RenoDX DLSS 插帧正常 | XXMI `-n` 无窗口启动；ReShade.log RenoDX 注册；模块加载 |
| US2 | 我切到 DX12，启动器自动换文件并启动，不需要我改目录 | 文件布局切换；`-dx12`；add-on 加载 |
| US3 | 我再切回 DX11，文件恢复原样，Mod 和插帧还在 | 哈希恢复；RenoDX 仍注册 |
| US4 | 游戏/XXMI 还开着，我点切换，启动器自动结束它们 | 进程检测/结束；无文件占用 |
| US5 | 切换失败，启动器自动回滚，不会留下半套文件 | journal + 回滚；哈希校验 |
| US6 | CI/本机跑测试，不需要我点 UAC/XXMI/游戏 | elevated runner；脚本退出码 |

---

## 4. 方案设计

### 4.1 总体架构

```text
┌──────────────────────────────────────────────────────────────┐
│                    WuWaDualModeLauncher                     │
│  UI：DX11 / DX12 两个模式按钮 + 状态 + 日志 + 设置           │
├──────────────────────────────────────────────────────────────┤
│  ModeManager                                                 │
│    ├─ ModeManifest      当前模式、文件哈希、备份路径          │
│    ├─ ProcessGuard      检测/结束游戏、XXMI                   │
│    ├─ AssetStore        DX11/DX12 两套文件与 ini              │
│    ├─ Switcher          备份→替换→校验→回滚（事务）           │
│    ├─ Dx11Launcher      XXMI -x WWMI -n + 模块/RenoDX 断言    │
│    ├─ Dx12Launcher      ReShade 布局 + -dx12 启动             │
│    └─ Diagnostics       错误码、日志、模块/哈希快照           │
└──────────────────────────────────────────────────────────────┘
```

### 4.2 模式资产

#### DX11 模式（当前配置）

| 文件 | 来源/值 | 说明 |
|---|---|---|
| `Win64\dxgi.dll` | 旧代理 36,439,040 字节 | 当前 DX11/旧 DX12 代理；保留 |
| `Win64\d3d12.dll` | 旧 stub 39,424 字节 | 保留 |
| `Win64\dxcompiler.dll` | 28,079,968 字节 | 旧代理依赖；保留 |
| `Win64\overtone.settings.json` | 11,794 字节 | 旧代理配置；保留 |
| `WWMI\d3d11.dll` | 主 WWMI DLL | XXMI 按 `extra_libraries` 注入 |
| `WWMI\reshade\d3d12.dll` | ReShade 6.8.0.3 | XXMI 按 `extra_libraries` 注入 |
| `WWMI\reshade\*.addon64` | RenoDX DLSS / ShaderToggler | ReShade 从 DLL 目录加载 |
| `WWMI\d3dx.ini` | 原样保留 `[Loader] loader = XXMI Launcher.exe` | 启动器不再改写 |
| `Engine.ini`/`UserEngine.ini` | DX11 模式备份 | 切换时恢复 |

#### DX12 模式（WWMI-DX12 + ReShade）

| 文件 | 来源/值 | 说明 |
|---|---|---|
| `Win64\dxgi.dll` | ReShade Full Add-on 6.8.0+ | 由已知可用的 `F:\XXMI\WWMI\reshade\d3d12.dll` 复制为 `dxgi.dll`，或官方 Full Add-on |
| `Win64\d3d12.dll` | **移除/备份** | 旧 stub 与 ReShade dxgi 冲突 |
| `Win64\ReShade.ini` | DX12 模式专用 | `EffectSearchPaths` 指向模式 shader 包；AddonPath 默认 Win64 |
| `Win64\wwmi_dx12.addon64` | WWMI-DX12 release 2026.11.2 | 已验证可加载 |
| `Win64\wwmi_dx12\**` | runtime | `IbVbHash.cso`、`dxc`、`texture_matches` |
| `Win64\wwmi_dx12.ini` | UTF-16 LE | `wwmi_dir=F:\XXMI\WWMI` |
| `Engine.ini`/`UserEngine.ini` | DX12 模式备份 | 6 个流送键 + FOV 键 |
| `Win64\dxcompiler.dll` / 旧代理配置 | 保留或模式隔离 | 不与 ReShade 冲突即可 |

### 4.3 切换状态机

```text
IDLE
  └─ request_switch(target)
       ├─ 单实例检查
       ├─ ProcessGuard: 结束 Client-Win64-Shipping / Wuthering Waves / XXMI Launcher
       ├─ 读取当前 ModeManifest（文件哈希）
       ├─ 备份当前模式到 backups/<timestamp>-<from-mode>
       ├─ 校验 target 资产（存在 + SHA-256 + 版本）
       ├─ 写 switch-journal.json
       ├─ 替换文件（复制/删除/改名）
       ├─ 校验 target 文件哈希
       ├─ 写目标模式 ini / 恢复 Engine/UserEngine
       ├─ 启动目标模式
       └─ 成功：更新 ModeManifest；失败：按 journal 回滚并报错
```

要求：

- **幂等**：目标模式已就绪时只启动，不重复换文件。
- **原子性**：每个文件先写临时文件再 `os.replace`；失败回滚。
- **可回滚**：保留切换前完整 manifest 与备份。
- **可诊断**：journal 记录每一步、源/目标哈希、进程 PID、错误码。

### 4.4 DX11 无窗口启动（复用 XXMI 注入链）

XXMI Launcher 的 argparse 定义（`XXMI Launcher.exe` 内）：

```text
-x, --xxmi     Set active model importer (WWMI/ZZMI/SRMI/GIMI/HIMI/EFMI)
-n, --nogui    Start game with active model importer without showing launcher window
```

启动器执行：

```text
F:\XXMI\Resources\Bin\XXMI Launcher.exe -x WWMI -n
```

为什么不再自己注入：

- XXMI 已经处理 `3dmloader`、`extra_libraries`、签名和注入时机；主 `d3d11.dll` 与额外 `reshade\d3d12.dll` 都在 `extra_libraries` 中。
- 再调用一次 `3dmloader.Inject(pid, d3d11.dll)` 会与 XXMI 的注入重复，触发 `额外库 d3d11 注入失败` 或 `1114 DLL 初始化失败`；而且 `LoadLibraryW("d3d11.dll")` 在系统 `d3d11.dll` 已加载后会返回已有模块，注入时机不可靠。
- 复用 XXMI 的 `-n` 等于“用户当前配置 + 无 UI”，是唯一保证“像我现在这样”的路径。

#### 启动前

1. 读取 `F:\XXMI\XXMI Launcher Config.json`。
2. 只改非签名项：`Importers.WWMI.Importer.resource_tier = UHD|HD|SD`、`d3d11_mode_cmd_args = -dx11`、`game_launch = DIRECT`。
3. 保留 `extra_libraries`、`extra_libraries_signature`、`d3dx.ini`、`d3dx_user.ini` 原样。
4. 记录 `F:\XXMI\WWMI\reshade\ReShade.log` 当前大小作为读取起点。

#### 启动后断言

1. 等待 `Client-Win64-Shipping.exe`。
2. 进程模块中必须出现：
   - `F:\XXMI\WWMI\d3d11.dll`
   - `F:\XXMI\WWMI\reshade\d3d12.dll`
3. 读取 `ReShade.log` 新增内容，必须出现 RenoDX DLSS 注册/加载标记；出现 `Failed to load add-on ... renodx ... 1114` 则失败并回滚。
4. 可选记录 `nvngx_dlssg.dll` / `sl.dlss_g.dll` 模块，作为插帧链路报告字段。

#### 无 UI

- `-n` 不显示 XXMI 主窗口；启动器不点击任何控件。
- 测试运行器只需预提升权限，无 UAC/UI 人工步骤。

### 4.5 DX12 启动

1. 切换到 DX12 模式资产。
2. 校验 ReShade `dxgi.dll` 的 ProductName 含 ReShade、版本 ≥ 6.8.0。
3. 启动：

```text
GAME_ROOT\Wuthering Waves.exe -krqlv=<uhd|hd|sd> -dx12
```

4. 等待 `Client-Win64-Shipping.exe`。
5. 校验 Win64 `ReShade.log` 最新运行：
   - `Loading add-on from ...wwmi_dx12.addon64`
   - `Registered add-on "wwmi-dx12"`
   - 无 `limited add-on functionality`
6. 不要求 DX12 插帧；DX12 使用游戏自身图形设置。

### 4.6 无缝切换

- UI 只有两个模式按钮；点击目标模式：
  - 已在目标模式 → 直接启动；
  - 不在 → 自动结束进程、切换、启动。
- 切换期间显示步骤和进度；禁止同时点击。
- 切换完成后主界面显示当前模式、文件哈希状态、上次启动结果。
- “无缝”定义为：用户只点一次；不需要手工复制、改名、开 XXMI、处理 UAC（启动器已提升）。

### 4.7 权限

- 启动器以 **管理员权限** 运行（manifest `requireAdministrator` 或 `start.bat` 用 `Start-Process -Verb RunAs`）。
- 理由：
  - 游戏 exe 要求管理员；
  - 3dmloader 注入需要打开游戏进程；
  - 结束 XXMI/游戏、替换 Win64 文件需要权限。
- 测试 runner 同样以预提升权限运行（计划任务/CI agent），测试过程中无 UAC 弹窗。

---

## 5. 数据与接口

### 5.1 模式 Manifest

`%APPDATA%\WuWaDualModeLauncher\modes\<mode>\manifest.json`：

```json
{
  "mode": "dx11",
  "schema_version": 1,
  "created": "2026-11-22T10:00:00",
  "files": {
    "Win64/dxgi.dll": {"sha256": "...", "size": 36439040, "action": "keep"},
    "Win64/d3d12.dll": {"sha256": "...", "size": 39424, "action": "keep"},
    "Win64/wwmi_dx12.addon64": {"sha256": "...", "size": 4332544, "action": "remove"},
    "Win64/ReShade.ini": {"sha256": "...", "action": "remove"}
  },
  "inis": {
    "Engine.ini": "backups/.../Engine.ini",
    "UserEngine.ini": "backups/.../UserEngine.ini"
  }
}
```

### 5.2 切换 Journal

`%APPDATA%\WuWaDualModeLauncher\switch-journal.json`：

```json
{
  "from": "dx11",
  "to": "dx12",
  "started": "...",
  "steps": [
    {"step": "stop_processes", "status": "ok", "pids": [1234]},
    {"step": "backup", "status": "ok", "dir": "..."},
    {"step": "install", "status": "ok"},
    {"step": "verify", "status": "ok"},
    {"step": "launch", "status": "ok"}
  ],
  "rollback": {"needed": false}
}
```

### 5.3 XXMI 配置只改非签名项

DX11 完全复用 XXMI 注入链，因此**不修改** `extra_libraries`、`extra_libraries_signature`、`d3dx.ini`、`d3dx_user.ini`。启动器只同步非签名项：

- `Importers.WWMI.Importer.resource_tier = UHD|HD|SD`
- `Importers.WWMI.Importer.d3d11_mode_cmd_args = -dx11`
- `Importers.WWMI.Importer.game_launch = DIRECT`

`resource_tier`、`d3d11_mode_cmd_args`、`game_launch` 不在 XXMI 的 `protected_settings` 中，不需要重新签名。这样用户手动打开 XXMI 时看到的额外库、签名和 Mod 配置与之前完全一致。

### 5.4 文件写入

| 路径 | 操作 | 备份 |
|---|---|---|
| `Win64\dxgi.dll` | DX11 旧代理 / DX12 ReShade 互斥替换 | 是 |
| `Win64\d3d12.dll` | DX11 保留 / DX12 移除 | 是 |
| `Win64\ReShade.ini` | DX12 写入，DX11 移除 | 是 |
| `Win64\wwmi_dx12.*` | DX12 部署，DX11 移除 | 是 |
| `Win64\wwmi_dx12\**` | DX12 部署，DX11 移除 | 是 |
| `WWMI\d3dx.ini` / `d3dx_user.ini` | 不改写；切换时按基线恢复 | 是 |
| `Engine.ini`/`UserEngine.ini` | 按模式恢复 | 是 |
| `%APPDATA%\WuWaDualModeLauncher\**` | 配置/备份/journal/日志 | 是 |

---

## 6. 边界与异常

| 场景 | 处理 |
|---|---|
| 游戏/XXMI 正在运行 | 自动结束；失败则 E010，提示管理员/进程占用 |
| 文件被占用 | 重试 3 次；失败回滚并报 E012 |
| XXMI Launcher.exe 缺失 | E019/E003，提示设置 XXMI 路径 |
| XXMI `-n` 启动失败 | E023，回滚；检查配置与 UAC |
| 模块未加载 | E032，回滚；报告缺失模块与 XXMI 额外库设置 |
| RenoDX add-on 1114/未注册 | E015，阻止 DX11 启动并保留日志 |
| 旧代理与 ReShade 同时存在 | 切换前强制互斥；E006 |
| DX12 ReShade 版本过低/非 Full | E007/E015 |
| UAC 取消 | E023；测试环境要求预提升 |
| 磁盘空间不足 | E018 |
| 路径过长/中文/空格 | 使用 `pathlib`；WWMI < 248；不拼命令行 |
| 切换中断/崩溃 | 下次启动读 journal，自动回滚或完成 |
| 游戏更新 | 模式资产版本校验；提示重新部署 |
| 防作弊/登录限制 | E2E 只验证进程/模块/日志，不要求进入游戏 |

---

## 7. 验收标准

### DX11

- [ ] **AC1** 点击 DX11 后不打开 XXMI UI，启动器直接启动游戏。
- [ ] **AC2** 启动器执行 `XXMI Launcher.exe -x WWMI -n`，不自行调用 `3dmloader.Inject`；`extra_libraries` 原样。
- [ ] **AC3** 游戏进程模块中存在 `F:\XXMI\WWMI\d3d11.dll` 与 `F:\XXMI\WWMI\reshade\d3d12.dll`。
- [ ] **AC4** `F:\XXMI\WWMI\reshade\ReShade.log` 最新运行中 RenoDX DLSS add-on 注册成功，无 `error code 1114`。
- [ ] **AC5** 游戏进程加载 `nvngx_dlssg.dll` 与 `sl.dlss_g.dll`（来自 `F:\XXMI\WWMI\reshade`），作为报告字段输出。
- [ ] **AC6** `d3dx.ini` 与 `d3dx_user.ini` 未被改写；切换/回滚后哈希与基线一致。

### DX12

- [ ] **AC7** 点击 DX12 后自动结束游戏/XXMI，替换 Win64 文件，启动 `-dx12`。
- [ ] **AC8** Win64 `dxgi.dll` 为 ReShade Full Add-on；旧 `d3d12.dll` 不在 Win64。
- [ ] **AC9** Win64 `ReShade.log` 显示 `Loading add-on ... wwmi_dx12.addon64` 与 `Registered add-on "wwmi-dx12"`，无 `limited add-on`。
- [ ] **AC10** `wwmi_dx12.ini` 的 `wwmi_dir` 指向 `F:\XXMI\WWMI`。

### 切换与回滚

- [ ] **AC11** DX11→DX12→DX11：每个文件的 SHA-256 回到切换前值。
- [ ] **AC12** 切换失败时自动回滚，游戏目录无半套文件。
- [ ] **AC13** 切换过程中无需手工复制/改名/开 XXMI/点 UAC（启动器已提升）。
- [ ] **AC14** 切换 journal 可读，记录每一步结果。

### 测试

- [ ] **AC15** `python run_tests.py` 全绿。
- [ ] **AC16** 真实游戏 E2E 脚本在预提升权限下运行，DX11/DX12/切回三段全部通过，无需人工。
- [ ] **AC17** E2E 失败时输出模式、进程、模块、日志、哈希与错误码。

---

## 8. 测试计划

### 8.1 单元测试

| 模块 | 用例 |
|---|---|
| ModeManifest | 生成/读取/哈希校验/缺文件/多文件 |
| Switcher | 备份→替换→校验；失败回滚；幂等 |
| ProcessGuard | 假进程名匹配；结束失败；重试 |
| Dx11Launcher | `-x WWMI -n` 参数；XXMI 配置只改非签名项；模块与 RenoDX 断言 |
| Dx12Launcher | 文件布局；`-dx12` 参数；add-on 校验 |
| IniManager | UTF-16 `wwmi_dx12.ini`、Engine/UserEngine 恢复 |
| ModeAssetStore | 基线冻结、DX12 资产、计划安装/校验、哈希检测 |
| Diagnostics | 错误码、journal、日志路径 |

### 8.2 集成测试（模拟环境）

- 临时游戏树 + 假 `Wuthering Waves.exe`/`Client-Win64-Shipping.exe`。
- 假 `XXMI Launcher.exe`（记录 `-x WWMI -n` 参数，不真正启动）。
- 假 ReShade/wwmi_dx12 文件 + 日志。
- 跑 DX11→DX12→DX11，校验文件哈希、备份、journal、回滚。
- 启动失败/文件占用/磁盘错误注入，校验回滚到切换前模式。

### 8.3 真实游戏 E2E（全自动）

**运行方式**：Windows 计划任务或 CI agent，`Run with highest privileges`；启动器/测试进程已是管理员，测试过程中不出现 UAC。测试脚本只使用命令行与文件/进程/日志断言，不点击 UI。

**前置条件**（环境准备，不在每次测试中人工执行）：

- 游戏已安装，WWMI/ReShade/RenoDX 资产存在。
- 测试账号/游戏状态允许启动到进程层；不要求进入战斗。
- 游戏/XXMI 未运行。

**DX11 E2E**：

1. `switch_mode("dx11")`。
2. 启动器执行 `XXMI Launcher.exe -x WWMI -n`；等待 `Client-Win64-Shipping.exe`。
3. 校验模块：
   - `d3d11.dll` 路径 = `F:\XXMI\WWMI\d3d11.dll`
   - `d3d12.dll` 路径 = `F:\XXMI\WWMI\reshade\d3d12.dll`
   - 记录 `nvngx_dlssg.dll`、`sl.dlss_g.dll`（来自 `F:\XXMI\WWMI\reshade`）
4. 校验 `F:\XXMI\WWMI\reshade\ReShade.log` 最新运行：
   - `RenoDX DLSS` add-on 注册/加载
   - 无 `error code 1114`
5. 结束游戏。

**DX12 E2E**：

1. `switch_mode("dx12")`。
2. `-dx12` 启动；等待 `Client-Win64-Shipping.exe`。
3. 校验 Win64 `ReShade.log`：
   - `Loading add-on ... wwmi_dx12.addon64`
   - `Registered add-on "wwmi-dx12"`
   - 无 `limited add-on functionality`
4. 结束游戏。

**切回 DX11 E2E**：

1. `switch_mode("dx11")`。
2. 校验 `dxgi.dll`/`d3d12.dll` 哈希回到 DX11 manifest。
3. 再启动一次，重复 DX11 模块/日志断言。

**失败判定**：任一断言失败，脚本退出码非 0，并输出 journal、进程、模块、日志尾部、文件哈希。

### 8.4 测试环境限制

- 真实游戏 E2E 依赖防作弊/登录/网络；如果游戏在进程启动后要求登录，测试只验证到进程/模块/日志层，不进入游戏。
- DX11 走 XXMI 自身注入链，风险与用户手动点 XXMI Launch 相同；启动器不额外注入。
- 插帧的“视觉/帧时间”验证不在自动化范围；自动化以 RenoDX 注册与模块加载为准。

---

## 9. 分期

### P0（本期）

- 模式资产/Manifest/备份/回滚。
- DX11 `XXMI Launcher.exe -x WWMI -n` 无窗口启动 + RenoDX 校验。
- DX12 文件切换 + ReShade/wwmi_dx12 启动。
- UI 双模式按钮 + 自动结束进程 + 状态/日志 + 恢复 DX11 基线。
- 单元/集成测试 + 真实游戏 E2E 脚本（预提升）。
- 冻结 DX11 基线（含 XXMI 配置、`d3dx.ini`、`d3dx_user.ini`）用于回滚。

### P1

- 切换失败自动修复/重试。
- 游戏更新后的资产版本检查。
- 诊断包导出。
- 更细的 RenoDX 版本/依赖检查。

### P2

- 安装包/自动更新/多语言。
- 可选视觉/帧时间验证。

---

## 10. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| XXMI `-n` 行为变化 | DX11 无法无窗口启动 | 固定 XXMI 版本；E2E 先验证；失败时提示可从 XXMI UI 启动 |
| 启动器与 XXMI 同时运行 | 配置/进程冲突 | 切换前结束 XXMI；`-n` 启动后不再打开 UI |
| RenoDX add-on 1114 | DX11 无插帧 | 预检 ReShade.log；失败阻止启动并提示更新 add-on |
| ReShade d3d12 与旧代理冲突 | DX12 启动失败 | 切换时互斥，备份/替换/校验 |
| 文件占用 | 切换失败 | 自动结束游戏/XXMI；重试；回滚 |
| UAC/权限 | 注入/替换失败 | 启动器/测试预提升 |
| 游戏更新 | 资产哈希变化 | Manifest 校验；提示重新部署 |
| 切换中断 | 半套文件 | journal + 自动回滚 |
| 测试依赖游戏登录 | E2E 不稳定 | 只验证进程/模块/日志；不要求进入游戏 |

### 回滚

- 每次切换前备份当前模式完整文件与 ini。
- `switch-journal.json` 记录源/目标哈希；失败自动回滚。
- 提供“恢复 DX11 基线”按钮与 `--restore-baseline` CLI；基线包含旧 `dxgi.dll`/`d3d12.dll`、`Engine.ini`/`UserEngine.ini`、`XXMI Launcher Config.json`（含额外库与签名）、`d3dx.ini`、`d3dx_user.ini`，恢复后可直接用 XXMI 正常启动。
- 所有写入使用临时文件 + `os.replace`，避免半写。

---

## 11. 待确认/实现前验证

| # | 问题 | 默认方案 |
|---|---|---|
| Q1 | XXMI `-n` 是否在所有版本都支持 | 当前 XXMI Launcher 的 argparse 已确认 `-n/--nogui` 与 `-x/--xxmi`；不支持时提示升级 XXMI |
| Q2 | `-n` 启动时 XXMI 是否仍会写配置 | 启动后不恢复配置；只改非签名项，多次启动幂等 |
| Q3 | RenoDX add-on 1114 的触发条件 | 预检 ReShade.log；失败阻止 DX11 启动 |
| Q4 | DX12 ReShade Full Add-on 来源 | 优先 `F:\XXMI\WWMI\reshade\d3d12.dll` 复制为 `dxgi.dll`；备选官方 Full Add-on |
| Q5 | E2E 预提升方式 | Windows 计划任务 highest privileges / CI agent |
| Q6 | 游戏登录/防作弊对 E2E 的影响 | 只验证进程/模块/日志层 |

---

## 12. 附录：当前证据

- `F:\XXMI\WWMI\d3dx.ini`：`[Loader] loader = XXMI Launcher.exe`
- `F:\XXMI\Resources\Packages\XXMI\3dmloader.dll` 存在（20,480 字节）
- `F:\XXMI\WWMI\reshade\ReShade.log`：
  - `[RenoDX DLSS] RenoDX DLSS observed NVIDIA SR create: ...`
  - 曾出现 `Failed to load add-on ... renodx-dlss... error code 1114`
- `F:\XXMI\XXMI Launcher Config.json`：
  - `extra_libraries = d3d12.dll + d3d11.dll`
  - `xxmi_dll_inject_mode = DIRECT`
- 当前 Win64：
  - `dxgi.dll` 36,439,040
  - `d3d12.dll` 39,424
  - `dxcompiler.dll` 28,079,968
  - `overtone.settings.json` 11,794
- 现有 DX12 备份：
  - `%APPDATA%\WuWaDX12Launcher\backups\pre-restore-20261121-164926`（ReShade/wwmi_dx12 文件）
  - `%APPDATA%\WuWaDX12Launcher\backups\20261121-152013-dxgi-conflict`（旧代理 dxgi/d3d12）
