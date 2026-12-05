# 鸣潮 DX11 / DX12 三模式启动器 v0.5.11

发布日期：2026-12-04

## Overtone 衣柜汉化（26.1130.2 zh-CN）

启动器自带的 Overtone 运行时换成 **26.1130.2 衣柜简中** 版：游戏内衣柜、设置页、
诊断页都显示中文。之前一直是 Timbre 26.1114.0 的英文构建。

### 为什么不是改 `overtone.settings.json`

实测三份汉化包对应不同构建：

| 汉化包 | 内容 | 说明 |
|---|---|---|
| `Overtone 衣柜简体中文 26.1123.0.zip` | 只有 `dxgi.dll` | 文案编译在宿主里 |
| `Overtone 衣柜简中 26.1130.0.zip` | `dxgi.dll` + `settings.json` | 同上，另带翻译表 |
| `Overtone 衣柜简中 26.1130.2.zip` | `dxgi.dll` + `settings.json` | 本项目采用 |

对 26.1130.2 的 `dxgi.dll` 做过字符串核对：`启用手柄`、`二分排查`、`隐藏 UID`
等 108 条 zh-CN 文案以 UTF-8 常量形式编进宿主，`overtone.settings.json` 里的
`translations.zh-CN` 是同一份内容。反过来，26.1114.0 的宿主既没有
`translations` 查表、也没有任何中文文案，只改 JSON 只会显示英文——所以汉化必须
换宿主。`overtone-d3d12.dll` 与 `dxcompiler.dll` 两个版本一致，不需要动。

### 汉化的真正开关：`[Overtone] Language=`

换完宿主后实测界面仍是英文（右侧 WARDROBE / LOADOUTS / SETTINGS / TOOLS），
`overtone.log` 里 `settings: ...; names in English`。反汇编 26.1130.2 的
`dxgi.dll` 找到运行时用 `Overtone` + `Language` / `Names` 两个键查自己的配置表，
键就写在 `%APPDATA%\Overtone\settings.ini` 的 `[Overtone]` 段；缺省即英文。
在 `settings.ini` 的 `[Overtone]` 下加一行：

```ini
[Overtone]
Settings=2
Defaults=2
Language=zh-CN
```

再进游戏，日志变成 `names in zh-CN`，衣柜侧栏变成 **衣柜 / 穿搭方案 / 设置 / 工具**
（截图对照：`data\overtone-zh-check\zhCN5-home.png`）。

启动器现在会自动做这件事：创建 `settings.ini` 时按 Windows 界面语言写入
`Language=`（中文系统写 `zh-CN`，日/韩/德/法/西同理，其他语言留空 = 英文）；
已有文件里没有这个键时补上，用户自己选过的值不覆盖。这样干净机器上装完
启动器直接就是中文，不需要手改 ini。

### 改了哪些东西

- `core/overtone_mode.py`：`OVERTONE_VERSION` → `26.1130.2`；`overtone-dxgi.dll`
  与 `overtone.settings.json` 的 SHA-256 pin 换成汉化版；其余两个文件 pin 不变。
