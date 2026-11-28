# 鸣潮 Mod 一键便携版 PRD

- 文档版本：v1.0
- 日期：2026-11-22
- 目标平台：Windows 10 1903+ / Windows 11 x64
- 交付形态：**文件夹便携版**（`WuWaLauncher.exe` + `payload/` + `data/`）
- 关系：在 `wuwa-dual-mode-launcher-prd.md` 的双模式能力上，增加“首次运行自动准备环境 + 一键启动”的产品层。

## 0. 已确认决策

| # | 决策 | 用户选择 |
|---|---|---|
| D1 | 交付形态 | 先只出**文件夹便携版**；不做安装包、不做单文件 exe |
| D2 | 第三方组件 | **混合**：内置 XXMI / WWMI / ReShade / RenoDX 核心；大资源按需下载 |
| D3 | 用户起点 | 只负责 **Mod 层**；游戏需用户已安装；缺游戏只给下载入口和引导 |
| D4 | 默认模式 | **DX11 优先**；主按钮一键启动 DX11；“尝试 DX12”作为次级入口 |
| D5 | 验收标准 | **双击 → 一次点击 → 游戏启动且 Mod 生效**；不打开 XXMI、不手工复制文件 |
| D6 | Mod 来源 | 由外部 Mod 管理器提供；启动器只准备/检测 `WWMI\Mods`，不做管理器集成 |
| D7 | 没有 Mod 管理器 | **允许启动**，但主界面明确提示“未检测到 Mod” |
| D8 | 下载源 | 自有对象存储/CDN；P0 用 `https://CDN_BASE_URL/wuwa/` 占位，配置可改 |

## 1. 背景与问题

当前启动器已经能完成 DX11/DX12 双模式切换、RenoDX 校验、失败回滚，但它仍是一个“开发者的工具”：

1. 需要用户自己装 Python、装依赖、双击 `run.bat`。
2. 需要用户自己准备 XXMI / WWMI / ReShade / RenoDX。
3. 首次运行要理解 `--prepare`、模式、档位、基线、回滚等概念。
4. 用户环境差异大：有的只有 DX11，有的 DX11 能插帧，有的想试 DX12；当前界面把选择压力交给用户。
5. 出错时给的是错误码和文件路径，小白无法处理。

目标是把这些全部收进便携包和一个按钮里。

## 2. 目标 / 非目标

### 2.1 目标

| ID | 目标 | 可验收结果 |
|---|---|---|
| G1 | 零 Python 环境 | 用户机器不需要安装 Python、pip、XXMI |
| G2 | 首次运行自动准备 | 双击 exe 后自动检测游戏、释放核心、生成配置、签名，不需要用户选目录（能自动找到时） |
| G3 | 一次点击启动 | 主界面一个大按钮“开始游戏”，默认 DX11，自动结束旧进程并启动 |
| G4 | Mod 状态可见 | 显示 `WWMI\Mods` 中检测到的 Mod 数量；为空时给明确提示但不阻止启动 |
| G5 | DX12 可选 | 次级按钮“尝试 DX12”；失败自动回滚 DX11 并用白话说明 |
| G6 | 可恢复 | 任意失败都能一键恢复到可用 DX11 基线 |
| G7 | 可更新 | 启动时后台检查 CDN 清单；有更新一键下载、校验、替换 payload |
| G8 | 可诊断 | 一键导出诊断包；日志对用户只展示“发生了什么 + 点哪里” |

### 2.2 非目标

- 不安装/更新鸣潮游戏本体，不处理官方启动器登录、选区、公告。
- 不内置 Mod 内容，不替代外部 Mod 管理器，不做 Mod 市场。
- 不自动登录游戏账号，不自动进入战斗。
- 不做 Linux/Wine、移动端、云游戏。
- 不做代码签名证书采购（P2 再考虑）。
- P0 不做安装包/卸载器/开机自启。

## 3. 用户画像与故事

### 3.1 画像

