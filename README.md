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

- 不需要安装 Python / XXMI / ReShade；`payload` 内置核心和 ReShade。
  默认 **Overtone 模式只为 DLSS5 链入 ReShade（`dxgi.reshade.dll`），不加载滤镜预设**；DX11 / DX12 的 ReShade 保持原样。
- 已有 `F:\XXMI` 的用户自动复用现有 XXMI；没有的用户从 `payload` 释放到 `data\XXMI`。
- 首次在 `data\XXMI\Resources\Security` 生成 ECDSA P-384 密钥，签名 `extra_libraries`，不把私钥打进 payload。
- 默认 DX11；RenoDX 1114 自动结束进程重试一次。
- 内置 RenoDX DLSS5 v7.5 中文插件（单插件）；首次准备/一键修复会备份并清理游戏 `Win64` 与 `WWMI\reshade` 里旧的 ReShade/DLSS5 冲突文件。
- DLSS5 神经渲染运行时按显卡自动选择：RTX 20/30、40、50 各用专用版；启动失败会先切内置 XXMI 再试，仍失败才落通用版；识别不到显卡时用通用版。
- `[RenoDX.DLSS5]` 新装默认 `NRPasses=1`、`NRResolutionScale=0.6`、`NRLookMode=0`、`NRLookStabilize=0`；每次 DX11 启动前强制 `NRPasses<=1`、`NRResolutionScale<=0.6`、`NRLookStabilize=0`，避免多层/全分辨率触发 D3D11 bridge lost，以及 NR 时域稳定化引起的画面闪烁。
- Mod 放在所选 WWMI 的 `Mods` 里；启动器会先自动检测已安装的 XXMI/WWMI 并直接使用里面的 Mod（不再复制）。检测不到时在「高级设置 → WWMI 目录」手动选择；内置 `data\XXMI` 只作兜底，不带你原来的 Mod。
- 「Mod 管理」窗口：一个开关同时改文件夹 `DISABLED_` 前缀和 Overtone 的 `overtone.profile.toml`；JASM / XXMI 改完文件夹后点「从文件夹同步」即可让 Overtone 生效。
- 第一次切到 Overtone 会自动建立 `%APPDATA%\Overtone\settings.ini` 和库里的
  `overtone.profile.toml`，把 Overtone 指到 JASM（优先）或当前 WWMI 的 `Mods`；
  启动状态会显示“库 N 个 Mod / M 个已描述”。新版自带 Timbre，新 Mod 会自动导入。