- `tools/build_payload.py`：新增 `--overtone-zh <zip>`；缺省时在 `overtone_汉化\`
  里自动找与固定版本一致的 `*简中*.zip`。把包内 `dxgi.dll` 落成
  `overtone-dxgi.dll`、`settings.json` 原样落盘，然后按 pin 校验；拿不到汉化版
  或版本不一致时构建直接失败，不会打出“看着像汉化、其实是英文”的包。
- `core/overtone_mode.py`：新增 `system_overtone_language()`（按
  `GetUserDefaultUILanguage` 的主语言 ID 映射到 Overtone 的语言码），
  `ensure_overtone_library()` 创建/补全 `[Overtone] Language=`。
- `core/mode_assets.py`：修掉版本升级时的一个实际坑——`ensure_overtone()` 原来
  只要 `modes\overtone` 里四个文件名都在就直接返回，于是旧版英文宿主一直留在
  暂存目录，每次部署又被拷回 Win64。现在先比对 pin，发现暂存的是旧版就重新暂存。
  `overtone_allow_drift` 打开时保持“接受现有暂存”的旧行为。
- 新增回归测试 `OvertoneRestageTests.test_stale_staged_copy_is_replaced`。

### 怎么用

1. 用启动器切到 **DX12 Overtone**（`--switch overtone`，或 GUI 里的 Overtone）
   正常启动；启动器会自动把汉化版四个文件部署到 `Client\Binaries\Win64`。
2. 进游戏后开衣柜，界面即为中文，`overtone.log` 首行是
   `=== run started ... by overtone 26.1130.2 ... ===`。
3. 想确认部署的字节：

   ```powershell
   Get-FileHash "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64\dxgi.dll" -Algorithm SHA256
   # 应为 613acaf37b755c4c3a9b9c5de9d5b0bbe5f532ec1eba05d220800909f879c8de
   ```

### 注意

- 语言按系统 UI 语言自动选择（本机 `zh-CN`）。非中文系统的机器上仍是英文。
- **不要用 Timbre 的 Play 启动**：Timbre 会重新部署它自带的 26.1114.0 payload，
  把汉化覆盖回英文；用启动器的 Overtone 模式启动即可。
- 回滚：`data\backups\overtone-en-<时间戳>\` 里是替换前的 26.1114.0 四个文件，
  拷回 `Win64` 即恢复英文版；随后打开 `overtone_allow_drift` 或把 pin 改回旧值，
  启动器才不会再次拒绝。

### 验证

- 269 个单元测试全部通过（原 268 + 新增 1）。
- `--status`：`detected_mode=overtone`、`overtone_problems=[]`、
  `overtone_deployed=true`。
- 部署后 `Win64` 四个文件的 SHA-256 与 pin 完全一致。

## 模组显示不了（"打开 Timbre 更新"）：描述格式 43 vs 63

换到 Overtone 26.1130.2 后，旧库里由 Timbre 26.1114.0 写的
`overtone.mod.toml` 全是 `format = 43`，而 26.1130.2 运行时读
`description = 63 / export = 26`，于是每张图都报：

```
its overtone.mod.toml would not read: the description states format 43,
older than this build reads; this runtime reads format 63 and export 26
```

这是**版本配对**问题，不是汉化问题：DLL 与描述必须同一代。

### 修复

1. **Timbre 升到 26.1130.2**（官方 `tonewright/overtone-releases`，
   `Timbre_26.1130.2_x64-setup.exe`）。安装包 SHA-256
   `79b34058…5635` 与签名索引 `index.toml` 的条目一致；索引里 26.1130.2
   的契约为 `description = 63, export = 26`。
2. Timbre 26.1130.2 首次运行会把整个库重写成 `format = 63`（本例 22 个
   描述全部升级）。之后最新一次游戏内日志为
   `10 mods drawn ...`，不再有 format 43 拒绝；之前被拒的达妮娅也
   `arrived` 绘制。
3. 便携包的 `payload\timbre` 同步换成 26.1130.2。

### 启动器侧的两处配套

- **旧格式视为未描述**：`undescribed_mods()` 现在把
  `format < 63` 的描述也算作需要 Timbre，这样用户升级运行时后，
  下次启动会自动跑一次 Timbre 把旧库升级，不会卡在
  "打开 Timbre 更新"。
- **Timbre 26.1130.2 的内存补丁偏移**：`timbre_guard.py` 里进程扫描
  助手（`Process32FirstW/NextW`）与游戏运行时闸门的 RVA 重新定位：
  - 扫描助手：`0xB728CD → 0xCDEF2F`，结果点 `0xB72A4E → 0xCDF0B7`
  - 闸门调用：`0x192B18A → 0x1C69236`（仍为 `FF 50 28`）
  - Frida 脚本里的偏移同步更新；`272` 个测试全部通过。

### 注意

- 现在 **Timbre 与 Overtone 必须同代**：26.1114 的 Timbre 拒绝写
  26.1130 的库（日志 `this build leaves the library alone`），反之
  26.1130 的运行时拒读 26.1114 的描述。便携包已自带匹配的 26.1130.2。
- 回滚：`data\backups\timbre-261114\timbre.exe` 是旧 Timbre；但回滚
  Timbre 时要连 Overtone 一起回滚到 26.1114，否则格式仍然不匹配。

## Timbre 窗口不再偶尔弹到桌面上

自动导入有三条启动 Timbre 的路径，之前只有一条做了隐藏，而且只隐藏 6 秒：

| 路径 | 旧行为 | 问题 |
|---|---|---|
| 启动前自动导入 `_start_timbre` | SW_HIDE + 6 秒轮询隐藏 | intake 常要 10–60 秒，WebView2 首帧/更新提示在 6 秒后才出现 |
| 影子导入 `overtone_shadow._start_timbre` | 只有 SW_HIDE | 游戏运行中描述新 Mod 时完全没有隐藏 |
| 游戏内 Frida 守卫 `_run_frida` | 只隐藏游戏窗口 | Timbre 主窗口在 describe 期间可见 |

修复 `core/timbre_window.py`：每个进程一个 `TimbreWindowGuard`，

- 安装 `EVENT_OBJECT_CREATE` / `EVENT_OBJECT_SHOW` 的 WinEvent 钩子，窗口一创建/显示就在回调里隐藏，**不留任务栏/Alt-Tab 闪现**；
- 每 20 ms（`MsgWaitForMultipleObjects`，有钩子消息立即唤醒）兜底枚举一次顶层窗口；
- 覆盖根进程、其子进程和同 exe 的自我重启副本，进程退出后自动结束；
- 三条路径全部接入；启动时附带 WebView2
  `--disable-background-timer-throttling --disable-renderer-backgrounding
  --disable-backgrounding-occluded-windows`，隐藏窗口不会拖慢描述。

实测（同一冒烟脚本，25 秒采样）：修复前抓到 1 次可见的 `Timbre` 窗口；改为 WinEvent 钩子后连续 3 次运行均为 **0 次**可见窗口。`276` 个测试通过。

## 运行时补丁更新：d3d12 桩换成官方 26.1130.2 版本

官方 26.1130.2 payload 的 `overtone-d3d12.dll` 已换代（39,936 字节，
`22b600…`），旧 26.1114 桩（39,424 字节，`ebc298…`）不再匹配。
`OVERTONE_FILES` 的 pin 已更新，payload 重新从
`%APPDATA%\Overtone\payload` 取官方同代文件；`dxcompiler.dll` 未变。
新桩实测：游戏注入正常，中文界面不变，`10 mods drawn`，无格式拒绝。

## DX12 Overtone 专用便携包

新增 `build_overtone_only.ps1`，产出只含 Overtone 模式的精简包：

```
dist\WuWaLauncher-Overtone-0.5.11-<日期>.zip
```

- payload 只带 `payload\overtone`（汉化运行时）与 `payload\timbre`（描述服务），
  不含 `XXMI` / `dx12` / `runtimes`，体积约为完整包的四成；
- `payload\overtone-only.json` 是变体标记：启动器据此跳过 XXMI 检测与
  `ensure_xxmi`，把库固定到 `data\XXMI\WWMI\Mods`，首次启动自动写入
  `[Overtone] Language=`；
- 界面只保留一个“启动 DX12 Overtone”按钮（简洁窗口），高级窗口隐藏 DX11 /
  DX12 入口与“恢复 DX11 基线”，调用其他模式会返回
  “这个便携包只包含 DX12 Overtone 模式”；
- 子集 `manifest.json` 只列出包内文件，bootstrap 校验不会因缺少 XXMI 失败；
- 备份目标在 Overtone-only 下只覆盖四个 Win64 文件名与 XXMI 配置，不再调用
  需要 DX12 资产的 plan。

构建：`powershell -File build_overtone_only.ps1`（会先跑 `build_portable.ps1`，
可加 `-SkipAppBuild` 复用已编译的 `dist\WuWaLauncher`）。

## 锁死 Timbre 自更新（重要）

实测 Timbre 会在启动时静默自更新：26.1130.2 在一次导入后变成了 **26.1201.0**，
同时把 `%APPDATA%\Overtone\payload` 换成 26.1201，并把整个 Mod 库重写成
`format = 66`——与固定的 Overtone 26.1130.2（读 63）再次不匹配，Frida 守卫偏移
也会失效。

处理：

- `tools/build_payload.py` 在暂存 `timbre.exe` 时把更新器仓库
  `tonewright/overtone-releases` 等长替换为 `tonewright/overtone-disabled`；
  版本检查 404 后静默失败，运行时与 Timbre 只会随启动器新版本移动；
- 已把本机 Timbre 恢复到 26.1130.2 并写入同样的补丁；
- 官方 payload 已恢复到 26.1130.2（dxgi `5dac22d6…`、d3d12 `22b600f9…`）。

注意：**不要重新安装官方 Timbre**，也不要运行它的安装器；那会把更新器补丁覆盖掉，
下一次启动又会自更新并改写库格式。需要升级时由启动器带新版本。

### 库格式 66 → 63 的修复（本机）

- 备份：`data\backups\mods-format66-<时间戳>\`（原 toml 与 `.overtone`）、
  `data\backups\profile-before-id-remap.toml`；
- 用影子库 + Frida 守卫逐个重描述，10 个可绘制模组已回到 `format = 63`；
- 新描述生成了新 id，已按 `was` 路径把 `[drawn]` 与 `[preset.*]` 全部重映射，
  profile 悬空 id 为 0；
- 两个不在 profile 里的大模组（绯雪、心月狐-微熟风）与 RabbitFX/UID 前置
  目录未完成，游戏退出后启动器的自动导入会再试。

## 启动界面：一个“开始游戏”按钮 + 三种启动方式说明

简洁界面（便携版默认）不再并排三个启动按钮，改成：

- 三张可点选的启动方式卡片，选中项高亮；
- 每张卡片写清链路：
  - **DX11 XXMI（推荐）**：XXMI / WWMI 3DMigoto · ReShade 滤镜 · RenoDX DLSS5 · 插帧
  - **DX12 Overtone**：Overtone 衣柜（简体中文）· 模组按角色管理 · 不含滤镜 / DLSS5
  - **DX12 WWMI 版本**：原生 DX12 · WWMI 模组加载 · RenoDX DLSS5 · 不含 Overtone
- 底部只有一个“开始游戏”按钮，按当前选中的方式启动；启动失败/回滚后按钮会改成
  “用 DX11 开始游戏”或“一键修复”，选择卡片仍可切换。

高级界面（非便携或打开高级设置）同样把原来的分段选择器换成三张说明卡片，
“开始游戏”按钮移到卡片正下方并保持唯一。

另外修正：窗口标题、CLI 横幅与所有构建一直显示 **0.5.10**，因为版本号在
`wuwa_dx12_launcher/__init__.py` 里硬编码，bump 只改了 `pyproject.toml`。
现已改为 0.5.11，并新增测试保证两处一致。

## 2026-12-05 修复：未启用的 Mod 也会进入描述

诊断包 PC212-4-033 里的 8 个 Mod 只有 1 个启用，游戏里也只出现那一个：
桥接的热导入按设计跳过 `DISABLED_` 前缀的 Mod，之后启用前也不会再描述，
Home 里始终看不到另外 7 个。

- `_pending_from_snapshot` 不再按前缀过滤：游戏运行中安装的停用 Mod 也会
  进影子导入、生成 `overtone.mod.toml`；profile 仍按前缀保持停用，Overtone
  不会画。之后在「Mod 管理」里启用只重写 profile，热重载即可，不再跑 Timbre；
- 影子导入成功后只把本批真正交给 Timbre 的 Mod 记为「已尝试」；之前把整库
  未描述项（包括没进批的）都写进 `overtone-intake.json`，关闭游戏后的整库
  导入因此看到「未描述=0」，那些 Mod 永远不会被描述；
- `overtone-intake.json` 增加 `version=2`；读到旧文件时丢弃 `DISABLED_` 路径
  的旧结论，给它们一次真正的 Timbre 尝试，真实失败随后仍会被记住；
- 启动前自动导入后，若新入库的 Mod 仍带 `DISABLED_` 前缀，状态栏提示去
  「Mod 管理」启用（与 `app.py` 已有的日志一致）。

### 在衣柜里启用后又被自动停用

诊断包 PC1-20-234-20261205-165134：在 Overtone Home 里选中一个 Mod 后，
用 Home 里的按键切换角色部位，这个 Mod 会立刻从 profile 里消失。

- Home 切换部件会写 `character\…\.overtone\state.toml` / `export.toml`；
  启动器的文件夹监视把这种 mtime 变化当成 Mod 变化，按 `DISABLED_` 前缀
  重写了 profile，「启用」被撤掉（`overtone.log` 里连续出现
  `the game wrote the profile: drew …` 紧跟着 `0 mods drawn`）；
- 监视器和桥接现在只在 Mod 根目录集合或描述状态变化时才同步，`.overtone`
  里的状态写入不再触发；
- `sync_from_prefix()` 不再删除「文件夹停用、但 `was` 正好指向这个文件夹」
  的 profile 条目——那是用户在 Home 里的选择，Overtone 按 profile 照画；
  只有条目写完之后文件夹又被改名（`was` 不再匹配）才移除；
- Mod 管理里这种行显示「Overtone 已启用（文件夹停用）」，不再当成错误。

### 启动前不再复制 WWMI 里的 Mod

诊断包 PC1-20-234-20261205-175150：第一次准备环境时
`bootstrap: 从旧 XXMI 导入 Mods C:\XXMI\WWMI\Mods` 一直跑到
`Mods 导入完成，共 22 个`，用了 81 秒，之后才能开始游戏。

- 启动器不再把旧 WWMI 的 Mod 复制进内置 `data\XXMI`；
- 启动时只做快速自动检测：已安装且完整的 XXMI 直接复用；找到 WWMI 但
  XXMI 缺运行时文件时，先用内置 XXMI 兜底，并把找到的路径写进提示；
- 没检测到时，状态栏和弹窗会提示到「高级设置 → WWMI 目录」手动选择；
  内置路径只作兜底，不含用户原来的 Mod；
- 用户在设置里选中该 WWMI 后，只补齐缺失的运行时文件（`repair_xxmi`），
  Mod 原地使用，不再复制；
- 已经用内置 XXMI 跑过、但还没选 WWMI 的机器，每次启动都会再做一次快速
  检测（只读目录，不复制），有可用/不完整的 WWMI 就继续提示，选好后提示消失；
- 在设置里选了自定义 WWMI 会清掉 `use_bundled_xxmi` 标记，下一次准备不会
  再被强制回内置。

### Timbre 只描述了几个 Mod 就停了

诊断包 DESKTOP-CFPH754-20261205-183104：全新库 50 个 Mod，
`自动导入结果 … 新描述=4 仍缺=46 用时=5686ms`，`timbre.log` 停在
`intake taking in …`，始终没有 `intake took …`。

原因：`run_intake` 的完成判断是「同一段日志里出现 intake 和 took」，而
Timbre 开头就会打印
`install wuwa: took the library Overtone draws`。于是 intake 刚开始就被
判完成，1 秒后 `close_after` 把 Timbre 杀掉，只来得及写 4 个描述。

- 完成信号改成精确的 `intake  took N drops in:`，并等随后的
  `describe N described …` 摘要（或 2.5 秒静默）再收尾；
- Timbre 自我重启/子进程继续写日志时按日志静默判断结束，不再按父进程退出
  提前收尾；
- 影子导入暂存时，`.overtone` 状态和 `overtone.mod.toml` 改为复制而不是
  硬链接：正在穿着的 Mod 被 Overtone 写入 `state.toml` / `export.toml` 时，
  硬链接会让 Timbre 判定「changed while it was imported」而拒绝描述；
- 新增日志判定与暂存复制的回归测试。

## 一键回退：回到第一次打开启动器前的文件状态

新增「一键回退」，无论之前用过 DX11 / DX12 / Overtone 哪种方式启动，都能把
游戏和 XXMI 还原到启动器第一次准备之前的状态：

- **首次快照**：第一次准备环境时、在写任何文件之前，把启动器可能改动的路径
  记录到 `data\rollback\first-run\`（存在就复制，不存在就记成“缺失”）：
  - `Win64` 里的注入器 / ReShade / Overtone / WWMI-DX12 文件、`licenses` 目录；
  - `Engine.ini`、`UserEngine.ini`；
  - XXMI 的 `XXMI Launcher Config.json`、`WWMI\d3dx.ini` / `d3dx_user.ini`、
    `d3d11.dll` / `d3dcompiler_47.dll`、`reshade\d3d12.dll` /
    `nvngx_dlssnr.dll` / `ReShade.ini` / `renodx-dlss5.addon64`、
    `WuWaSwapchainProxy.dll`、`Resources\Bin\XXMI Launcher.exe`、
    `Mods\overtone.profile.toml`；
  - `%APPDATA%\Overtone\settings.ini`；
- **升级兼容**：旧版本安装没有快照时，首次建立会优先取
  `data\modes\baseline` 里的冻结副本和最早的 `data\backups\*dxgi-conflict*`
  里的原始文件，尽量还原到启动器第一次改之前；
- **回退过程**：先结束游戏 / XXMI / Timbre，把当前状态备份到
  `data\backups\before-rollback-<时间>`（文件用硬链接，不占额外空间），
  再逐项还原；第一次打开时不存在的文件会被删除；
- **入口**：简洁界面底部「一键回退」、高级界面快捷按钮「一键回退」、
  命令行 `--rollback`；
- **边界**：Mod 内容、游戏存档、启动器自己的 `data\` 都不动；Mod 文件夹里的
  `.overtone` 描述/状态文件也不动（只恢复 `overtone.profile.toml`），
  需要彻底移除启动器时再删除便携目录。

`304` 个测试通过。