| 画像 | 现状 | 期望 |
|---|---|---|
| A 纯小白 | 只装了鸣潮，没装过 XXMI/Mod | 双击、点一下，进游戏能看到 Mod |
| B DX11 用户 | 当前 XXMI 能启动，但不稳定/不会配 | 不破坏现有配置，一键启动 |
| C DX11 + 插帧用户 | RenoDX 可用，偶尔 1114 | 自动重试，失败能回到可用状态 |
| D 想体验 DX12 | 不知道 DX12 需要换文件 | 点“尝试 DX12”，失败自动回 DX11 |

### 3.2 用户故事

| ID | 故事 | 验收 |
|---|---|---|
| US1 | 我什么都没装，只想玩 Mod | 双击 exe → UAC 一次 → 点“开始游戏” → 游戏启动，Mod 生效 |
| US2 | 我只有 DX11 能用 | 默认就是 DX11，不因为我点错进 DX12 而卡住 |
| US3 | 我想试 DX12 | 点“尝试 DX12”；失败自动回 DX11，并告诉我原因 |
| US4 | 我的 Mod 由另一个管理器管 | 启动器只读 `WWMI\Mods` 数量，不碰管理器 |
| US5 | 我忘了装 Mod | 主界面黄色提示“未检测到 Mod”，给“打开 Mods 文件夹”，仍可启动 |
| US6 | 启动失败 | 一个“一键修复”按钮，不需要看错误码 |

## 4. 产品形态与目录

### 4.1 便携目录

```text
WuWaLauncher/
  WuWaLauncher.exe          # Nuitka standalone，manifest requireAdministrator
  payload/
    manifest.json           # 核心版本、文件哈希、构建时间
    XXMI/
      Resources/            # XXMI Launcher.exe + Python 运行时 + Packages
      WWMI/                 # d3d11.dll、d3dx.ini、Core、空 Mods、reshade/
      d3d11.dll
      d3dcompiler_47.dll
      Manifest.json
    README.txt
  data/                     # 首次运行生成，可备份/删除后重建
    config.json
    XXMI/                   # 内置 XXMI 的工作副本（payload 只读）
    backups/
    modes/
    logs/
    updates/
  ！使用说明.txt
```

- `payload/` 只读、可被整包替换；`data/` 保存用户状态。
- 不依赖 `%APPDATA%` 作为主目录；`data/` 跟随便携包。若 exe 所在目录不可写，回退到 `%LOCALAPPDATA%\WuWaLauncher\data` 并在界面提示。
- 不把 `Security/private_key.der` 打进 payload；首次运行在 `data/XXMI/Resources/Security` 生成。

### 4.2 payload 裁剪规则

内置核心只保留运行必需：

- 保留：`XXMI Launcher.exe`、`Resources/Bin`、`Resources/Packages`、`WWMI/Core`、`WWMI/d3dx.ini`、`WWMI/d3dx_user.ini`、`WWMI/d3d11.dll`、`WWMI/d3dcompiler_47.dll`、`WWMI/reshade` 中 ReShade/RenoDX/DLSS 运行文件。
- 排除：`WWMI/Mods`、`WWMI/ShaderCache`、`Backups`、`*.log`、`.jasm-backup*`、`Resources/Packages/Launcher/TMP`、`Resources/Security`、任何私人配置/密钥。
- 预计体积：约 600–900 MB；首次释放约 10–30 秒（SSD）。

## 5. 首次运行流程

```text
双击 WuWaLauncher.exe
  └─ UAC（manifest 一次）
      ├─ 解包/校验 payload（首次或版本变化）
      ├─ 检测鸣潮
      │    ├─ 找到：继续
      │    └─ 没找到：单屏“选择游戏目录 / 打开官网下载”，不继续
      ├─ 选择 XXMI
      │    ├─ 检测到用户已有 XXMI（常见路径/配置）：校验后使用，冻结基线
      │    └─ 没有：复制 payload/XXMI → data/XXMI，生成配置
      ├─ 生成/校验 XXMI 配置
      │    ├─ active_importer=WWMI
      │    ├─ game_folder=实际游戏目录
      │    ├─ extra_libraries=内置 WWMI/reshade/d3d12.dll + WWMI/d3d11.dll
      │    ├─ 生成 ECDSA P-384 密钥对（data/XXMI/Resources/Security）
      │    ├─ 签名 user_signature 与 extra_libraries_signature
      │    └─ 清空 machine-specific deployed_migoto_signatures
      ├─ 准备 DX12 资产（ReShade dxgi + wwmi_dx12）
      ├─ 冻结 DX11 基线
      ├─ 统计 WWMI/Mods
      └─ 主界面
```

