# 鸣潮 DX11 / DX12 双模式启动器

独立 Windows 启动器，严格按两个参考实现：

- **XXMI Launcher**：DX11 使用用户当前 XXMI + WWMI + ReShade/RenoDX 注入链。
- **GameBanana tools/24450（WWMI-DX12）**：DX12 使用 ReShade 6.8+ add-on。

启动器负责：检测游戏 / WWMI / ReShade / add-on，冻结 DX11 基线，准备 DX12 资产，一键结束进程、切换 Win64 文件、启动游戏并校验模块/日志；失败自动回滚。

## 小白便携版（推荐给最终用户）

产物：

```text
dist\WuWaLauncher\WuWaLauncher.exe           管理员清单版
dist\WuWaLauncher\WuWaLauncher-Standard.exe  标准用户版（推荐）
dist\WuWaLauncher\payload\
dist\WuWaLauncher-portable-0.2.14-20261125.zip   # 解压即用（约 780 MB，含四份 DLSS5 运行时）
```

使用：

1. 解压 zip 到任意可写目录（不要只解压 exe）。
2. 双击 `WuWaLauncher-Standard.exe`（推荐）或 `WuWaLauncher.exe`，UAC 点“是”（只需一次）。
3. 第一次会自动检测鸣潮、准备内置 XXMI、生成/签名配置、冻结 DX11 基线。
4. 点“开始游戏（推荐）”（DX11）。想试 DX12 点下面那行“尝试 DX12”，失败会自动回 DX11。

便携版特性：

