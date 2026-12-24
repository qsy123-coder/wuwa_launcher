# 鸣潮 DX11 / DX12 三模式启动器 v0.5.18

发布日期：2026-12-24

本版把内置的 Overtone 运行时与 Timbre 同步到官方最新 **26.1223.0**，并包含
0.5.17 后续构建（20261208 / 20261208b / 20261209 / 20261219 / 20261219b）的全部
改动。

## 一、Overtone / Timbre 升级到 26.1223.0

官方 26.1223.0（2026-12-23 发布，提交 `b081526591`）的改动集中在绘制与导入
性能：单次 dump 能收取分件绘制的整名角色（如 Waybreaker）、更多 Mod 使用
自己的贴图与特效、长会话不再周期性卡几毫秒、导入大菜单 Mod 更省内存、修复
一批闪烁/描边/光线追踪下模组异常等。

启动器侧同步：

- **运行时五个文件换成官方 26.1223.0 原始字节**（与官方 Timbre 在该机
  `deploy_runtime` 对 WuWa 的部署结果逐一核对过）：

  | payload | 落盘名 | SHA-256（前 16 位） | 大小 |
  |---|---|---|---|
  | `overtone-dxgi.dll` | `dxgi.dll` | `bff04947e71806bc` | 69,810,176 |
  | `overtone-d3d12.dll` | `d3d12.dll` | `12b698cc5abd255a` | 40,448 |
  | `overtone-start.dll` | `version.dll` | `47929ecd624c5f7f` | 15,872 |
  | `dxcompiler.dll` | `dxcompiler.dll` | `9a5100511e127c6a` | 28,079,968 |
  | `overtone.settings.json` | `overtone.settings.json` | `0af6bf9164aa57b0` | 81,969 |

  新增的 `overtone-start.dll` 落成 `version.dll`，是 WuWa profile
  `loads_at_start` 指定的启动桩（客户端最早加载的 DLL 之一，提前拉起宿主）。
  官方 payload 里的 `overtone-d3d12-runtime.dll` 与 `overtone-elevated.exe`
  在 WuWa 部署中不使用，因此不随包部署。切回 DX11 / DX12 时会一并清掉
  `version.dll`（仅当它是 Overtone 的启动桩）。