### 5.1 游戏检测

按优先级：

1. 上次成功路径（`data/config.json`）。
2. 注册表 / Kuro 官方启动器配置。
3. 常见目录与所有固定盘符的 `Wuthering Waves Game`。
4. 用户手动选择。

自动检测唯一命中时**不弹选择框**；多命中时只显示一个“选择游戏”列表；完全没找到时显示下载入口，不进入主界面。

### 5.2 XXMI 选择

- 已有 XXMI：`<盘>:\XXMI\WWMI\d3dx.ini` 存在且 `XXMI Launcher.exe` 可定位 → 直接使用，保留用户 Mod 与配置。
- 没有：使用内置副本。
- 已有但损坏：自动回退内置副本，并把原目录备份/提示，不阻塞启动。

### 5.3 配置与签名

使用 `cryptography` 在首次运行生成 `ec.SECP384R1()` 密钥对，按 XXMI 的格式写 base64 DER：

- `private_key.der` / `public_key.der` 写到 `data/XXMI/Resources/Security/`。
- `Security.user_signature = sign(os.getlogin())`。
- `Importer.extra_libraries_signature = sign(extra_libraries.encode())`。
- 不把私钥打进 payload；不上传私钥；诊断包排除 `Security/`。

### 5.4 Mod 检测

- 统计 `XXMI\WWMI\Mods` 下含 `mod.ini`/`*.ini` 的 Mod 目录数量。
- 数量 > 0：显示“Mod：已检测到 N 个”。
- 数量 = 0：黄色卡片“未检测到 Mod”，按钮“打开 Mods 文件夹”；**主启动按钮仍可用**。
- 不做 Mod 管理器进程检测/命令行调用；外部管理器只需把 Mod 放进该目录。

## 6. 主界面

### 6.1 首次进入后的默认界面

```text
┌──────────────────────────────────────────────┐
│  鸣潮 Mod 一键启动                           │
│                                              │
│  游戏：F:\...\Wuthering Waves Game   ✓       │
│  Mod：已检测到 12 个                  ✓       │
│  插帧：RenoDX DLSS 已就绪            ✓       │
│                                              │
│        ┌──────────────────────────┐          │
│        │      开始游戏（推荐）     │          │
│        └──────────────────────────┘          │
│                                              │
│        尝试 DX12（实验，失败自动回 DX11）     │
│                                              │
│  高级设置 ▸     一键修复     导出诊断         │
└──────────────────────────────────────────────┘
```

- 主按钮默认 DX11。
- “尝试 DX12”是文字按钮/次级按钮，点击后执行 DX12 切换；失败自动回滚 DX11，并用一句白话说明。
- 不把“模式/档位/基线/journal”等词暴露在默认界面。
- 高级设置才显示：游戏路径、XXMI 路径、画质档位、DX11/DX12 手动切换、恢复基线、日志目录。

### 6.2 启动反馈

点击后按钮变为进度态，文案按阶段变化：

```text
正在关闭旧游戏 ...
正在准备 DX11 ...
正在启动游戏 ...
正在确认 Mod/插帧 ...
```

成功后窗口可最小化，保留托盘/任务栏；失败时回到窗口，显示：

```text
这次没启动成功：<一句原因>
[一键修复]  [查看详情]
```

### 6.3 一键修复

按顺序尝试，全部自动：

1. 结束游戏/XXMI 残留进程。
2. 校验 payload 核心文件，缺/坏则从本地 `payload` 重新释放。
3. 重建 XXMI 配置与签名。
4. 恢复 DX11 基线。
5. 再启动一次 DX11。

失败才展示“导出诊断包”。

## 7. 模式策略

### 7.1 默认 DX11