- 手动选择只含 WWMI 的 XXMI（缺 `WWMI\reshade\d3d12.dll`、`d3d11.dll` 或 `XXMI Launcher.exe`）时，纯英文路径会从内置 XXMI 自动补齐缺失文件，不覆盖已有文件；路径含中文或补不齐时自动改用内置 XXMI（3DMigoto 在非 ASCII 路径下会在游戏首帧退出）。
- 不完整的已有 XXMI（缺 `WWMI\reshade\d3d12.dll` 或 `Core\WWMI`）在自动扫描时会被跳过，先用内置 XXMI 兜底，并提示到「高级设置」选择该 WWMI 目录；选中后只补齐缺失的运行时文件，Mod 原地使用。
- 切回 DX11 时自动清理游戏目录里残留的 DX12 ReShade `dxgi.dll`，避免 `E032` 注入冲突。
- `data\` 保存配置/备份/日志，可整体备份；删除后重新准备。
- **一键回退**（简洁/高级界面或 `--rollback`）：把游戏与 XXMI 还原到第一次打开启动器之前的文件状态。第一次准备时自动快照到 `data\rollback\first-run`，回退前把当前状态备份到 `data\backups\before-rollback-*`；Mod 内容与游戏存档不动。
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
| DX12 Overtone | `Wuthering Waves.exe`（UAC 提升；可改为直启客户端） | `-dx12 -d3d12 -krqlv=<uhd\|hd\|sd>` | Overtone `dxgi.dll` + `d3d12.dll` + `version.dll` + `dxcompiler.dll`；可选 `dxgi.reshade.dll` + `dlss5-nr.addon64` + `nvngx_dlssnr.dll`（DLSS5 NR） |

DX11 不自行调用 `3dmloader.Inject`：XXMI 已经处理注入时机和 `extra_libraries`，重复注入会触发 1114。启动器只调用 XXMI 自带的 `-n/--nogui` 与 `-x WWMI`。

### DX12 Overtone DLSS5 NR

第二个启动方式（DX12 Overtone）可通过 Overtone 的 `<base>.reshade.dll` 链式约定加载
ReShade 6.8+ Add-on，并运行 Lecram **DLSS5 NR v11**（build v15.6.67，DLSS 310.9.16）：

- 由启动器部署到游戏 `Win64`：`dxgi.reshade.dll`、`ReShade.ini`（只含
  `AddonPath=.`，不启用滤镜预设）、`dlss5-nr.addon64`、`dlss5-nr.build.json`、
  `nvngx_dlssnr.dll`（RTX 50 用 50 系运行时；RTX 20/30/40 用 20-30-40 系运行时 +
  `renodx-mfgunlock.addon64` 6 倍帧生成）。
- 配置项：`overtone_dlss5_enabled`（默认 true）、`overtone_dlss5_generation`
  （`auto|20-30-40|50|off`）、`overtone_mfg_unlock`（默认 true）。非 RTX / 识别不到
  显卡时自动跳过 DLSS5 文件，Overtone 仍可正常启动。
- 切到 DX11 / DX12 时这些文件全部移除，不会出现两个 NR add-on 或 ReShade 冲突；
  每次启动/切换 Overtone 前只补缺不覆盖，`ReShade.ini` 中 DLSS5 自己的设置会保留。

### DX12 Overtone 专用便携包

`build_overtone_only.ps1` 生成只含 Overtone 的 `WuWaLauncher-Overtone-*.zip`：
payload 只有 `overtone` + `timbre`，界面只保留 Overtone 入口，库固定为
`data\XXMI\WWMI\Mods`。标记文件 `payload\overtone-only.json` 让启动器跳过
XXMI 检测与 DX11/DX12 资产准备。

### 第三种启动方式：DX12 Overtone（对照 Timbre）

> 0.6.0 起 Overtone 模式默认是 **Timbre 26.1224.0 原生后端的壳子**：隐藏启动
> `payload	imbre`，通过本机 WebView2 IPC 调 `deploy_runtime` / `play_game` /
> `play_tiers` / `keep_play_tier` / `describe_library` / `rescan` / `set_mod_states` /
> `look_at_releases` / `install_update` 等原生命令；Mod 管理也在本启动器内完成，
> 上游更新自动检查、手动点「更新」按钮走 Timbre 自己的更新包，不接在线模组库。
> 以下旧实现说明保留给 `overtone_native_backend=false` 回退路径。

`--switch overtone` 复刻 Timbre 26.1224.0 的 `overtone-launch`：

1. 把 payload 拷进 `Client\Binaries\Win64`，五个文件与 **Overtone 26.1224.0**
   官方 `deploy_runtime` 在 WuWa 配置下部署的字节完全一致（自带中文，不需要汉化补丁）：

   | payload | 落盘名 | 作用 |
   |---|---|---|
   | `overtone-dxgi.dll` | `dxgi.dll` | DXGI/D3D12 Present 宿主（26.1224.0） |
   | `overtone-d3d12.dll` | `d3d12.dll` | `D3D12CreateDevice` 桩，转给宿主 |
   | `overtone-start.dll` | `version.dll` | 启动桩：客户端最早加载的 DLL 之一，提前拉起宿主 |
   | `dxcompiler.dll` | `dxcompiler.dll` | DXC v1.9.2607（固定版本） |
   | `overtone.settings.json` | `overtone.settings.json` | 版本 3 设置表（含 `translations.zh-CN` 125 条） |

   26.1224.0 官方包自带 zh-CN 翻译表和宿主语言查表（`overtone-dxgi.dll`），由
   `%APPDATA%\Overtone\settings.ini` 的 `[Overtone] Language=` 选择
   （`en`/`zh-CN`/`ko`/`ja`/`de`/`fr`/`es`，缺省英文）。启动器按 Windows
   界面语言写入该键（中文系统 `zh-CN`），已有文件只补空值、不覆盖用户选择。
   官方 payload 里还有 `overtone-d3d12-runtime.dll` 和 `overtone-elevated.exe`，
   WuWa 部署不使用它们（前者是别的游戏的 d3d12 宿主变体，后者是 Timbre 的提权助手）。

2. 启动 Kuro 薄封装 `Wuthering Waves.exe`，参数 `-dx12 -d3d12 -krqlv=<档位>`。
   档位按 `Client\Content\HD` → `UHD` → `sd` 的顺序自动判断。
   `-krqlv` 不能省：3.8.x 实测缺少它时封装会把客户端挂在引擎初始化前
   （`Client.log` 0 字节、0 DXGI factories、60 秒后进程被关）；界面上的
   「实验：跟随游戏档位」默认关闭。
   启动后 2 分钟内若日志出现「图集缺失 + EXCEPTION_ACCESS_VIOLATION」，
   自动换到 SD 重试一次（SD 没有 HD 覆盖包，不会重挂载可选资源）。官方
   profile 说明 SD 是基础包、所有安装都有，即使没有 `Client\Content\SD`
   目录也总是可用。可用 `--no-tier-fallback` 关闭。
3. 以 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 的
   `=== run started ... by overtone <版本> in Wuthering Waves, process <PID> ===`
   作为注入成功判据。

payload 来源按顺序：设置里的 `overtone_payload` → 便携包 `payload\overtone` →
`%APPDATA%\Overtone\payload`（Timbre 自己缓存的目录）。五个文件按 SHA-256 固定，
版本更新时在 `core/overtone_mode.py` 里改 pin，或打开 `overtone_allow_drift`。

构建 payload 时 `tools/build_payload.py` 会从 `%APPDATA%\Overtone\payload`（或
`--overtone-payload`）取这五个文件并在结束时按 pin 校验，版本/哈希对不上直接失败。
只有 `overtone_汉化\` 里存在与锁定版本同名的 `*简中*<版本>*.zip` 时才会套用旧式
汉化补丁（26.1224.0 官方已自带中文，没有也不需要汉化 zip）。

干净机器第一次切到 Overtone 时，启动器会自动写 `%APPDATA%\Overtone\settings.ini`
（`[Game.wuwa] Library=<库>`、`Install=<游戏目录>`、`Organize=1`）并在库里建空
profile；不会覆盖 Timbre 已经配置好的有效库。

库目录的选择：如果机器上装了 JASM，优先用
`%LOCALAPPDATA%\JASM\ApplicationData_WuWa\LocalSettings.json` 里的
`ModManagerOptions.ModsFolderPath`（通常 `C:\XXMI\WWMI\Mods`），而不是启动器
高级设置里默认的便携 `data\XXMI\WWMI\Mods`。bootstrap 只把旧目录一次性复制进
便携库；JASM 之后的新装/启停都在它自己的目录里，所以 Overtone 必须直接看那里。
启动器和启动 Overtone 前都会做这个切换。只改高级设置里的 WWMI 路径不会重写
Overtone 的 `Library`；需要这一版启动器执行同步。库切换后要**重进游戏**（Overtone
只在启动时读 `settings.ini`），或在 Home 点 Read the library again。

Overtone 只画 Timbre **描述过**的 Mod（`overtone.mod.toml`）。0.4.2 起便携包
自带 `payload\timbre`，启动 Overtone 前会自动发现未描述的新 Mod 并运行 Timbre
intake（首次 10–60 秒），不需要另装 Timbre 或设置路径；状态栏会显示进度和导入
结果。Timbre 跳过的前置/UI 文件夹会记在 `data\overtone-intake.json`，之后不会
每次启动都等。设置 → 路径里的“启动 Overtone 时自动导入新 Mod”默认开启；也可
用「Mod 管理 → Timbre 导入」手动执行。新 Mod 入库后，在 Overtone Home 点
**Read the library again**，或重进游戏。

自动导入全程不弹 Timbre 窗口：`core/timbre_window.py` 用 WinEvent
`EVENT_OBJECT_CREATE/SHOW` 钩子 + 50 ms 兜底轮询，在窗口创建/显示的回调里立刻
隐藏，并覆盖子进程与自我重启副本；三条启动路径（启动前导入、影子导入、游戏内
Frida 守卫）都已接入。

Timbre 与 Overtone 必须同一代：`overtone.mod.toml` 的 `format` 就是描述契约，
26.1224.0 运行时读 `format 98 / export 35`（库标记 `derive 506`），旧版 Timbre 写的
是 `format 43 / 63 / 66 / 82`，混用会报“描述比本版本旧/新，打开 Timbre 更新”。
便携包已自带 **Timbre 26.1224.0**；启动器把 `format` 不是 98 的描述（旧版
43/63/66/82，或更新版本写的 > 98）也算作“未描述”，下次启动会把更新版本写的文件
改名成 `*.newer-*.bak`、降回库标记，再让自带 Timbre 重写成 98——实测
Timbre 26.1224.0 会把旧库里的 82 描述直接 carry 成 98、`import.toml` derive 506，
不需要手动删 `overtone.mod.toml`。

### 跟随官方 Overtone/Timbre（可选）

默认仍是钉死的 26.1224.0 版（自带中文界面、Frida 游戏内热导入可用）。如果你想
跟着官方版本走，在「高级设置 → 路径」勾选 **跟随官方 Overtone/Timbre**（或命令行
加 `--overtone-official`）：

- 五个文件不再从便携包取，而是每次启动从 `%APPDATA%\Overtone\payload` 重新暂存，
  Timbre 自更新到哪一代，启动器就部署哪一代；不校验固定 SHA-256；
- 描述格式不再判断 98，任何已存在的 `overtone.mod.toml` 都视为已描述；不移动
  新版文件、不修改 `.overtone\library.toml`；
- 启动器不再自动运行 Timbre（官方 Timbre 自己负责 intake/升级），游戏运行中的
  影子导入和 Frida 护栏也停用，只保留 profile 热同步；手动「Timbre 导入」需要把
  `data\config.json` 的 `timbre_exe` 指向官方 `timbre.exe`（带自更新），指向
  便携包自带的 26.1224.0 会被拒绝；
- 官方 26.1224.0 的 `overtone.settings.json` 已带 `translations.zh-CN`，宿主也带
  `Language`/`Names` 查表，中文系统仍会自动写 `Language=zh-CN`（实测以进游戏为准）。

代价：游戏运行中安装的新 Mod 要等重启后由官方 Timbre 导入；如果官方某版改了
描述格式而启动器仍是旧内核，自动导入/统计会以官方 Timbre 为准。切回默认模式时
取消勾选即可，下一次启动会重新部署 26.1224.0 并自动修复更新版本的描述。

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

切回 DX11/DX12 时会自动移除 Overtone 的五个文件（含 `version.dll` 启动桩）；切走前的文件都在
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
  `overtone.mod.toml` 描述。便携包自带 Timbre：启动 Overtone 前检测到新的未描述
  Mod 会自动启动 Timbre、等待 `intake ... took` 完成并重新统计；也可点「Mod 管理
  → Timbre 导入」手动执行。之后在 Overtone Home 点 **Read the library again**，
  或重进游戏。RabbitFX / 隐藏 UID 这类没有可描述网格的前置会被标
  `nothing describes it`，Overtone 不列，两边 Mod 数量不会相等；这类文件夹在首次
  尝试后会记入 `overtone-intake.json`，不会反复启动 Timbre；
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

### 按键菜单：直接用 Overtone 原生 Home 覆盖层

Overtone 的 Home 覆盖层自带每个 Mod 的 controls 面板，游戏内 D3D12 绘制，
点击到生效约 1 帧（60fps ≈ 17ms）：

1. 游戏内按 **Home** 打开 Overtone 覆盖层；
2. 进 **Wardrobe**（Ctrl+1），Q/E 切角色或搜索 Mod；
3. 选中/穿上 Mod，按 **→**（或点 **Show its controls**）；
4. 面板列出 `switch` / `slider` / `look` 行，点击、Enter、←/→ 直接改；
   `Next key` / `Back key` 改绑定，`Key:` 显示当前键；
5. 不在场的角色/部件显示 `not on screen` / `only with …` 并禁用。

**F7 保持为 Overtone 的 Close-up fade（近距虚化）**：启动器不再占用 F7，也不再改
`%APPDATA%\Overtone\settings.ini` 的 `FadeKey`。主界面的「Overtone 菜单」按钮只弹
出上面的操作提示，不发送按键、不需要管理员。

旧的外部 F7 置顶窗口保留为可选：配置项 `overtone_key_menu` 设为 `true` 才启用
（默认 `false`）。启用时它会用轮询兜底，并可能与 JASM 浮窗/Overtone 抢 F7，
日常使用直接用 Home 面板即可。

JASM 的 F7 菜单仍是 3DMigoto 产物，只在 DX11 下可用；Overtone 下用 Home。

### ReShade 滤镜（DX11 / DX12）

ReShade 随 payload 内置，用于 DX11 / DX12；**Overtone 模式只把 ReShade 作为 DLSS5 NR add-on 宿主链式加载（`dxgi.reshade.dll`），不加载滤镜预设**。

| 模式 | ReShade |
|---|---|
| DX11 | XXMI 的 `WWMI\reshade\d3d12.dll`，配置 `WWMI\reshade\ReShade.ini` |
| DX12 | `Win64\dxgi.dll`，配置 `Win64\ReShade.ini` |
| DX12 Overtone | 仅 DLSS5：`Win64\dxgi.reshade.dll` + `Win64\ReShade.ini`（`AddonPath=.`），不写滤镜预设；关闭 DLSS5 时移除 |

- 设置页「滤镜」的启用开关、预设、额外 Shaders/预设目录只作用于 DX11/DX12；
  Overtone 的两个链式选项已经灰掉。
- 之前 Overtone 链式 ReShade 的轻量预设逻辑保留在代码里但不再启用；
  `--no-reshade-chain` / `--no-reshade-light` 现在只是兼容旧脚本的空操作。
- `--reshade` / `--preset` / `--filters` / `--no-reshade` 仍按原样作用于 DX11/DX12。

```powershell
wuwa-dx12-launcher --reshade --preset "3 best柔和版"     # 按名字找预设
wuwa-dx12-launcher --preset "F:\...\预设\HDR+.ini"       # 按路径
wuwa-dx12-launcher --filters                             # 看当前预设列表
wuwa-dx12-launcher --no-reshade                          # DX11/DX12 启动时不动滤镜配置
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
- DX12 Overtone：从 Timbre 的 payload 部署 `dxgi.dll`/`d3d12.dll`/`dxcompiler.dll`/`overtone.settings.json`，按 `-dx12 -d3d12 -krqlv=<档位>` 启动，并用 `overtone.log` 的 run 记录确认注入；图集缺失型崩溃会在 2 分钟内自动换到 SD 重试（仅当已安装 SD 包）。
- ReShade 滤镜：DX11/DX12 共用；Overtone 不加载 ReShade。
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

Overtone 始终传 `-krqlv`。`--follow-game-tier`（对应
`overtone_follow_game_tier`）是实验开关，实测会让封装卡在启动前，默认关闭。
启动后 2 分钟内检测到 UI 图集缺失导致的 `EXCEPTION_ACCESS_VIOLATION`
时会自动换到 SD 重试一次，`--no-tier-fallback` 关闭。

附加参数里的 `-dx11`、`-dx12`、`-d3d11`、`-d3d12`、`-krqlv` 会被过滤，避免冲突。

## 常见问题（Overtone）

**E044：未找到 Overtone payload**
先运行一次 Timbre，Overtone 会把运行时落在 `%APPDATA%\Overtone\payload`；或用
`--overtone-payload` / 设置页指定目录。五个文件必须与 `core/overtone_mode.py` 的
SHA-256 一致；换新版 Overtone 时改 pin，或打开 `overtone_allow_drift`。

**overtone.log 没有 run 记录**
游戏进程已起但 Overtone 没注入：确认 `Win64\dxgi.dll`、`d3d12.dll`、`version.dll`
都是 Overtone 26.1224.0（大小 70,338,048 / 40,448 / 15,872 字节），并确认启动参数带 `-dx12`。日志在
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
