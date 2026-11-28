# 鸣潮 DX12 Mod 启动器 PRD

- 文档版本：v1.0
- 日期：2026-11-21
- 目标平台：Windows 10/11 x64
- 参考范围（仅此两项）：
  1. [SpectrumQT/XXMI-Launcher](https://github.com/SpectrumQT/XXMI-Launcher)（GPL-3.0）
  2. [GameBanana tools/24450 — WWMI-DX12](https://gamebanana.com/tools/24450)（源码：[lekarsenten/wwmi-dx12](https://github.com/lekarsenten/wwmi-dx12)，GPL-3.0）

---

## 0. 一句话定义

一个独立 Windows GUI 启动器：检测《鸣潮》游戏目录与 WWMI，检查 ReShade 6.8+，部署 WWMI-DX12 add-on 和必要 ini，然后用 `-dx12` 启动游戏；同时保留 XXMI 的 DX11 入口。

---

## 1. 背景与问题

### 1.1 参考项目

- **XXMI Launcher**：
  - 管理 WWMI 的安装、游戏路径、`d3dx.ini`。
  - WWMI 的 DX11 启动参数是 `-dx11`（`wwmi_package.py` 中 `d3d11_mode_cmd_args = "-dx11"`）。
  - 通过 `3dmloader.dll` 注入 `d3d11.dll`。
- **WWMI-DX12（GameBanana 24450）**：
  - 不是新的 `d3d11.dll` loader，而是 **ReShade 6.8.0+ add-on**。
  - 通过 `dxgi.dll` 进入 DX12 渲染链。
  - 复用现有 WWMI 目录与 `Mods`。
  - 官方启动脚本：`Wuthering Waves.exe -krqlv=<uhd|hd|sd> -dx12`。
  - 写 `Engine.ini` / `UserEngine.ini`，`Engine.ini` 启动时只读约 60 秒。
  - `wwmi_dx12.addon64` 放 `ReShade.ini` 的 `[ADDON] AddonPath`。

### 1.2 问题

XXMI 的 WWMI 只能在 DX11 下工作；DX12 不加载 `d3d11.dll`。要 DX12 + Mod，需要 WWMI-DX12 的 ReShade add-on 链路，但官方入口是 PowerShell 脚本，缺少 GUI、路径检测、下载校验、备份和错误码。

### 1.3 范围边界

本项目只实现“检测 + 部署 + 启动”的编排层，不重写 WWMI-DX12 / ReShade / 3DMigoto。

---

## 2. 目标 / 非目标

### 2.1 目标

| ID | 目标 | 验收 |
|---|---|---|
| G1 | 检测游戏根目录 | `Wuthering Waves.exe` + `Client` + `Engine` |
| G2 | 检测 WWMI | `d3dx.ini` + `Core\WWMI` + 版本 |
| G3 | 检测 ReShade | `dxgi.dll` 的 ProductName 含 ReShade，版本 ≥ 6.8.0 |
| G4 | 部署 WWMI-DX12 | add-on 在 Win64/AddonPath，`wwmi_dx12.ini` 写入 `wwmi_dir` |
| G5 | 写游戏配置 | `Engine.ini` 6 键；`UserEngine.ini` 1 键；只读 60 秒 |
| G6 | DX12 启动 | `Wuthering Waves.exe -krqlv=<tier> -dx12`，UAC 提升 |
| G7 | DX11 入口 | 打开 XXMI Launcher |
| G8 | 可回滚 | 写文件/部署前备份 |
| G9 | 可诊断 | 错误码 + 日志 |

### 2.2 非目标

- 不重写 ReShade / WWMI-DX12 / 3DMigoto。
- 不做 Mod 的创建、转换、市场、启停（由 XXMI/WWMI 等外部工具负责，不在本项目范围）。
- 不做游戏本体更新/修复。
- 不做反作弊对抗、进程隐藏、内存修改。
- 不做光追支持。
- 不做 Linux/Wine、Google Play Games 版本。
- 不做多账号、云同步、遥测。
- 不安装或管理任何额外的第三方 Mod 管理器；只使用用户已有的 XXMI/WWMI 与 ReShade。

### 2.3 成功指标

| 指标 | 目标 |
|---|---|
| 已装 ReShade + WWMI 的机器，二次启动点击次数 | ≤ 2 |
| 部署成功率（网络正常） | ≥ 95% |
| 启动失败可定位到具体环节 | 100% |
| 未备份就覆盖用户文件 | 0 |

---

## 3. 用户故事

| ID | 故事 | 验收 |
|---|---|---|
| US1 | 我已装 XXMI + WWMI + ReShade，打开启动器点一次启动，DX12 下 mod 正常 | `ready=true`；游戏内 ReShade Home → `wwmi-dx12` |
| US2 | 我没装 ReShade，启动器告诉我去哪装、装哪个版本 | E005；官方下载页；重新检测 |
| US3 | `dxgi.dll` 被别的代理占用，启动器不覆盖并明确提示 | E006 |
| US4 | add-on 没部署，点“部署/修复”后补齐 | `wwmi_dx12.addon64` + runtime |
| US5 | 我想回 DX11 对比，切模式打开 XXMI | DX11 入口 |
| US6 | 我改坏 ini/部署坏了，恢复备份 | 备份列表 + 恢复 |
| US7 | 我这边 GitHub 需要代理 | 自动/手动代理 |

---

## 4. 方案设计

### 4.1 架构

```text
┌──────────────────────────────────────────────────────────────┐
│                    WuWaDX12Launcher.exe                     │
│  CustomTkinter UI                                           │
│    ├─ 状态卡：游戏 / WWMI / ReShade / Add-on                 │
│    ├─ 模式：DX12 Mod / DX11 XXMI                             │
│    ├─ 画质：UHD / HD / SD                                    │
│    └─ 操作：启动 / 部署修复 / Mods / 本地 zip / 日志 / 备份   │
├──────────────────────────────────────────────────────────────┤
│  Core                                                       │
│    ├─ PathResolver   游戏根目录、Win64、WWMI、XXMI            │
│    ├─ Environment    WWMI 版本、ReShade 版本、add-on 状态      │
│    ├─ Deployer       下载/校验/解压/放 add-on/写 ini          │
│    ├─ IniManager     UTF-16/UTF-8、幂等 upsert               │
│    ├─ LaunchService  DX12 UAC 启动；DX11 打开 XXMI            │
│    └─ BackupService  时间戳备份、恢复、清理                   │
└──────────────────────────────────────────────────────────────┘
        │                                   │
        │ DX12                              │ DX11
        ▼                                   ▼
┌───────────────────────┐         ┌───────────────────────────┐
│ ReShade 6.8+ dxgi.dll │         │ XXMI Launcher             │
│  └─ wwmi_dx12.addon64 │         │  └─ 3dmloader + d3d11.dll │
│      └─ WWMI 目录/Mods│         │      └─ WWMI 目录/Mods    │
└───────────┬───────────┘         └─────────────┬─────────────┘
            │                                   │
            └──────────► Wuthering Waves.exe ◄──┘
                         -krqlv=<tier> -dx12 / -dx11
```

### 4.2 检测

- 游戏根目录来源：Kuro 注册表、`%APPDATA%\KRLauncher\kr_starter_game.json`、XXMI 配置、Steam/Epic 库、常见目录、手动。
- 校验：`Wuthering Waves.exe`、`Client`、`Engine`。
- WWMI：`d3dx.ini` + `Core\WWMI`；版本读 `Core\WWMI\WuWa-Model-Importer.ini`。
- ReShade：
  - `Win64\dxgi.dll` 存在；
  - `ProductName`/`FileDescription` 含 ReShade；
  - 版本 ≥ 6.8.0；
  - `ReShade.ini` 的 `[ADDON] AddonPath`。
- Add-on：
  - `wwmi_dx12.addon64` 在 AddonPath 或 Win64；
  - `wwmi_dx12\IbVbHash.cso`；
  - `wwmi_dx12\dxc\dxcompiler.dll`。
- 画质：`Client\Content\UHD|HD|SD`。

### 4.3 部署

1. 取 `https://api.github.com/repos/lekarsenten/wwmi-dx12/releases/latest`。
2. 选 zip 资产，读 `digest`（sha256）。
3. 下载到 `%APPDATA%\WuWaDX12Launcher\cache`。
4. 校验 SHA-256。
5. 安全解压：拒绝 `..`、绝对路径、符号链接；只接受 `wwmi_dx12.addon64`、`wwmi_dx12/**`、`wwmi_dx12.ini.seed`、`wwmi_dx12_README.md`、`licenses/**`。
6. 备份现有 add-on / runtime / ini。
7. 复制 add-on 到 Win64 与 AddonPath；复制 runtime；复制 seed/README/licenses。
8. `wwmi_dx12.ini`（UTF-16 LE）写 `wwmi_dir`，保留用户其他键。
9. `Engine.ini` 写 6 个 `[SystemSettings]` 键；`UserEngine.ini` 写 `[ConsoleVariables]` 1 个键。
10. `Engine.ini` 设只读。

### 4.4 启动

```text
GAME_ROOT\Wuthering Waves.exe
  -krqlv=<uhd|hd|sd>
  -dx12
cwd = GAME_ROOT
```

- 游戏 exe 的 PE manifest 是 `requestedExecutionLevel level="requireAdministrator"`。
- 使用 `ShellExecuteW(None, "runas", exe, params, cwd, SW_SHOWNORMAL)` 触发 UAC；`CreateProcess`/`Popen` 从非管理员进程会返回 WinError 740。
- UAC 取消：E023。
- 等待 `Client-Win64-Shipping.exe` 出现。
- 启动 60 秒后清除 `Engine.ini` 只读；启动器异常退出时兜底。

### 4.5 Add-on 加载判定

启动器读取 `Win64\ReShade.log` 最近一次运行：

- `Loading add-on from ...\wwmi_dx12.addon64` 且没有 `limited` → 已加载。
- `Skipped loading add-on ... limited add-on functionality` → ReShade 标准构建，add-on 被跳过；报 E015，提示换 Full Add-on Support。
- 日志早于当前 `dxgi.dll` → 视为未知，启动一次游戏后再判断。
- 日志缺失 → 未知，不阻塞首次启动。

游戏内确认：Home → `wwmi-dx12` → `Active mods > 0`。
`wwmi_dx12.ini` 设 `debug=1` 会写 `wwmi_dx12_addon.log`。

### 4.6 UI

```text
┌──────────────────────────────────────────────────────────────┐
│  鸣潮 DX12 Mod 启动器                         [设置] [—] [×] │
├──────────────────────────────────────────────────────────────┤
│  游戏      ✅ F:\Wuthering Waves\Wuthering Waves Game        │
│  WWMI      ✅ F:\XXMI\WWMI  (1.22)                           │
│  ReShade   ✅ 6.8.1 · dxgi.dll                               │
│  Add-on    ✅ wwmi_dx12.addon64                              │
├──────────────────────────────────────────────────────────────┤
│  模式      [ DX12 Mod ]  [ DX11 XXMI ]                       │
│  画质      [ UHD ]  [ HD ]  [ SD ]                           │
│        [ 启动游戏 ]             [ 部署 / 修复 ]               │
│        [ 打开 Mods ] [ 本地 zip ] [ 日志 ] [ 备份/恢复 ]      │
└──────────────────────────────────────────────────────────────┘
```

状态：就绪（绿）/ 可修复（黄）/ 阻塞（红）/ 运行中。

### 4.7 配置

`%APPDATA%\WuWaDX12Launcher\config.json`：

```json
{
  "schema_version": 1,
  "game_root": "F:\\Wuthering Waves\\Wuthering Waves Game",
  "wwmi_dir": "F:\\XXMI\\WWMI",
  "xxmi_exe": "F:\\XXMI\\Resources\\Bin\\XXMI Launcher.exe",
  "mode": "dx12",
  "resource_tier": "hd",
  "proxy": {"mode": "auto", "url": ""},
  "debug_log": false,
  "backup_keep": 10,
  "extra_args": "",
  "last_addon_version": "",
  "last_game_launch": ""
}
```

---

## 5. 数据与接口

### 5.1 文件写入

| 路径 | 操作 | 备份 |
|---|---|---|
| `<WIN64>\wwmi_dx12.addon64` | 部署 | 是 |
| `<WIN64>\wwmi_dx12\**` | 部署 | 是 |
| `<WIN64>\wwmi_dx12.ini` | 写 `wwmi_dir`（UTF-16） | 是 |
| `<WIN64>\dxgi.dll` | 只读校验；E006 时“处理冲突”备份后移走 | 是 |
| `<WIN64>\d3d12.dll` | E006 时“处理冲突”备份后移走 | 是 |
| `<WIN64>\ReShade.ini` | 只读解析 AddonPath | 否 |
| `<GAME_ROOT>\Client\Saved\Config\WindowsNoEditor\Engine.ini` | 6 键 + 只读 60 秒 | 是 |
| `<GAME_ROOT>\Client\Config\UserEngine.ini` | 1 键 | 是 |
| `%APPDATA%\WuWaDX12Launcher\**` | 配置/备份/缓存/日志 | 是 |

### 5.2 网络

| 用途 | 接口 |
|---|---|
| 最新版 | `GET https://api.github.com/repos/lekarsenten/wwmi-dx12/releases/latest` |
| 下载 | GitHub release asset |

代理顺序：手动 > `HTTPS_PROXY`/`HTTP_PROXY` > WinINET > 直连。

### 5.3 进程

| 模式 | 入口 | 参数 | 注入 |
|---|---|---|---|
| DX12 | `Wuthering Waves.exe`（runas） | `-krqlv=<tier> -dx12` | ReShade `dxgi.dll` |
| DX11 | XXMI Launcher | XXMI 管理 | `3dmloader` + `d3d11.dll` |

---

## 6. 错误码

| 码 | 触发 | 恢复 |
|---|---|---|
| E001 | 未检测到游戏 | 手动选择 |
| E002 | 游戏目录结构无效 | 重新选择 |
| E003 | 未检测到 WWMI | 用 XXMI 安装/指定 |
| E004 | WWMI 路径 ≥ 248 | 迁移 |
| E005 | 未检测到 ReShade | 安装 6.8+ Full Add-on |
| E006 | dxgi.dll 不是 ReShade | 备份并移走 dxgi.dll/d3d12.dll，再安装 ReShade |
| E007 | ReShade < 6.8 | 升级 |
| E008 | 缺 add-on | 部署 |
| E009 | 下载/SHA-256 失败 | 重试/本地 zip |
| E010 | 游戏运行中 | 关闭后重试 |
| E011 | 档位未安装 | 选择已安装档位 |
| E012 | 目录不可写 | 管理员运行 |
| E013 | Engine.ini 只读残留 | 一键清除 |
| E015 | add-on 运行时不完整 / ReShade 构建只提供 limited add-on | 重新部署 / 换 Full Add-on 构建 |
| E016 | zip 越界/异常 | 拒绝解压 |
| E017 | 网络/代理不可达 | 设代理/本地 zip |
| E018 | 磁盘空间不足 | 清理 |
| E019 | 找不到 XXMI | 指定路径 |
| E021 | 启动超时 | 查日志 |
| E022 | 配置损坏 | 重置 |
| E023 | UAC 取消/权限不足 | 重新启动并在 UAC 选“是” |

---

## 7. 验收标准

- [ ] **AC1** 检测游戏根目录并校验 `Wuthering Waves.exe`/`Client`/`Engine`。
- [ ] **AC2** 检测 WWMI 与版本。
- [ ] **AC3** 检测 ReShade ProductName 与版本；< 6.8 报 E007。
- [ ] **AC4** `dxgi.dll` 非 ReShade 报 E006，且不覆盖。
- [ ] **AC5** 从 GitHub release 下载并校验 SHA-256。
- [ ] **AC6** 安全解压白名单文件，拒绝 `..`/绝对路径/符号链接。
- [ ] **AC7** add-on 放 AddonPath；runtime 放 Win64。
- [ ] **AC8** `wwmi_dx12.ini` 写 `wwmi_dir`，UTF-16 LE，保留其他键。
- [ ] **AC9** `Engine.ini` 6 键、`UserEngine.ini` 1 键，幂等。
- [ ] **AC10** DX12 启动参数严格 `-krqlv=<tier> -dx12`；附加参数过滤同名项。
- [ ] **AC11** 启动通过 `ShellExecuteW` `runas`；UAC 取消报 E023。
- [ ] **AC12** `Engine.ini` 启动后 60 秒恢复可写。
- [ ] **AC13** 游戏运行中拒绝启动/部署（E010）。
- [ ] **AC14** 部署/写 ini 前有备份，可恢复。
- [ ] **AC15** DX11 入口打开 XXMI。
- [ ] **AC16** 代理支持自动读取系统代理或手动配置。
- [ ] **AC17** 游戏内 ReShade Home → `wwmi-dx12` 面板 `Active mods > 0`。

---

## 8. 测试计划

### 8.1 单元

| 模块 | 用例 |
|---|---|
| IniManager | UTF-16/UTF-8、section 追加、键替换、注释保留、大小写 |
| PathResolver | 根目录、Win64、档位、WWMI、ReShade AddonPath |
| Deployer | zip 白名单、zip 越界、Engine.ini 只读 |
| ArgBuilder | `-dx12` 强制、`-krqlv` 过滤、非法档位 |
| Backup | 文件/目录、cache 忽略、恢复、保留数量 |
| Launcher | ShellExecute runas 路径、进程等待 |

### 8.2 集成/E2E

1. 已装 ReShade + WWMI：`--check` ready=true；`--deploy`；`--launch`。
2. 缺 ReShade：E005；装 6.8+ 后重试。
3. `dxgi.dll` 被其他代理占用：E006，不覆盖。
4. 缺 add-on：E008；本地 zip 部署成功。
5. 游戏运行中：E010。
6. 断网：E017；本地 zip 可用。
7. 中文/空格路径。
8. UAC 取消：E023。

---

## 9. 分期

### P0

- GUI、检测、部署、DX12 UAC 启动、DX11 入口、备份、代理、CLI、测试。

### P1

- 诊断包导出。
- ReShade 版本更新提示。
- 启动后读取游戏/ReShade 日志尾部。

### P2

- 安装包/MSI、自动更新、多语言。

---

## 10. 风险与回滚

| 风险 | 缓解 |
|---|---|
| `dxgi.dll` 被其他代理占用 | E006；不覆盖；用户处理 |
| ReShade 版本过低 | E007；引导升级 |
| 游戏更新重写 Engine.ini | 下次启动重新 upsert |
| 游戏目录只读 | E012；管理员运行 |
| Engine.ini 只读残留 | 60 秒清理 + 退出兜底 + 手动清除 |
| 下载源不可达 | 代理 + 本地 zip |
| GPL 合规 | 项目 GPL-3.0；保留上游 LICENSE/NOTICE |

### 回滚

- 写文件前备份到 `%APPDATA%\WuWaDX12Launcher\backups\<timestamp>\`。
- 恢复前再备份当前状态。
- 卸载只删除启动器文件与缓存；不删除 `Mods`、`d3dx.ini`、`d3dx_user.ini`。

---

## 11. 附录：参考事实

### 11.1 XXMI

- `wwmi_package.py`：`d3d11_mode_cmd_args = "-dx11"`，`process_exe_names = ['Client-Win64-Shipping.exe']`。
- `dll_injector.py`：`3dmloader.dll` 的 `HookLibrary`/`WaitForInjection`。

### 11.2 WWMI-DX12

- `wwmi_dx12_launch.ps1`：`-krqlv=$tier -dx12`；写 `Engine.ini`/`UserEngine.ini`；`Engine.ini` 只读 60 秒。
- ReShade 6.8+ Full Add-on Support；`wwmi_dx12.addon64` 放 `ReShade.ini` 的 `AddonPath`。
- `wwmi_dx12\` 目录留在 `Win64`。
- `wwmi_dx12.ini` 的 `wwmi_dir` 指向 WWMI 目录。

### 11.3 游戏 exe

- `Wuthering Waves.exe` 与 `Client-Win64-Shipping.exe` 的 PE manifest 均含 `requestedExecutionLevel level="requireAdministrator"`。
- 因此启动使用 `ShellExecuteW` 的 `runas`。