- 主按钮始终走 `DualModeService.switch("dx11", launch=True)`。
- 这满足“只能 DX11”“DX11 + 插帧”“已有 Mod 稳定”的用户。
- RenoDX 1114：启动器自动重试一次；仍失败则启动降级为“无插帧 DX11”，并在状态栏标黄，不阻止进游戏。

### 7.2 尝试 DX12

- 点击后执行 `switch("dx12", launch=True)`。
- 成功：状态显示“DX12 已启动”，下次主按钮仍默认 DX11（不偷偷改默认）。
- 失败：自动执行 `restore_baseline()`，然后提示“DX12 没起来，已回到 DX11；可继续用 DX11 玩”。
- DX12 入口不隐藏，但标注“实验”；不要求用户理解文件替换。

### 7.3 画质档位

- 默认自动选择已安装的最高档（UHD > HD > SD），顺序与官方资源一致。
- 高级设置可改；主界面不展示，除非检测到多档位且用户展开高级。

## 8. 更新与 CDN

### 8.1 清单

`https://CDN_BASE_URL/wuwa/update.json`：

```json
{
  "schema": 1,
  "launcher_version": "0.3.0",
  "payload": {
    "version": "2026.11.22",
    "url": "https://CDN_BASE_URL/wuwa/payload-2026.11.22.zip",
    "sha256": "...",
    "size": 734003200
  },
  "notes": "更新 RenoDX/ReShade 核心"
}
```

- 启动后后台 GET，超时 5 秒，失败静默。
- 有更新：主界面顶部一条“发现新版本”，点击下载到 `data/updates/`，校验 SHA-256，解压到临时目录，原子替换 `payload/`；`data/` 不动。
- 下载中断可续传或重下；失败保留旧 payload。
- 离线：只使用本地 payload，不阻塞启动。

### 8.2 占位配置

`data/config.json` 增加：

```json
{
  "update_base_url": "https://CDN_BASE_URL/wuwa/",
  "update_channel": "stable",
  "auto_check_update": true
}
```

P0 允许地址为空/占位；为空时跳过在线检查。

## 9. 架构与复用

```text
WuWaLauncher.exe
  ├─ gui/simple_window.py        新增：小白主界面
  ├─ core/portable_paths.py      新增：exe/payload/data 路径
  ├─ core/bootstrap.py           新增：检测/释放/配置/签名/冻结基线
  ├─ core/payload.py             新增：payload manifest/校验/解压
  ├─ core/update_service.py      新增：CDN 清单/下载/替换
  ├─ core/mods.py                新增：WWMI\Mods 统计
  ├─ core/mode_service.py        复用：DX11/DX12 切换
  ├─ core/mode_switcher.py       复用：事务切换/回滚
  ├─ core/mode_assets.py         复用：基线/DX12 资产
  ├─ core/dx11_injector.py       复用：XXMI -x WWMI -n
  └─ core/dx12_mode.py           复用：-dx12 + add-on 校验
```

- 现有 `MainWindow` 保留为“高级设置”入口；默认启动进入 `SimpleWindow`。
- CLI 增加 `--portable-check` / `--bootstrap` / `--update-check`，供 E2E 使用。
- 首次运行完成后，`data/config.json` 记录 `bootstrapped=true`、游戏路径、XXMI 路径、默认档位。

## 10. 数据与接口变更

### 10.1 `AppPaths`

新增：

```python
@dataclass
class PortablePaths:
    root: Path          # exe 所在目录
    payload: Path       # root/payload
    data: Path          # root/data 或 LOCALAPPDATA 回退
    xxmi: Path          # data/XXMI
    game: Path | None
```

### 10.2 `AppConfig` 新字段

- `portable: bool`
- `bootstrapped: bool`
- `update_base_url: str`
- `auto_check_update: bool`
- `payload_version: str`
- `mods_count: int`（运行时，不持久化也可）

### 10.3 `payload/manifest.json`

```json
{
  "schema": 1,
  "version": "2026.11.22",
  "created": "2026-11-22T19:00:00",
  "files": [
    {"path": "XXMI/Resources/Bin/XXMI Launcher.exe", "sha256": "...", "size": 66955776}
  ]
}
```