- **不再需要汉化补丁**：26.1223.0 官方 `overtone.settings.json` 已内置
  `translations`（de/es/fr/ja/ko/uk/zh-CN 各 125 条），宿主 `overtone-dxgi.dll`
  也带 `Language` 查表；启动器仍按系统界面语言写
  `[Overtone] Language=zh-CN`，中文界面直接生效。26.1212.1 的衣柜简中 zip 不再
  使用；`overtone_汉化\` 里的旧 zip 不影响构建。
- **描述契约升到 format 97 / export 35 / derive 496**：官方 Timbre 26.1223.0
  读写的 `.overtone/library.toml` 为 `description = 97`、`export = 35`、
  `import = 24`、`facts = 35`、`derive = 496`、`model = 11` 等。实测旧库里
  `format = 82` 的 Mod 会被 Timbre 26.1223.0 直接 carry 成 `format = 97`，
  `import.toml` 写 `version = 20 / derive = 496`。启动器侧
  `MIN_DESCRIPTION_FORMAT` 63/82 → 97，库标记表 `description: 97`、
  `derive: 496`；旧于 97 或新于 97 的描述都会在下次启动交给内置 Timbre 重写，
  更新版本留下的文件先改名为 `*.newer-*.bak`、库标记自动降回本版本可读值。
- **内置 Timbre 换成 26.1223.0**（`F:\Timbre`，updater 仍按旧规则锁死；
  `F:\Timbre` 的 26.1212.1 备份在 `data\backups\timbre-2612121`）。
- **`timbre_guard` 内存补丁偏移按 26.1223.0 重新定位**：
  扫描入口 `0xE4FB1C → 0xD08432`、结果点 `0xE4FCA4 → 0xD085BA`、
  游戏内闸门 `0x1F3252F → 0x1E84750`；Frida 脚本偏移同步。
  `_has_scan_helper` / `_has_gate_call` 对 26.1223.0 的 `timbre.exe` 均为 True。

## 二、0.5.17 后续构建已包含、本版一并发布

- **`Client.log` 乱码解码**：Kuro 把日志做了字节混淆（`P ^ 0xA5`，奇数再
  `^ 0x4A`）。诊断包现在自动解码 `Client.log` / `Client-backup*.log` 并附
  `mode_status.tiers`，不再是一堆乱码。
- **图集缺失崩溃自愈**：启动后 2 分钟内若解码日志出现
  `EXCEPTION_ACCESS_VIOLATION` + `未能正确找到AtlasTexture` /
  `__LoadPrefabWithAsset_Internal`，自动改用 SD 重试一次并写日志。
  官方 WuWa profile 写明 SD 是基础包、所有安装都有（不存在
  `Client\Content\SD` 目录），所以 SD 现在始终是有效回退档位。
- **`-krqlv` 始终传递**：缺它时 3.8.x 的 Kuro 封装会把客户端挂在引擎初始化前
  （`Client.log` 0 字节、0 DXGI factories、约 60 秒后被关）。「实验：跟随游戏
  档位」默认关闭，仅排查用。
- **简易界面补画质档位**：便携包默认的简易窗口增加 UHD/HD/SD 选择与检测提示；
  手选档位会写入 `resource_tier_user_set`，不再被自动检测覆盖。
- Overtone 26.1212.1 衣柜简中版的导入兼容修复（描述格式 82 / 443 一代），
  现已升级为上述 26.1223.0。
- **恢复被旧版移开的描述**：0.5.17（26.1212.1）会把较新格式的描述改名成
  `overtone.mod.toml.newer-*.bak`。没有 `.ini`、只靠 `overtone.mod.toml`
  识别的原生模型 Mod（如 `安娜-诗韵，黑白切换`，format 92）因此对 Timbre
  完全“不可见”（describe 返回 0，intake 不计入 drop）。0.5.18 在自动导入、
  影子导入和后台桥接前会先把**当前运行时可读**的 `.bak`（format ≤ 97）恢复成
  `overtone.mod.toml`，再由 Timbre 26.1223.0 carry 成 97 / export 35。

## 三、验证

- 383 个单元测试通过（`py -3.12 run_tests.py`）。
- 隔离实测 Timbre 26.1223.0：真实 Mod（原 `format = 82` + 旧 `.overtone`）在
  影子库中被 carry 成 `format = 97`、`import.toml` 写 `version = 20 / derive = 496`，
  写回成功 `1 described`，无错误；生成的 `library.toml` 与官方索引契约一致。
- 隔离实测官方 Timbre 26.1223.0 `deploy_runtime`（WuWa profile）：只部署
  `dxgi.dll`、`d3d12.dll`、`version.dll`、`dxcompiler.dll`、
  `overtone.settings.json` 五个文件，哈希与上表一致。
- 手动检查点：
  1. 用本包启动 Overtone：首次导入会把库里所有 82 描述重写成 97（视 Mod 数量
     和大小需几十秒到几分钟，已描述的会快速 carry）；
  2. `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 首行
     `=== run started ... by overtone 26.1223.0 ... ===`；
  3. 游戏内 Overlay 为中文；
  4. `Win64` 下出现 `version.dll`（15,872 字节）且哈希为 `47929ecd…`。

## 四、注意

- 升级后首次启动 Overtone 会由 Timbre 26.1223.0 把整个库从 82 描述 carry 到 97；
  期间不要同时开多个 Timbre 窗口。旧描述备份在 Mod 目录的 `*.newer-*.bak`
  或 `.overtone/backups/` 里。
- 26.1223.0 官方 zh-CN 翻译表对少数新增词条（如“混搭/拾取”个别文案）尚未
  覆盖，这些标签会回落英文；等官方后续版本补全即可。
- 若之前用官方 Timbre 部署过旧版，本包第一次切换 Overtone 时会覆盖成
  26.1223.0 的五个文件；`%APPDATA%\WuWaDX12Launcher\backups` 里保留切换前备份。