- 不需要安装 Python / XXMI / ReShade；`payload` 内置核心。
- 已有 `F:\XXMI` 的用户自动复用现有 XXMI；没有的用户从 `payload` 释放到 `data\XXMI`。
- 首次在 `data\XXMI\Resources\Security` 生成 ECDSA P-384 密钥，签名 `extra_libraries`，不把私钥打进 payload。
- 默认 DX11；RenoDX 1114 自动结束进程重试一次。
- 内置 RenoDX DLSS5 v7.5 中文插件（单插件）；首次准备/一键修复会备份并清理游戏 `Win64` 与 `WWMI\reshade` 里旧的 ReShade/DLSS5 冲突文件。
- DLSS5 神经渲染运行时按显卡自动选择：RTX 20/30、40、50 各用专用版；启动失败会先切内置 XXMI 再试，仍失败才落通用版；识别不到显卡时用通用版。
- `[RenoDX.DLSS5]` 新装默认 `NRPasses=1`、`NRResolutionScale=0.6`、`NRLookMode=0`、`NRLookStabilize=0`；每次 DX11 启动前强制 `NRPasses<=1`、`NRResolutionScale<=0.6`、`NRLookStabilize=0`，避免多层/全分辨率触发 D3D11 bridge lost，以及 NR 时域稳定化引起的画面闪烁。
- Mod 放在 `data\XXMI\WWMI\Mods`；旧 XXMI（含 `%APPDATA%\XXMI Launcher\WWMI\Mods`）里的 Mod 会在首次准备/一键修复时自动复制过来，原目录不动。
- 「Mod 管理」窗口：一个开关同时改文件夹 `DISABLED_` 前缀和 Overtone 的 `overtone.profile.toml`；JASM / XXMI 改完文件夹后点「从文件夹同步」即可让 Overtone 生效。
- 手动选择只含 WWMI 的 XXMI（缺 `WWMI\reshade\d3d12.dll`、`d3d11.dll` 或 `XXMI Launcher.exe`）时，纯英文路径会从内置 XXMI 自动补齐缺失文件，不覆盖已有文件；路径含中文或补不齐时自动改用内置 XXMI（3DMigoto 在非 ASCII 路径下会在游戏首帧退出）。
- 不完整的已有 XXMI（缺 `WWMI\reshade\d3d12.dll` 或 `Core\WWMI`）在自动扫描时会被跳过，自动改用内置 XXMI。
- 切回 DX11 时自动清理游戏目录里残留的 DX12 ReShade `dxgi.dll`，避免 `E032` 注入冲突。
- `data\` 保存配置/备份/日志，可整体备份；删除后重新准备。
- 诊断包不包含 `private_key.der`；导出后自动打开 zip 所在文件夹。

构建：

```powershell
powershell -ExecutionPolicy Bypass -File .\build_release.ps1
```

`build_release.ps1` 会调用 `build_portable.ps1` 生成管理员版与 payload，再用 Nuitka 生成标准用户版，清理 `data\` 后压缩为
`dist\WuWaLauncher-portable-<版本>-<日期>.zip`，并写出 `SHA256SUMS-<版本>.txt`。
只构建管理员版可单独运行 `build_portable.ps1`；云电脑测试包用 `build_cloud_kit.ps1`。

## 三条链路

| 模式 | 入口 | 参数 | Mod 层 |
|---|---|---|---|
| DX11 | `XXMI Launcher.exe -x WWMI -n`（无窗口） | XXMI 配置 + `d3d11_mode_cmd_args=-dx11` | `3dmloader` + `d3d11.dll` + ReShade/RenoDX `d3d12.dll` |
| DX12 | `Wuthering Waves.exe`（UAC 提升） | `-krqlv=<uhd\|hd\|sd> -dx12` | ReShade `dxgi.dll` + `wwmi_dx12.addon64` |
| DX12 Overtone | `Wuthering Waves.exe`（UAC 提升；可改为直启客户端） | `-dx12 -d3d12 -krqlv=<uhd\|hd\|sd>` | Overtone `dxgi.dll` + `d3d12.dll` + `dxcompiler.dll` |

DX11 不自行调用 `3dmloader.Inject`：XXMI 已经处理注入时机和 `extra_libraries`，重复注入会触发 1114。启动器只调用 XXMI 自带的 `-n/--nogui` 与 `-x WWMI`。

### 第三种启动方式：DX12 Overtone（对照 Timbre）

`--switch overtone` 复刻 Timbre 26.1114 的 `overtone-launch`：

1. 把 payload 拷进 `Client\Binaries\Win64`，四个文件与 Overtone 自己部署的字节一致：

   | payload | 落盘名 | 作用 |
   |---|---|---|
   | `overtone-dxgi.dll` | `dxgi.dll` | DXGI/D3D12 Present 宿主 |
   | `overtone-d3d12.dll` | `d3d12.dll` | `D3D12CreateDevice` 桩，转给宿主 |
   | `dxcompiler.dll` | `dxcompiler.dll` | DXC v1.9.2607（固定版本） |
   | `overtone.settings.json` | `overtone.settings.json` | 版本 2 设置表 |

2. 启动 Kuro 薄封装 `Wuthering Waves.exe`，参数 `-dx12 -d3d12 -krqlv=<档位>`。
   档位默认自动判断：`Client\Content\HD` 存在 → `hd`，否则 `UHD` → `uhd`，都没有 → `sd`。
3. 以 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 的
   `=== run started ... by overtone <版本> in Wuthering Waves, process <PID> ===`
   作为注入成功判据。

payload 来源按顺序：设置里的 `overtone_payload` → 便携包 `payload\overtone` →
`%APPDATA%\Overtone\payload`（Timbre 自己缓存的目录）。四个文件按 SHA-256 固定，
版本更新时在 `core/overtone_mode.py` 里改 pin，或打开 `overtone_allow_drift`。

```powershell
# 只切换文件（不启动）
wuwa-dx12-launcher --switch overtone --no-launch
# 切换并启动
wuwa-dx12-launcher --switch overtone
# 直启 Client-Win64-Shipping.exe（Timbre 的 start_client_directly）
wuwa-dx12-launcher --switch overtone --overtone-direct
# 指定 payload
wuwa-dx12-launcher --switch overtone --overtone-payload "D:\Overtone\payload"
```

切回 DX11/DX12 时会自动移除 Overtone 的四个文件；切走前的文件都在
`%APPDATA%\WuWaDX12Launcher\backups` 里，`--restore-baseline` 可回到 DX11 基线。

### Overtone 的 Mod 开关（与 WWMI / JASM 同步）

3DMigoto 在 `WWMI\d3dx.ini` 里用 `exclude_recursive = DISABLED*` 跳过被停用的
Mod，所以 JASM / XXMI 给文件夹加 `DISABLED_` 前缀对 DX11 有效。Overtone 不走
3DMigoto 的 include 扫描，它只画 `overtone.profile.toml` 里 `[drawn] selected`
列出的 Mod（按每个 Mod 的 `overtone.mod.toml` 里的 `id`）。因此只改文件夹名，
Overtone 完全看不到——这就是“JASM 开关对 Overtone 无效”的原因。

启动器现在做双向桥接：

- 启动 Overtone 前，自动按文件夹前缀重写 `[drawn] selected`；
- 启动器窗口打开期间，每秒检查 Mod 文件夹（不只是启动前）：JASM 桌面浮窗
  （Ctrl+Alt+J）勾选后约 1–2 秒自动写入 profile，Overtone 热重载，游戏内立即生效；
  启动器关闭时，改动会在下次用启动器进 Overtone 时同步；
- 「Mod 管理」窗口里拨动开关，会同时改文件夹名和 profile；
- JASM / XXMI 自己改完文件夹后，也可点「从文件夹同步」按文件夹状态覆盖 profile；
- JASM / XXMI 新装的 Mod 只是源文件；Overtone 的库需要 **Timbre 的 intake** 生成
  `overtone.mod.toml` 描述。点「Timbre 导入」（Timbre 在运行时先确认重启）会启动
  Timbre、等待 `intake ... took` 完成并重新统计；之后在 Overtone Home 点
  **Read the library again**，或重进游戏。RabbitFX / 隐藏 UID 这类没有可描述网格的
  前置会被标 `nothing describes it`，Overtone 永远不列，两边 Mod 数量不会相等；
- 写 profile 前会备份到 `<库>\.overtone\backups`，并递增 `serial`；Overtone
  检测到文件变化会热重载（游戏内无需重启）。

JASM 的 **F7 游戏内菜单**（`JASM_Menu.ini` + `JASM_Menu/`）是 3DMigoto 产物，靠
`[Key*]`、`[Present]` 和自定义 shader 绘制；Overtone 不加载 3DMigoto，所以这套
菜单在 Overtone 模式下不会出现。桌面浮窗（Ctrl+Alt+J）是独立的外部窗口，能显示，
勾选动作就是改文件夹前缀，上面那条监视会把它同步进 Overtone。JASM 自带启动命令
`Start Wuthering Waves (XXMI)` 启动的是 DX11/XXMI；要在 Overtone 下玩请用本启动器。

库目录默认读 `%APPDATA%\Overtone\settings.ini` 的 `[Game.wuwa] Library=`，找不到
时用 `WWMI\Mods`；也可以用 `--overtone-library` 或配置项 `overtone_library` 指定。
没有 `overtone.mod.toml` 的 Mod（Overtone 还没转换，例如 RabbitFX 这类前置）会显示
“未入库”，开关只对 DX11/JASM 生效。

```powershell
wuwa-dx12-launcher --mods                 # 列出 Mod / 文件夹状态 / Overtone 激活状态
wuwa-dx12-launcher --mods-sync            # 按文件夹前缀同步 profile（JASM 改完后用）
wuwa-dx12-launcher --mods-import          # 启动 Timbre，导入新 Mod 的描述并等待完成
wuwa-dx12-launcher --mods-import --restart-timbre  # Timbre 已在运行时先关再开
wuwa-dx12-launcher --mod-disable "名字"    # 加 DISABLED_ 前缀并移出 profile
wuwa-dx12-launcher --mod-enable "名字"     # 去前缀并写回 profile
wuwa-dx12-launcher --no-mod-sync          # 本次启动不自动同步
```

“以文件夹为准”是唯一状态来源：在 Overtone 覆盖层里临时开关 Mod，下次通过启动器
启动时会按文件夹前缀恢复。

### F7 按键菜单（Overtone）

JASM 的 F7 菜单是 3DMigoto 的 `JASM_Menu.ini` + shader，Overtone 不加载 3DMigoto，
所以那套菜单在 Overtone 下画不出来。启动器按 Overtone 自己的转换格式补一个 F7：

- Overtone 的导入器把每个 WWMI `[Key*]` 开关写成 `overtone.mod.toml` 的
  `[option.<name>]`（`key`、`choices`、`on.show` 等），运行时绑定这个 `key`；
- 启动器窗口开着、且 `Win64\dxgi.dll` 是 Overtone 时，F7 打开一个置顶窗口，
  列出当前 `[drawn]` 激活 Mod 的全部 `[option]`；
- 点一行 = 把该选项的原按键发给游戏（`SendInput`），Overtone 下一帧应用；
- 没有绑定按键的选项（作者没写 `key`，如 `kind = "detected"` 或纯变量开关）会显示
  “无按键”，外部无法触发；
- 只有 Overtone 模式启用这个 F7；DX11 下 F7 仍归 JASM/3DMigoto。

前提：游戏由本启动器以 Overtone 启动且启动器保持打开。发送按键要求启动器与游戏
权限一致——游戏是管理员启动的，所以启动器也要管理员；菜单底部有「以管理员重启」，
UAC 点“是”即可。

Overtone 默认把 F7 绑给「Close-up fade」（近距虚化），并且它已经全局注册 F7，
会挡住启动器的 F7 热键。Overtone 的运行时设置存在
`%APPDATA%\Overtone\settings.ini` 的 `[Runtime.wuwa]` 段（`NoProximityFade=1`
就是它自己写进去的）；`Win64\overtone.settings.json` 只是 schema/默认值表，运行时
不读它。

启动器看到 `Win64\dxgi.dll` 是 Overtone 时，会把 `[Runtime.wuwa]` 里的 `FadeKey`
从 `F7`/`VK_F7` 改成 **Shift+F7**（只改仍是 F7 的项，你自定义的键保留，其他键、
段和 CRLF 原样保留），并在每次启动 Overtone 前重新确认。游戏下次启动后 F7 只开
按键菜单，近距虚化改用 Shift+F7。

改动发生在启动器启动/启动游戏时；当前已经在跑的这局仍持有旧的 F7 注册，所以：
重进游戏即可，或先在 Overtone 覆盖层（Home）→ Settings → Keys 把 Close-up fade
手动改成 Shift+F7。

#### 更快的选择：用 Overtone 自带的原生控件面板

Overtone 的 Home 覆盖层本身就有每个 Mod 的控件面板，它是游戏内 D3D12 绘制的，
点击到生效约 1 帧（60fps ≈ 17ms），比启动器的外部 F7 窗口快得多：

1. 游戏内按 **Home** 打开 Overtone 覆盖层；
2. 进 **Wardrobe**（Ctrl+1），Q/E 切角色或搜索 Mod；
3. 选中/穿上 Mod，按 **→**（或点 **Show its controls**）；
4. 面板列出该 Mod 的 `switch` / `slider` / `look` 行，点击、Enter、←/→ 直接改；
   `Next key` / `Back key` 可以改绑定，`Key:` 显示当前键；
5. 不在场的角色/部件会显示 `not on screen` / `only with …` 并禁用。

启动器 F7 菜单顶部新加了绿色按钮「打开 Overtone 原生覆盖层」：点击后发送 `Home`
并自动收起外部菜单，直接把原生面板叫出来（需要管理员权限，和发送按键一样）。
F7 外部菜单保留为备用；原生面板才是延迟最低的路径。

### ReShade 滤镜（三种模式通用）

启动前把 shader/texture 搜索路径与选中的预设写进当前模式的 `ReShade.ini`：

| 模式 | ReShade 位置 | 配置 |
|---|---|---|
| DX11 | XXMI 的 `WWMI\reshade\d3d12.dll` | `WWMI\reshade\ReShade.ini` |
| DX12 | `Win64\dxgi.dll` | `Win64\ReShade.ini` |
| DX12 Overtone | `Win64\dxgi.reshade.dll`（链在 Overtone 之后） | `Win64\ReShade.ini` |

- 已存在的 `EffectSearchPaths` / `TextureSearchPaths` 条目保留，只补缺失目录；
  预设留空时不动文件里已有的 `PresetPath`。
- 默认扫描 `WWMI\reshade\reshade-shaders\Shaders`、`WWMI\reshade\presets`、
  `Win64\presets`，以及当前 `PresetPath` 所在目录（预设包通常放同一文件夹）。
- 设置页「滤镜」标签：启用开关、预设下拉框、额外 Shaders/预设目录。
- Overtone 的链式加载按 Overtone 的 `<base>.reshade.dll` 约定部署，属实验特性；
  不想用就在设置里关掉「Overtone 模式链式加载 ReShade」。

#### Overtone 链式为什么要用轻量预设

链在 Overtone 后面的 ReShade 只能看到游戏自身的 depth buffer：Overtone 替换的
mod 角色不写入深度，MXAO、SuperDepth3D、DOF 这类深度效果会把上一帧的深度套在
当前画面上——人物移动时脸上/身边会挂着一层跟不上的人影，同时多出 2-3 个全屏
pass（实测 120+ 掉到 70 左右）。

所以 Overtone 模式默认换成启动器生成的
`%APPDATA%\WuWaDX12Launcher\presets\WuWa Overtone Light.ini`，只保留
`Clarity / Vibrance / LumaSharpen / Levels` 四个颜色与锐化效果，并写入
`PerformanceMode=1`、`SkipLoadingDisabledEffects=1`。你的原预设仍用于 DX11 和
普通 DX12；想在 Overtone 下强行用重预设，取消「Overtone 链式时使用轻量预设」
或加 `--no-reshade-light`。

```powershell
wuwa-dx12-launcher --reshade --preset "3 best柔和版"     # 按名字找预设
wuwa-dx12-launcher --preset "F:\...\预设\HDR+.ini"       # 按路径
wuwa-dx12-launcher --filters                             # 看当前预设列表与链状态
wuwa-dx12-launcher --no-reshade                          # 启动时不动滤镜配置
wuwa-dx12-launcher --no-reshade-chain                    # Overtone 不链 ReShade
```

## 前置条件

1. 用 XXMI Launcher 安装好 WWMI（目录包含 `d3dx.ini` 与 `Core\WWMI`），并确认手动点 Launch 能正常启动、RenoDX 可用。
2. 保持当前可用的 DX11 状态（旧 `dxgi.dll`/`d3d12.dll`、`Engine.ini`、`XXMI Launcher Config.json`、`d3dx.ini`、`d3dx_user.ini`）；启动器第一次运行会把这份状态冻结成基线。
3. 运行本启动器，点击“恢复 DX11 基线”或直接启动一次，完成资产准备。

如果 `Win64\dxgi.dll` 已被其他组件占用，启动器会显示 **E006**，不会覆盖或重命名它。按 WWMI-DX12 的要求，`dxgi.dll` 必须是 ReShade；先处理占用该文件的其他代理，再安装 ReShade。

## 功能

- 游戏目录检测：Kuro 启动器、注册表、XXMI 配置、Steam/Epic 库、常见目录、手动选择。
- WWMI 检测与版本读取（`Core\WWMI\WuWa-Model-Importer.ini`）。
- ReShade 检测：`dxgi.dll` 的 ProductName 与版本（≥ 6.8.0）。
- WWMI-DX12 部署：
  - GitHub release 下载；
  - SHA-256 校验；
  - zip 白名单解压（拒绝 `..`、绝对路径、符号链接）；
  - `wwmi_dx12.addon64` 放到 `ReShade.ini` 的 `AddonPath`；
  - `wwmi_dx12\` 运行时放到 `Win64`；
  - `wwmi_dx12.ini` 写入 `wwmi_dir`（UTF-16 LE）。
- `Engine.ini` 六个流送键；`UserEngine.ini` 一个骨骼 LOD 键；`Engine.ini` 启动时只读 60 秒。
- DX12 启动通过 `ShellExecuteW` 的 `runas` 触发 UAC（游戏 exe 的 manifest 是 `requireAdministrator`）。
- 备份/恢复：部署、写 ini、每次模式切换前自动备份；`prune` 不删除手工/预恢复备份。
- 代理：自动 / 手动 / WinINET 系统代理 / 直连。
- DX11 入口：`XXMI Launcher.exe -x WWMI -n`，自动同步 `resource_tier`，不改 `extra_libraries`/签名/`d3dx.ini`。
- 三模式切换：一次点击结束游戏/XXMI → 备份 → 安装 → 哈希校验 → 启动；失败自动回滚并清理新文件。
- DX12 Overtone：从 Timbre 的 payload 部署 `dxgi.dll`/`d3d12.dll`/`dxcompiler.dll`/`overtone.settings.json`，按 `-dx12 -d3d12 -krqlv=<档位>` 启动，并用 `overtone.log` 的 run 记录确认注入。
- ReShade 滤镜：启动前沿用/合并 `EffectSearchPaths`、`TextureSearchPaths`，写入选中预设；DX11/DX12/Overtone 三模式都接，Overtone 用 `dxgi.reshade.dll` 链式加载。
- RenoDX 1114：自动结束进程并重试一次。
- 日志与错误码。

## 运行

要求：Windows 10/11 x64、Python 3.12。

```powershell
cd F:\Projects\wuwa_launcher
python -m pip install -r requirements.txt
python run.py
```

也可以双击 `start.bat`。

CLI：

```powershell
python run.py --check
python run.py --deploy
python run.py --prepare                 # 冻结 DX11 基线 + 准备 DX12 资产
python run.py --status                  # 当前模式 / 哈希问题
python run.py --switch dx11             # 切换并启动 DX11（XXMI -n）
python run.py --switch dx12             # 切换并启动 DX12
python run.py --switch dx12 --no-launch # 只换文件，不启动
python run.py --launch                  # 按当前检测到的模式启动
python run.py --restore-baseline        # 恢复到当前可用的 DX11 状态
python run.py --deploy --zip .\wwmi-dx12.zip
python run.py --check --game-root "F:\Wuthering Waves\Wuthering Waves Game"
python run.py --check --wwmi-dir "F:\XXMI\WWMI"
```

## 测试

```powershell
python run_tests.py
```

覆盖：ini 编码/幂等写入、游戏/WWMI/ReShade 检测、zip 安全解压、Engine.ini 只读、启动参数、UAC 启动路径、备份恢复、模式资产/切换/回滚、XXMI `-x WWMI -n` 参数、RenoDX 1114 重试。

全自动真实游戏 E2E（脚本自行通过 UAC 提升；默认每轮 DX11 → DX12 → DX11，并最终恢复基线）：

```powershell
python tools\e2e_dual_mode.py --rounds 1
python tools\e2e_dual_mode.py --rounds 1 --frame-wait 60   # 额外观察 RenoDX SR create
python tools\e2e_dual_mode.py --skip-launch               # 只测文件切换/回滚，无需 UAC
```

报告写到 `%APPDATA%\WuWaDX12Launcher\logs\e2e-dual-mode-*.json`，过程日志写到仓库根目录 `e2e-dual-mode.log`。

## 构建

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

产物：`dist\WuWaDX12Launcher.exe`（Nuitka onefile，无控制台）。

## 本地数据

| 路径 | 用途 |
|---|---|
| `%APPDATA%\WuWaDX12Launcher\config.json` | 配置 |
| `%APPDATA%\WuWaDX12Launcher\backups\` | ini/add-on/切换前备份 |
| `%APPDATA%\WuWaDX12Launcher\modes\baseline\` | 冻结的 DX11 基线（含 XXMI 配置） |
| `%APPDATA%\WuWaDX12Launcher\modes\dx12\` | DX12 ReShade + wwmi_dx12 资产 |
| `%APPDATA%\WuWaDX12Launcher\cache\` | WWMI-DX12 下载缓存 |
| `%APPDATA%\WuWaDX12Launcher\logs\launcher.log` | 启动器日志（轮转 5 份） |
| `%APPDATA%\WuWaDX12Launcher\logs\startup.log` | 早期启动日志（便携版位于 `data\logs\startup.log`） |
| `...\logs\crash-*.txt` | 未捕获异常完整堆栈 |
| `...\logs\last-run.json` | 崩溃前最后到达的启动阶段 |
| `%APPDATA%\WuWaDX12Launcher\logs\e2e-dual-mode-*.json` | 自动化 E2E 报告 |

启动早期日志在 `Application()` 之前写入，失败时会自动回退到
`%APPDATA%`、`%LOCALAPPDATA%`、`%TEMP%\WuWaLauncher-logs`。
排查命令：

```text
WuWaLauncher-Standard.exe --logs       # 列出所有日志文件位置
WuWaLauncher-Standard.exe --diagnose   # 生成 WuWaDiagnostics-*.zip
```

诊断包会收集所有轮转日志、`startup.log`、崩溃记录、`last-run.json`、
解释器/依赖/tkinter/环境变量、系统与显卡探测、路径检查。
即使 `Application()` 初始化失败，`--diagnose` 仍会生成应急诊断包。

## 启动参数

```text
DX12          Wuthering Waves.exe -krqlv=<uhd|hd|sd> -dx12
DX12 Overtone Wuthering Waves.exe -dx12 -d3d12 -krqlv=<uhd|hd|sd>
```

附加参数里的 `-dx11`、`-dx12`、`-d3d11`、`-d3d12`、`-krqlv` 会被过滤，避免冲突。

## 常见问题（Overtone）

**E044：未找到 Overtone payload**
先运行一次 Timbre，Overtone 会把运行时落在 `%APPDATA%\Overtone\payload`；或用
`--overtone-payload` / 设置页指定目录。四个文件必须与 `core/overtone_mode.py` 的
SHA-256 一致；换新版 Overtone 时改 pin，或打开 `overtone_allow_drift`。

**overtone.log 没有 run 记录**
游戏进程已起但 Overtone 没注入：确认 `Win64\dxgi.dll` 与 `d3d12.dll` 都是 Overtone
（大小 36,439,040 / 39,424 字节），并确认启动参数带 `-dx12`。日志在
`%LOCALAPPDATA%\Overtone\wuwa\overtone.log`。

## 常见问题

**E006：dxgi.dll 不是 ReShade**
`Win64\dxgi.dll` 被其他组件占用。WWMI-DX12 要求 ReShade 作为 `dxgi.dll`。点击 ReShade 卡片上的 **“处理冲突”**：启动器会把 `Win64\dxgi.dll` 与 `Win64\d3d12.dll` 备份到 `%APPDATA%\WuWaDX12Launcher\backups`，然后移走这两个文件；之后安装 ReShade 6.8+ Full Add-on Support。启动器不会直接删除，备份可恢复。

**E005：未检测到 ReShade**
安装 ReShade 6.8.0+ 的 Full Add-on Support 版本到 `Win64`，选择 DirectX 10/11/12。

**E007：ReShade 版本过低**
升级到 6.8.0 或更高。

**E023 / WinError 740：启动需要管理员权限**
游戏 exe manifest 要求 `requireAdministrator`。启动器用 `ShellExecuteW` 的 `runas` 触发 UAC，点“是”即可；UAC 被禁用时右键 `start.bat` → 以管理员身份运行。

**怎么确认 Mod 加载成功**

1. 游戏内按 **Home** 打开 ReShade，找到 **`wwmi-dx12`** 面板；`Active mods` 大于 0 才算加载。
2. 看 `Win64\ReShade.log` 最近一次启动：
   - 成功：`Loading add-on from '...\wwmi_dx12.addon64' ...`，没有 `Skipped`。
   - 失败：`Skipped loading add-on ... because this build of ReShade has only limited add-on functionality`。
     说明当前是 ReShade 标准构建，不是 **Full Add-on Support** 构建；点 add-on 卡片上的 **“更换 Full”**，选择 Full Add-on Support 的代理 DLL。
3. 在 `wwmi_dx12.ini`（UTF-16 LE）里设 `debug=1`，重启游戏后会生成 `Win64\wwmi_dx12_addon.log`；也可在 add-on 窗口勾选 Debug log。
4. 新装/修改 Mod 后按 **F10** 重载。

启动器现在会读取 `ReShade.log`：如果日志显示 limited add-on，会报 **E015** 并在 Add-on 卡片显示“ReShade 构建跳过 wwmi_dx12.addon64”。

**游戏内没有 Mod**
确认游戏以 DX12 启动，ReShade Home 中能看到 `wwmi-dx12` 面板；确认 add-on 已部署，`wwmi_dx12.ini` 的 `wwmi_dir` 指向正确 WWMI 目录。

**Engine.ini 一直只读**
设置 → 维护 → “清除 Engine.ini 只读”。

**DX11 启动时 RenoDX 报 1114**
RenoDX 的 `DllMain` 在游戏尚未初始化 DLSS 时可能返回 1114。启动器会自动结束进程并重试一次；连续失败时先手动用 XXMI 启动一次并进入游戏，再回来点 DX11，或检查 `F:\XXMI\WWMI\reshade\renodx-*.addon64` 是否完整。

**切回 DX11 后想恢复到我原来的状态**
点击“恢复 DX11 基线”或运行 `python run.py --restore-baseline`。基线包含旧 `dxgi.dll`/`d3d12.dll`、`Engine.ini`/`UserEngine.ini`、`XXMI Launcher Config.json`（额外库与签名原样）、`d3dx.ini`、`d3dx_user.ini`；恢复后可直接打开 XXMI 正常启动。

## 许可证

GPL-3.0。上游项目与许可证见 `THIRD-PARTY-NOTICES.md`。