## 11. 边界与异常

| 场景 | 用户看到 | 系统处理 |
|---|---|---|
| 没装游戏 | “没找到鸣潮，先安装官方启动器” + 下载按钮 | 不进入主界面 |
| 游戏正在运行 | 一句“检测到游戏正在运行，需要先关闭”+ 自动关闭/确认 | 结束进程后继续；失败给一键修复 |
| 没有 Mod 管理器/Mods 为空 | 黄色“未检测到 Mod”+ 打开文件夹 | 仍可启动 |
| 没有网络 | 不显示更新，不阻塞 | 使用本地 payload |
| 磁盘不足 | “需要约 2GB 空间” | 不释放，给清理建议 |
| payload 损坏 | “核心文件损坏，正在修复” | 从本地 payload 重释放；失败给 CDN 下载 |
| XXMI 配置签名失败 | “正在重建配置” | 重新生成密钥/签名 |
| DX12 启动失败 | “DX12 没起来，已回 DX11” | 自动 restore_baseline |
| RenoDX 1114 | 黄色“插帧未加载，游戏可继续” | 重试一次；仍失败降级启动 |
| 杀软拦截 exe | “被安全软件拦截” | 给加入信任的图文步骤/诊断包 |
| 路径含中文/空格 | 正常 | pathlib + 短路径兜底 |
| 便携目录不可写 | “已切换到用户数据目录” | 回退 `%LOCALAPPDATA%` |

## 12. 验收标准

### 12.1 主流程

- [ ] **AC1** 干净 Windows 10/11 x64，仅安装鸣潮；双击 exe 只出现一次 UAC，随后自动完成环境准备。
- [ ] **AC2** 主界面只有一个主按钮“开始游戏（推荐）”；点击后游戏启动，无 XXMI 窗口、无文件复制。
- [ ] **AC3** 游戏进程加载 `d3d11.dll`/`reshade\d3d12.dll`，ReShade.log 出现 RenoDX 注册/SR create。
- [ ] **AC4** `WWMI\Mods` 有 Mod 时显示数量，且 Mod 生效；为空时黄色提示但不阻止启动。
- [ ] **AC5** 第二次启动记住游戏路径与档位，不需要重新选择。
- [ ] **AC6** 点“尝试 DX12”成功则进 DX12；失败自动回 DX11，不需要用户修文件。
- [ ] **AC7** 任意失败后点“一键修复”，能恢复到可启动 DX11 状态。
- [ ] **AC8** 退出后 `data/` 保存配置/备份/日志；`payload/` 未被用户数据污染。

### 12.2 兼容与异常

- [ ] **AC9** 已有 XXMI 用户：首次运行直接使用现有 XXMI，原有 Mod/额外库/签名不被破坏。
- [ ] **AC10** 无 XXMI 用户：内置 XXMI 自动释放，配置/签名成功，XXMI `-n` 可启动。
- [ ] **AC11** 断网首次运行：核心已内置，能完成准备并启动；仅更新检查跳过。
- [ ] **AC12** CDN 404/超时/哈希不符：不破坏当前 payload，不阻塞启动。
- [ ] **AC13** 游戏/XXMI 进程残留：启动前自动结束；失败提示关闭后重试。
- [ ] **AC14** 便携目录只读：自动回退 `%LOCALAPPDATA%` 并提示。
- [ ] **AC15** 诊断包不包含 `private_key.der`、用户账号、Mod 文件。

### 12.3 测试

- [ ] **AC16** `python run_tests.py` 全绿。
- [ ] **AC17** `tools/e2e_portable.py` 在预提升 runner 下完成：首次准备 → DX11 启动 → 停止 → DX12 尝试 → 回滚 → 再 DX11。
- [ ] **AC18** 干净 VM 矩阵：无 XXMI / 有 XXMI / 无 Mods / DX11 only / DX12 失败，全部有明确结果。

## 13. 测试计划

### 13.1 单元

- `PortablePaths`：exe/payload/data 解析、只读回退、中文/空格路径。
- `PayloadManifest`：SHA-256、缺文件、损坏、版本比较。
- `Bootstrap`：游戏检测、XXMI 选择、配置生成、ECDSA 签名、私钥不落 payload。
- `Mods`：空目录、含 `mod.ini`、嵌套目录、不可读。
- `UpdateService`：manifest 解析、404、超时、哈希不符、原子替换。
- `SimpleWindow` 状态机：未准备/准备中/可启动/启动中/失败/可修复。

### 13.2 集成（临时目录）

- 假游戏树 + 假 `XXMI Launcher.exe` + 假 ReShade/wwmi 文件。
- 首次 bootstrap → 生成配置 → 签名验证 → 冻结基线。
- 模拟 DX12 启动失败 → 自动 restore_baseline → 文件哈希回到 DX11。
- 模拟 payload 损坏 → 一键修复 → 重新释放。

### 13.3 干净 VM E2E

- 环境：Windows 10/11 x64，只有鸣潮；无 Python/XXMI/ReShade/Mod。
- 运行 `tools/e2e_portable.py`：
  1. 解压便携包。
  2. 启动 exe（UAC 自动）。
  3. 等待 `bootstrapped`。
  4. 点“开始游戏”（脚本调用同一服务，不点 UI）。
  5. 校验 `Client-Win64-Shipping.exe`、模块、ReShade.log。
  6. 停止 → 尝试 DX12 → 校验 add-on 或回退。
  7. 恢复基线 → 再次 DX11。
  8. 报告 JSON。

## 14. 分期

### P0（本期实现）

- 文件夹便携版构建脚本 + payload 裁剪。
- `PortablePaths`、`PayloadManifest`、`BootstrapService`、ECDSA 签名。
- `SimpleWindow` 主界面（主按钮 + DX12 次级 + Mod 状态）。
- 复用 `DualModeService`，DX11 一键启动，DX12 尝试与自动回退。
- 一键修复（基础版）、诊断包。
- 测试 + `tools/e2e_portable.py`。

### P1

- CDN 更新下载/原子替换。
- 首次运行网络检测与离线包提示。
- 更细的 Mod 状态（管理器标记、重复 Mod 检测）。

### P2

- 安装包/卸载器、代码签名、自动更新守护进程。
- 多语言、托盘常驻。

## 15. 风险与回滚

| 风险 | 影响 | 缓解 |
|---|---|---|
| 内置 XXMI 配置/签名在新机器失效 | DX11 起不来 | 首次运行本地生成密钥并签名；失败自动重建 |
| payload 体积大/首次释放慢 | 用户以为卡死 | 进度条 + 阶段文案；只释放一次 |
| 杀软误报 | exe 被删/拦截 | 诊断包、加信任图文；P2 代码签名 |
| 外部 Mod 管理器不写 `WWMI\Mods` | 无 Mod | 界面明确路径 + 打开文件夹；不假装成功 |
| DX12 不稳定 | 用户卡住 | 默认 DX11；DX12 失败自动回滚 |
| CDN 不可用 | 无法更新 | 核心内置；失败静默 |
| 便携目录只读 | 无法写 data | 回退 LOCALAPPDATA 并提示 |

### 回滚

- 首次准备前不覆盖用户已有 XXMI；使用前备份。
- 每次切换前备份；失败恢复。
- `data/backups/` 保留最近 10 份；`payload/` 更新失败保留旧版。
- 提供“恢复 DX11 基线”与“重建内置核心”。

## 16. 待实现前确认

| # | 问题 | 默认方案 |
|---|---|---|
| Q1 | 现有 XXMI 与内置 XXMI 同时存在时用哪个 | 优先现有；损坏/签名失败回退内置 |
| Q2 | 便携包是否需要包含 XXMI 图形界面 | 保留，仅用于高级/兼容；默认 `-n` 不打开 |
| Q3 | 更新清单签名 | P0 只校验 SHA-256；P1 加 Ed25519 签名 |
| Q4 | 一键修复是否允许自动结束游戏 | 是；先提示“将关闭游戏”，用户确认一次 |
| Q5 | 诊断包内容 | 配置脱敏、日志、进程/模块、哈希清单；排除密钥/Mod |
