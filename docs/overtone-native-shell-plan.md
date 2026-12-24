# Overtone 启动模式重构计划：Timbre 原生能力的壳子

- 状态：计划稿（待评审后实施）
- 日期：2026-12-24
- 适用：0.5.18 之后（当前内置 Timbre / Overtone **26.1223.0**）
- 分支：`feat/overtone-native-shell`

## 1. 目标与边界

把本启动器的「DX12 Overtone」模式从"Python 复刻 Timbre"改为**原生 Timbre 的壳子**：

- 启动器只负责：自有 UI（SimpleWindow / MainWindow）、进程与窗口隐藏、把用户操作
  转成 Timbre 原生 IPC 命令、展示原生命令返回的结果。
- **不再重写** Timbre / Overtone 的原生能力：运行时部署、档位选择、游戏启动、Mod
  描述（intake）、库扫描、Mod 开关、收藏/分组、预设、诊断、清理、升级等全部调用
  Timbre 26.1223.0 自带的 Rust 后端命令，照搬其行为与数据格式。
- 用户机器上不需要安装官方 Timbre，也看不到 Timbre 界面/托盘图标；内置
  `payload\timbre\timbre.exe` 在后台隐藏运行，仅 loopback 通信。用户只使用本启动器
  与游戏，形成路径依赖。
- **Mod 管理同样完全在本启动器里完成**：Mod 列表、搜索/筛选、详情、导入/重扫、
  启用/停用、选项开关、分组、预设、角色/服装/体型/表情等管理操作全部由本启动器的
  窗口承载，底层调用 Timbre 原生命令。Timbre 自身的前端窗口/托盘/菜单永不向用户
  暴露，也不引导用户去安装或打开官方 Timbre。
- 升级方式 = 整体替换 `payload\timbre` + `payload\overtone` + 版本索引，不再逐版
  改 Python 常量或二进制偏移。

不在本计划内：DX11 / DX12（ReShade）两条链路保持现状；Overtone 运行时本体与
Timbre 本体不做任何魔改（仅保留现有的 updater 锁，见 3.4）。

## 2. 现状与为什么必须重构

当前 Overtone 模式约 5000+ 行 Python 在复刻 Timbre，已经多次因"跑在 Timbre 后面"
出事故：

| 模块 | 行数 | 现在在做什么（应交给原生） |
|---|---:|---|
| `core/overtone_mode.py` | ~1500 | 五件套 SHA-256 pin、部署校验、`-krqlv` 拼接、档位探测、崩溃回退、settings.ini、语言、FadeKey、旧版 payload 发现 |
| `core/overtone_mods.py` | ~1950 | 自己解析/重写 `overtone.profile.toml`、Mod 扫描、format 97/derive 496 常量、库标记升降、隔离新描述、恢复 `.bak` |
| `core/overtone_import.py` | ~800 | 自动 intake、启动/等待 Timbre、日志解析、状态记录 |
| `core/overtone_shadow.py` | ~630 | 影子库（硬链接暂存 + 隔离 APPDATA + 写回）绕开游戏运行检查 |
| `core/overtone_bridge.py` | ~1040 | 文件快照监视、热同步 profile、后台导入 worker、进程互斥 |
| `core/overtone_vault.py` | ~290 | 描述文件备份与恢复（防 JASM 重解压清空） |
| `core/timbre_guard.py` | ~1360 | 按 Timbre 版本硬编码 RVA/字节签名的 Frida/内存补丁（26.1130、26.1212、26.1223 每版重定位） |
| `core/timbre_cdp.py` | ~300 | 目前只调用一个命令 `describe_library` |

已经发生过的问题（都源于这层复刻）：

1. **描述格式每代漂移**：63/361 → 82/443 → 97/496 三次版本配对事故；0.5.17 把
   format 92 的原生 GLB Mod 描述误隔离成 `.newer-*.bak`，导致无 `.ini` 的 Mod 对
   Timbre 完全不可见（`describe 0`、`intake took 4 drops`），只能手工恢复。
2. **启动语义漂移**：自己拼 `-dx12 -d3d12 -krqlv=<tier>`。漏 `-krqlv` 时 3.8.x 的
   Kuro 封装会卡死在引擎初始化前；强行指定 HD/UHD 又可能触发图集缺失崩溃。原生
   Timbre 用 `play_tiers` / `keep_play_tier` / `play_game` 管理这一整套逻辑。
3. **Mod 开关/profile 语义漂移**：JASM 的 `DISABLED_` 前缀、Overtone profile、
   原生 GLB Mod、loader 接管等逻辑原生 Timbre 已有统一实现，启动器自己同步经常
   对不上（`loader: 11 mod(s) are left as shipped because the loader in F:\XXMI\WWMI reads the library`）。
4. **Timbre 升级成本**：`timbre_guard` 每次都要重新找扫描入口/结果点/闸门三个
   RVA 以及 Frida 偏移，升级风险高。
5. **无法跟随官方新功能**：Timbre 26.1223.0 已有 200+ 个 IPC 能力（角色库、服装、
   表情、混搭、体型、预设、诊断、导入队列、Blender、站点更新等），Python 侧只
   覆盖了很小一部分。

## 3. 已探明的原生能力（Timbre 26.1223.0，实测）

### 3.1 通信机制（已跑通）

Timbre 是 Tauri 2 应用，前端是 WebView2；后端命令通过
`window.__TAURI_INTERNALS__.invoke(command, args, {headers: {'timbre-game': 'wuwa'}})` 调用。

启动方式（现有 `timbre_guard._run_frida` / `timbre_cdp.py` 已验证）：

```text
timbre.exe
  环境变量 WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=<free_port>"
  loopback 127.0.0.1:<port>  /json  →  webSocketDebuggerUrl
  CDP Runtime.evaluate(awaitPromise=true) 执行上面的 invoke
```

- 通信只走回环，不需要开通任何外部端口。
- 窗口用现有 `core/timbre_window.py`（WinEvent 钩子）在创建/显示瞬间隐藏；
  启动器退出时结束隐藏 Timbre。
- 成功/失败 envelope：成功直接返回命令值；失败抛
  `{"id":"e1","kind":"Failed"|"Refused", "message":"...", "retry_in_ms":...}`；
  缺参数抛 serde 错误，如
  `"invalid args \`tier\` for command \`keep_play_tier\`: command keep_play_tier missing required key tier"`。

### 3.2 核心命令契约（隔离环境实测，26.1223.0）

| 命令 | 参数 | 返回（实测） | 用途 |
|---|---|---|---|
| `deploy_runtime` | 无 | `[{id:"cleanup"/"library"/"dxcompiler.dll"/"overtone.settings.json"/"d3d12"/"native"/"start"/"console", label, did:"Wrote"\|"Held"}]` | **部署 Overtone 运行时**。实测写入 `dxgi.dll`、`d3d12.dll`、`version.dll`、`dxcompiler.dll`、`overtone.settings.json` 五个文件 |
| `deploy_runtime_elevated` | 待探 | — | 提权部署（走 `overtone-elevated.exe`） |
| `remove_runtime` | 无 | `[]`（无部署时） | 移除 Overtone 部署的运行时文件 |
| `clean_runtime_files` | 无 | `[{kind, files, bytes, rotated_at, newest, most, keys}]` | 清理/统计 Overtone 运行日志、dump、shader 缓存等 |
| `runtime_standing` | 无 | `{install, deployed, stale, running, guarded}` | **运行时部署/运行状态**，替代现 `verify()/status()` |
| `runtime_settings` | 无 | `{schema, values, standing}` | Overtone 运行时设置表 |
| `runtime_diagnostics` | 无 | `{started, build, health, headline, counters, measures, course, trends[]}` | 运行时诊断/性能 |
| `runtime_wanted` | 无 | `{names:[{name,url}], sources:"...payload.ini"}` | 缺少的 payload 文件与来源 |
| `runtime_loaded` | 无 | `null` / 待探 | 运行中加载信息 |
| `runtime_held` | 无 | `[{kind, files, bytes, rotated_at, newest, most, keys}]` | 占用/轮转文件统计 |
| `runtime_launcher` | 无 | `{start_client_directly, launch_arguments, keys_held, addon}` | 原生启动设置；`keep_play_tier` 后实测 `launch_arguments: "-krqlv=sd"` |
| `set_runtime_launcher` | `{said: ...}`（缺 `said` 报错） | null | 设置直启/附加参数等（参数结构 Phase 0 固定） |
| `set_runtime` | `{key: ...}` | — | 设置运行时的单个 key |
| `set_runtime_chained` | `{file: ...}` | — | 运行时链式/ReShade 组合设置 |
| `runtime_chained` | 无 | `[]` | 链式配置 |
| `play_tiers` | 无 | `{tiers:[{tier:"sd"\|"hd"\|"uhd", has:"Ready"\|"Absent"}], chosen, launcher}` | **档位探测 + 原生选择**，替代 `detect_installed_tier` / GUI 检测提示 |
| `keep_play_tier` | `{tier: "sd"\|"hd"\|"uhd"}` | null | **指定档位**（写入 `runtime_launcher.launch_arguments` 的 `-krqlv=...`） |
| `play_game` | 无 / `{}` | 成功返回部署/启动步骤；失败抛 envelope（如 exe 无法执行 `os error 216`） | **部署 + 启动 Kuro 封装 `Wuthering Waves.exe`**（原生完整的 Play 行为） |
| `open_game_launcher` | 无 | Refused：`Wuthering Waves's launcher was not found`（假游戏目录无 `launcher.exe` 时） | 打开 Kuro 启动器（用于更新档位等） |
| `last_session` | 无 | `{of: "no_session"}` | 上次游戏会话 |
| `game_ended_badly` | 待探 | — | 异常退出诊断 |
| `describe_library` | 无（header 带 `timbre-game`） | `{written, already, refused, noted, unread}` | **原生 intake**：为库里缺描述/描述过期的 Mod 生成 `overtone.mod.toml` |
| `rescan` | 无 | `{found, unchanged, indexed, added, removed, reach, profile_moved, duration_ms}` | 重新扫描 Mod 库并更新索引 |
| `library` | 无 | 200+ 对象 `[{object:{slug,kind,...}, counts:{total,enabled}, worn[]}]` | 原生角色/武器库与启用计数 |
| `loadout` | 无 | `{groups, conflicts, cards, clashing, total}` | 当前搭配/冲突 |
| `installed_mods` | 无 | `[...]` | 已安装 Mod 列表 |
| `mod_index` | 无 | `[...]` | Mod 索引 |
| `mod_pane` / `mod_tiles` / `mod_switches` / `mod_press_switches` | `{id: i64}`（`mod_pane` 实测 `id` 必须是整数） | — | Mod 详情面板 / 瓦片 / 开关读写 |
| `set_mod_states` | `{ids: [...]}` | — | 批量启用/停用 |
| `rederive_mod` | `{id: ...}` | — | 重算单个 Mod 描述 |
| `update_anyway` | `{folders: [...]}` | — | 强制更新描述 |
| `recover_mod_pictures` | `{id: ...}` | — | 恢复 Mod 图片 |
| `presets` | 无 | `[...]` | 原生预设 |
| `outfit_mods` / `outfit::save_outfit` | 待探 | — | 服装/换装 |
| `body_reach` / `body_sheet` / `body_save` | 待探 | — | 体型（Body 页的原生实现） |
| `setup_locate` / `finish_setup` / `setup_library_pick` / `adopt_suggested_library` / `setup_write_keys` | 待探 | — | 首次设置（游戏目录、Mods 库） |

> 注：`play_tiers` 在 `keep_play_tier` 连续调用之后的一次探测中返回了 `null`，
> 需要在 Phase 0 固定调用顺序与参数（是否 `play_tiers` 自身接受参数、是否需要先
> `runtime_loaded`）后再接入 UI。

### 3.3 完整原生命令面（从 26.1223.0 符号表提取，按模块）

- **运行时/启动**：`runtime::deploy_runtime`、`deploy_runtime_elevated`、
  `remove_runtime`、`clean_runtime_files`、`runtime_standing`、`runtime_held`、
  `runtime_settings`、`runtime_diagnostics`、`runtime_wanted`、`runtime_loaded`、
  `runtime_launcher`、`set_runtime_launcher`、`set_runtime`、`set_runtime_chained`、
  `runtime_chained`、`play_tiers`、`keep_play_tier`、`play_game`、
  `open_game_launcher`、`last_session`、`game_ended_badly`、`hang_dump`、
  `prepare_report`、`report_archive`、`save_diagnostics`、`fetch_runtime_payload`、
  `runtime::runtime_standing`。
- **安装/设置**：`install::game_installs`、`suggested_library`、
  `adopt_suggested_library`；`setup_locate`、`setup_suggested_library`、
  `setup_library_drives`、`setup_library_pick`、`finish_setup`、`setup_keys`、
  `setup_write_keys`。
- **Mod 库/导入**：`describe_library`、`describe_mod`、`rescan`、`rebuild_index`、
  `rederive_mod`、`update_anyway`、`make_native_library`、
  `make_native_library_here`、`copy_library`、`copy_state`、`loader::copy_library`、
  `installed_mods`、`mod_index`、`mod_pane`、`mod_tiles`、`mod_switches`、
  `mod_press_switches`、`set_mod_states`、`mod_picked`、`mod_chosen`、
  `mod_slide`/`mod_slid`、`rename_mod`、`move_mods`、`delete_mods`、
  `duplicate_mods`、`split_mod`、`groups::*`（分组/拆分/穿戴组）、
  `importing::*`（归档队列/解锁/检查）、`recover_mod_pictures`、
  `set_mod_costume`、`set_mod_grid`、`set_mod_credits`、`description::*`、
  `face*`、`finish::*`、`model::*`、`paint::*`、`tune::*`、`shader::*`、
  `live::*`、`outfit::*`、`body::*`、`presets::*`、`site::*` 等。
- **版本/更新**：`release::look_at_releases`、`release_list`、`release_notes`、
  `install_update`、`open_installed`；`site::check_updates`、`site::updates` 等。

完整清单与参数结构在 Phase 0 落到 `docs/timbre-ipc.md` 和 `tools/timbre_probe.py`。

### 3.4 锁版本 + 离线部署的关键发现（已验证）

- Timbre 的版本索引缓存位于
  `%APPDATA%\com.timbre.app\releases\kept.toml`（当前 sequence = 66，expires 2027-02-21）。
- 锁了 updater 的 `timbre.exe`（`tonewright/overtone-disabled`）在**没有** `kept.toml`
  时调用 `deploy_runtime` 会直接失败：
  `The list of releases couldn't be downloaded: github.com answered 404 Not Found; dl.tonewright.dev answered 404 Not Found`。
- 隔离实测：把 `kept.toml` 预置到 `%APPDATA%\com.timbre.app\releases\kept.toml`，
  并在 `%APPDATA%\Overtone\payload` 放齐 26.1223.0 的官方文件 + `payload.ini`，
  **锁 updater 的 Timbre 26.1223.0 可以完全离线成功执行 `deploy_runtime`**，
  部署出与官方逐个字节一致的五个文件（`dxgi.dll`、`d3d12.dll`、`version.dll`、
  `dxcompiler.dll`、`overtone.settings.json`）。
- 因此壳子方案需要把 `kept.toml` 作为 payload 的一部分随包分发，并在启动原生桥
  前把它 seed 到 Timbre 的 appdata（不存在或版本不匹配时拷贝）。

## 4. 目标架构

```text
┌──────────────────────────── 本启动器（Python） ────────────────────────────┐
│ GUI: SimpleWindow / MainWindow / ModsWindow / SettingsWindow              │
│   （Mod 管理全部在本启动器 UI 内完成，不显示 Timbre 界面）                    │
│        │ 按钮/开关/列表/进度消息                                            │
│        ▼                                                                  │
│ OvertoneShellService  ── 只做 UI 编排、状态缓存、错误翻译、诊断打包        │
│        │                                                                  │
│        ▼                                                                  │
│ TimbreClient（改造 timbre_cdp.py）                                         │
│   - 启动隐藏的 payload\timbre\timbre.exe（WebView2 remote-debugging-port）  │
│   - 等待 /json 页面就绪；单例长连接；超时/重连/进程回收                     │
│   - invoke(command, args, game="wuwa") → 统一错误 envelope 解析            │
│   - 复用 timbre_window.py 隐藏窗口；可选 Frida guard 仅作兼容补丁           │
└──────────────────────────────┬────────────────────────────────────────────┘
                               │ loopback CDP (127.0.0.1)
                               ▼
┌──────────────────── 内置 Timbre 26.1223.0（隐藏，原生） ───────────────────┐
│ Rust 后端：deploy_runtime / play_game / describe_library / rescan / ...    │
│ 数据：%APPDATA%\Overtone（settings.ini + payload）                        │
│       %APPDATA%\com.timbre.app（config/releases/games/wuwa/index...）     │
│       <Mods 库>（overtone.profile.toml、overtone.mod.toml、.overtone/）    │
└──────────────────────────────┬────────────────────────────────────────────┘
                               │ 部署 dxgi/d3d12/version/dxcompiler/settings
                               ▼
                     Overtone 26.1223.0 运行时（游戏内）
```

### 4.1 进程与连接生命周期

1. 用户首次触发任意 Overtone 操作（启动 / 打开 Mod 页 / 刷新）→
   `TimbreClient.ensure()`：
   - 若已有隐藏 Timbre 进程和可用端口，直接复用；
   - 否则 seed `%APPDATA%\Overtone\payload`（从 `payload\overtone` 同步官方
     26.1223.0 文件 + `payload.ini`）和 `%APPDATA%\com.timbre.app\releases\kept.toml`，
     启动 `payload\timbre\timbre.exe`（隐藏窗口），等待 CDP 页面，探测关键命令是否存在。
2. 交互期间保持同一个 Timbre 进程（避免每次操作重新拉起 WebView2 的 1–3 秒开销和
   单实例冲突）。
3. 启动器退出 / 空闲超时 / 检测到异常退出 → 结束进程、清理端口；下次操作自动重启。
4. 若用户机器上已有官方 Timbre 在运行（`timbre.exe` 进程存在），先提示关闭/复用策略，
   避免 Tauri 单实例导致新进程立即退出或抢锁（Phase 0 验证单实例行为）。

### 4.2 文件与配置归属

| 路径 | 归属 | 说明 |
|---|---|---|
| `payload\timbre` | 启动器随包 | 26.1223.0 官方 exe + games + updater 锁 |
| `payload\overtone` | 启动器随包 | 26.1223.0 官方 5 文件 + `dxcompiler.dll` + `payload.ini` + `kept.toml` |
| `%APPDATA%\Overtone\payload` | 原生 Timbre 读写 | 启动器首次启动从 `payload\overtone` seed；之后由原生 `deploy_runtime` 校验/使用 |
| `%APPDATA%\Overtone\settings.ini` | 原生 Timbre 读写 | 语言 `[Overtone] Language=zh-CN`、库路径、FadeKey 等；启动器不再自己重写，仅必要时做一次迁移（见 6.3） |
| `%APPDATA%\com.timbre.app\*` | 原生 Timbre 读写 | `releases/kept.toml` 随包 seed；`games/wuwa/config.json` 存库/安装路径 |
| `<Mods 库>\.overtone\library.toml`、`overtone.profile.toml`、`overtone.mod.toml` | 原生 Timbre / Overtone 读写 | 启动器**不再解析、改写、升降标记、隔离或恢复**；只读原生返回结果 |
| `%LOCALAPPDATA%\Overtone\timbre.log` / `wuwa\overtone.log` | 原生日志 | 启动器仅用于诊断包收集/状态展示 |

## 5. 现有实现 → 原生能力替换映射

| 现有代码/能力 | 替换为原生命令/机制 | 处置 |
|---|---|---|
| `OVERTONE_FILES` 五件套 pin + `verify_payload` + `deploy_runtime` 等价逻辑 | `deploy_runtime`（失败步骤 `did=Held/Wrote`） | 删除复刻；payload 仍随包分发并保留一致性校验（仅构建期/seed 期） |
| `OvertoneLauncher.verify()/status()` | `runtime_standing`、`runtime_launcher` | 删除 `verify()`；状态直接读原生 |
| `build_overtone_args()`、`detect_installed_tier()`、`_installed_tiers()` | `play_tiers`、`keep_play_tier`（档位）、`play_game`（启动） | 删除自拼参数；UI 的 UHD/HD/SD 选择改为调用 `keep_play_tier` |
| `tier_fallback_plan()` + `_watch_tier_crash()` | 原生 `play_game` 行为 +（可选）壳子层 watchdog：崩溃后调用 `keep_play_tier("sd")` + `play_game` | 保留为**壳子层可选自愈**，不改原生逻辑 |
| `ensure_overtone_library()` 手写 settings.ini/profile | 原生设置命令（`setup_locate`/`finish_setup`/`set_runtime`/`runtime_settings` 等）+ 首次缺失时的最小 seed | 删除手写 profile；settings.ini 由原生写 |
| `ensure_fade_key_free()` | 原生 `runtime_settings`/`set_runtime` 或保留一次性迁移 | Phase 0 确认 FadeKey 对应的原生 key，否则保留最小一次性迁移 |
| `overtone_import.run_intake`（启动 Timbre、读日志判断 intake 完成） | `describe_library` 直接返回 `{written, already, refused, noted, unread}` | 删除日志等待与状态 JSON（`overtone-intake.json`） |
| `overtone_shadow.shadow_intake`（影子库 + APPDATA 隔离） | 原生 `describe_library`（现有代码注释已确认不检查游戏是否运行；Phase 0 复验） | 删除影子库；若原生在游戏运行时拒绝，退化为"关游戏→导入→重启"的壳子流程 |
| `overtone_mods.profile` 解析/重写/序列号/`DISABLED_` 前缀同步 | `rescan`、`set_mod_states`、`mod_press_switches`、`library`/`loadout` | 删除自解析/重写；Mod 窗口直接调用原生命令 |
| `overtone_mods` 的 format/derive/库标记逻辑（`MIN_DESCRIPTION_FORMAT`、`normalize_library_marker`、`quarantine_newer_metadata`、`recover_quarantined_descriptions`、`description_is_current`） | 原生 Timbre/Overtone 同代锁步，无需启动器判断 | 删除整套逻辑及测试 |
| `overtone_vault` 描述备份/恢复 | 原生 Timbre 自带备份/恢复（`library`/`rescan`/`redo_last`/`revert_moment`/`undo_last`） | 先保留只读诊断，Phase 4 删除 |
| `overtone_bridge` 文件快照监视/热同步/后台导入 | 原生 `rescan`、`library`、`describe_library`、`set_mod_states`；壳子只负责在窗口可见期间轮询原生状态 | 删除自研 profile 热同步与后台 worker |
| `timbre_guard`（RVA 内存补丁 + Frida） | 正常路径不再需要 | 保留为**可选的游戏运行中兼容补丁**，随 Timbre 版本升级只在 e2e 验证失败时启用；Phase 0 验证无补丁时 `describe_library` 在游戏运行时是否可用 |
| `timbre_cdp.describe_library` 单一命令 | 泛化为 `TimbreClient.invoke()` | 保留 WebSocket 实现，新增通用调用/连接池/错误解析 |
| GUI 里各处的 26.1223.0 / 五个文件 / 手动 profile 文案 | 改为从原生命令返回数据动态生成 | 删除硬编码版本号；版本号从 `overtone.log` / `runtime_standing` / `release` 读取 |

## 6. 分阶段实施计划

每个阶段独立提交、可单独回滚；每阶段都跑现有测试 + 新增测试。

### Phase 0：原生 IPC 契约固定（调研，不改行为）

产出：

- `tools/timbre_probe.py`：可复用的隔离探测脚本（临时 APPDATA/LOCALAPPDATA、
  假游戏目录、真实/假 Mod 库、自由端口、CDP `invoke` 批处理、结果 JSON）。
- `docs/timbre-ipc.md`：记录每个要用的命令的精确参数、返回值、错误格式和前置条件，
  至少覆盖：
  1. `deploy_runtime` / `deploy_runtime_elevated` / `remove_runtime` / `clean_runtime_files`
  2. `play_tiers` → `keep_play_tier` → `play_game` 的完整状态机（含 `play_tiers`
     在 `keep_play_tier` 之后返回 `null` 的现象与正确调用顺序）
  3. `runtime_standing` / `runtime_launcher` / `runtime_settings` / `runtime_diagnostics` /
     `runtime_wanted` / `last_session` / `game_ended_badly`
  4. `describe_library` / `rescan` / `library` / `loadout` / `presets` / `installed_mods` /
     `mod_index` / `mod_pane` / `mod_tiles` / `mod_switches` / `mod_press_switches` /
     `set_mod_states` / `rederive_mod` / `update_anyway`
  5. `setup_locate` / `finish_setup` / `setup_library_pick` / `setup_write_keys` 首次配置
  6. `release_list` / `look_at_releases` / `release_notes` / `fetch_runtime_payload`
- 专项验证：
  - 锁 updater 的 Timbre + 随包 `kept.toml` + `payload\overtone`：**离线干净机器**
    的 `deploy_runtime`、`play_game` 全链路。
  - 游戏进程存在时（用假 `Client-Win64-Shipping.exe` 或真实游戏）调用
    `describe_library` / `rescan` 是否被原生拒绝。
  - 两个 `timbre.exe` 同时存在时的单实例行为（是否转发/退出/抢锁）。
  - `play_game` 的 UAC/提权行为（`requireAdministrator` 的启动器 vs
    `deploy_runtime_elevated`）。
  - 原生窗口隐藏后 `play_game` 等命令是否仍正常工作。

验收：上述命令全部有可复现的探测记录；无任何猜测项留给编码阶段。

### Phase 1：TimbreClient 通用桥接层

改动：

- 重构 `core/timbre_cdp.py` → `TimbreClient`：
  - `ensure()` 启动/复用隐藏 Timbre，自动 seed payload + `kept.toml`；
  - `invoke(command, args=None, *, timeout=..., game="wuwa")` 与 `call()` 批量；
  - 统一解析失败 envelope（`Failed`/`Refused`/serde 错误）为启动器 `AppError`；
  - 页面就绪重试、进程退出重连、请求 id 对应、并发串行化、关闭清理。
- 新增 `core/timbre_service.py`（或并入 `overtone_mode.py`）：封装
  `deploy()`、`standing()`、`set_tier()`、`play()`、`describe()`、`rescan()`、
  `library()`、`set_states()` 等语义方法。
- 复用 `timbre_window.py` 隐藏窗口；沿用 `timbre_guard` 可选。
- 配置：新增 `overtone_native_backend: bool = True` 特性开关（灰度/回滚用），
  旧实现暂保留在另一条分支路径。

验收：单元测试 mock CDP/进程；真实隔离环境可从 Python 调通 `runtime_standing`、
`deploy_runtime`、`describe_library`。

### Phase 2：启动与模式切换链路切换

改动：

- `OvertoneLauncher.launch()` 改为：
  1. 确保 `TimbreClient`；
  2. `play_tiers` 取档位状态（UI 显示检测提示）；
  3. 用户手选了档位 → `keep_play_tier({tier})`（映射 UHD/HD/SD → 原生 tier 名）；
  4. `play_game()`（原生完成部署 + 启动封装）；
  5. 从返回步骤更新进度；以 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log`
     的 run 行（或原生 `last_session`）作为注入判据；
  6. 可选壳子 watchdog：2 分钟内检测到图集缺失崩溃 → `keep_play_tier("sd")` +
     `play_game()`（保留现有自愈能力，但不再自己拼参数）。
- 模式切换（`mode_switcher` / `mode_assets`）：
  - 切到 Overtone → 调 `deploy_runtime` + `play_game`（或切换时只 `deploy_runtime`）；
  - 切离 Overtone → 调 `remove_runtime`，再执行现有 DX11/DX12 计划；
  - 删除 `OVERTONE_FILES` 部署表、`_PROXY_PIN_NAMES` 中 Overtone 项、Overtone
    文件备份/清理中重复逻辑（或先保留为 `remove_runtime` 失败时的兜底）。
- 配置迁移：`overtone_follow_game_tier`、`overtone_tier_fallback`、
  `overtone_official` 等开关改由壳子层映射到原生调用/保留 `keep_play_tier` 行为。

验收：干净机器（模拟无 `%APPDATA%\Overtone`、无 `%APPDATA%\com.timbre.app`）
用本启动器启动 Overtone 全流程通过；真实游戏启动、档位切换与官方 Timbre 一致；
切回 DX11/DX12 无残留。

### Phase 3：Mod 管理全量接入（本启动器 UI 承载）

目标：用户在**本启动器**里完成全部 Mod 管理，永远不需要打开或安装 Timbre；Timbre
只作为隐藏的原生后端存在。

改动：

- **重构 Mod 管理窗口**（`gui/mods_window.py` 及 SimpleWindow 入口）为原生数据驱动的
  管理界面：
  - 数据源：`library`（角色/武器对象与计数）、`installed_mods`、`mod_index`、
    `mod_pane {id}`、`mod_tiles {id}`、`mod_switches {id}`、`loadout`、`presets`；
  - 视图：按角色/武器分组列表、搜索/筛选、卡片/缩略图、详情侧栏、当前搭配/冲突提示；
  - 支持多选批量操作与进度反馈（原生命令返回后刷新对应数据）。
- **操作 → 原生命令接线**（参数在 Phase 0 固定）：
  - 启用/停用：`set_mod_states`（按原生 `id`，不再改 `DISABLED_` 前缀或手写 profile）；
  - 展开/切换选项：`mod_switches {id}` / `mod_press_switches` / `mod_slide`；
  - 导入/重描述：`describe_library`、`rescan`、`rederive_mod {id}`、`update_anyway {folders}`；
  - 图片/封面：`recover_mod_pictures {id}`、`mod_images` 及图片相关命令；
  - 分组/拆分：`groups::group_mods`、`part_mods`、`rename_group`、`wear_groups`、`split_mod`；
  - 角色/服装/体型/表情/混搭/预设：`outfit_mods`、`outfit::save_outfit`、`body_*`、
    `face*`、`presets::*`、`apply_preset`、`wear_mod` 等按 Phase 0 清单接入；
  - 删除/移动/重命名/复制：`delete_mods`、`move_mods`、`rename_mod`、`duplicate_mods`；
  - 诊断/修复：`runtime_diagnostics`、`runtime_standing`、`redo_last`/`undo_last`/
    `revert_moment`、`reclaim`。
- 删除自有 Mod 层：`overtone_mods` 的 profile 读写/序列号/`DISABLED_` 前缀同步/格式
  常量/库标记/隔离恢复、`overtone_import` 的日志等待与状态 JSON、`overtone_shadow`
  影子库、`overtone_bridge` 自研 profile 热同步、`overtone_vault`（视原生备份能力
  决定是否保留只读诊断）。
- 与 JASM/XXMI 共存：Mods 根目录仍按现有逻辑发现（JASM `LocalSettings.json` /
  设置页 / 默认库），但目录内容变化后的对齐交给原生 `rescan`/`describe_library`；
  启动器只调用原生命令，不自己解析或改写 `overtone.profile.toml`。
- 游戏运行中安装新 Mod：优先试原生 `describe_library`；若被原生拒绝，壳子提示
  "关闭游戏后导入并重启"（不再维护影子库）；若 Phase 0 证明必须保留游戏内兼容，
  仅保留 `timbre_guard` 作为可选补丁。
- 窗口与界面文案：所有入口以本启动器品牌/页面呈现；不出现"打开 Timbre""去 Timbre
  里设置"之类的引导；Timbre 的任务栏/托盘/通知全部屏蔽。

验收：
- 在启动器内完成：查看角色/Mod 列表、导入新 Mod、启用/停用、改选项、分组、预设、
  换装/体型/表情、恢复图片、重扫、强制重描述。
- 故障复现用例（原生 GLB Mod `安娜-诗韵，黑白切换`、带 `DISABLED_` 的 Mod、
  带/不带 `.overtone` 的 Mod、旧格式 `.bak`）由原生 `describe_library`/`rescan`
  正确入库与显示。
- 全程无 Timbre 窗口/托盘出现；任务管理器中只有隐藏的 `timbre.exe` 后端进程。

### Phase 4：清理旧实现与兼容层

删除/归档（视 Phase 2–3 完成度）：

- `overtone_mods.py` 中 profile/格式/标记/隔离/恢复相关 ~1500 行；
- `overtone_import.py`、`overtone_shadow.py`、`overtone_bridge.py`、`overtone_vault.py`
  整文件（或仅保留 `find_timbre`/`timbre_running` 等 30 行工具）；
- `overtone_mode.py` 中部署/参数/档位/settings.ini 逻辑，仅留 `OvertoneShellService`
  外壳；
- `timbre_guard.py` 若 Phase 0 证实不需要则整体删除，否则降级为可选模块；
- 相关测试替换为原生契约测试与 mock 测试；README 与界面文案去除"复刻 Timbre"
  描述。

验收：`src` 中除 IPC 适配外不再出现 `overtone.mod.toml` 格式号、`format 97`、
`derive 496`、`library.toml` 标记、`overtone.profile.toml` 解析；
`grep -R "MIN_DESCRIPTION_FORMAT\|LIBRARY_MARKER\|build_overtone_args\|shadow_intake"`
无结果。

### Phase 5：回归、验收与发布

- 全量单元测试 + 隔离 e2e 脚本（真实 26.1223.0 Timbre/Overtone payload，假游戏
  目录 + 真实 Mod 库副本）。
- 打包 `build_release.ps1`：payload 需额外包含 `payload\overtone\kept.toml`；
  `tools/build_payload.py` 校验 Timbre/Overtone/kept 版本一致。
- 版本号升级（0.6.0，因为启动器 Overtone 实现范式改变）。
- 发布说明记录行为差异（如游戏运行中导入策略、不再需要手改 `.bak` 等）。

## 7. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| Tauri IPC 是内部接口，无稳定性承诺 | 升级 Timbre 后命令/参数变更 | 锁版本 + Phase 0 的 `timbre-probe` 契约测试纳入 CI；启动时探测关键命令，失败给出明确错误并回退到旧实现（`overtone_native_backend=False` 灰度） |
| WebView2 创建失败/偶发 `0x8007139F`（隔离测试中出现过） | 桥接启动失败 | 启动重试、检测残留 WebView2 进程、确认 WebView2 Runtime；失败时错误提示；壳子层可回退旧部署逻辑（仅过渡期） |
| Tauri 单实例/多 Timbre 冲突 | 用户同时开官方 Timbre 时内置 Timbre 立即退出 | 启动前检测 `timbre.exe` 进程；提示关闭官方 Timbre 或复用其端口（若可行）；隔离 APPDATA 方案作为备选（代价：独立库/设置） |
| 游戏运行中 `describe_library` 可能被原生检查拦截 | 无法在游戏运行时热导入新 Mod | Phase 0 实测；不行则壳子明示"关闭游戏→导入→重启"，并删除影子库 |
| 锁 updater 后 `deploy_runtime`/`play_game` 需要 release 索引 | 离线/无网失败 | 随包分发 `kept.toml`（已实测离线 `deploy_runtime` 成功）；启动时 seed 并校验 sequence/hash；payload 文件与 kept 索引 sha 对齐 |
| 提权/UAC | 部署到 Program Files 或游戏目录需管理员 | 启动器保持 `requireAdministrator`；必要时调用 `deploy_runtime_elevated`；不自己复制文件 |
| 与用户已有数据冲突（已有官方 Timbre 的 `%APPDATA%\com.timbre.app` / `Overtone/settings.ini`） | 库路径/游戏目录被重置或语言变化 | 只做增量 seed（不覆盖已有 `settings.ini`/`config.json` 的用户字段）；保留 `Language=zh-CN` 与 FadeKey 迁移一次；备份变更前文件 |
| 原生 UI 状态依赖（部分命令可能需要先 `library`/`rescan` 预热） | 调用顺序错导致返回空/`null` | Phase 0 固化调用序列（例如启动后先 `runtime_standing` → `play_tiers` → `keep_play_tier` → `play_game`；Mod 页先 `rescan`/`library`） |
| 功能差距（如现有"一键修复"、描述仓库、自动换档） | 行为退化 | 逐项对照 Phase 0 清单：原生有的直接接线，原生没有的保留为壳子层小工具（不碰原生数据格式） |

## 8. 验收清单

功能：

- [ ] 干净机器（无 `%APPDATA%\Overtone`、无 `%APPDATA%\com.timbre.app`、未安装 Timbre）
      首次启动 Overtone：启动器自动 seed payload/kept.toml → `deploy_runtime` 成功
      五件套 → `play_game` 启动 `Wuthering Waves.exe` → `overtone.log` 出现
      `by overtone 26.1223.0`。
- [ ] 档位选择 UHD/HD/SD 走原生 `play_tiers`/`keep_play_tier`，启动参数与官方
      Timbre 完全一致（`-krqlv=<tier>` 由原生写入）。
- [ ] 运行时诊断/设置/清理由 `runtime_diagnostics`/`runtime_settings`/`runtime_wanted`/
      `clean_runtime_files` 提供。
- [ ] Mod 导入（含原生 GLB Mod、JASM 前缀、无描述 Mod）由 `describe_library`/
      `rescan` 完成；Mod 开关/列表/预设来自原生返回。
- [ ] 切离 Overtone（DX11/DX12）使用 `remove_runtime`，`Win64` 无 Overtone 残留。
- [ ] 离线（断网）全流程可用（依赖随包 kept.toml + payload）。

代码：

- [ ] Python 侧无 Timbre 描述格式常量（97/496 等）、无库标记改写、无描述隔离/恢复、
      无影子库、无自拼 `-krqlv` 参数。
- [ ] `payload\timbre`/`payload\overtone`/`kept.toml` 替换到下一版本时，Python
      无需改动即可工作（只重跑契约测试）。
- [ ] 单元测试 + Phase 0 e2e 脚本通过；诊断包包含原生日志与 IPC 错误记录。

## 9. 已定与待拍板事项

已定：

- **Mod 管理全部在本启动器内完成**（Phase 3）：不嵌入、不显示、不引导使用 Timbre
  的前端界面；Timbre 只作为隐藏的原生后端进程存在。
- **Overtone 启动走原生**：`play_tiers` / `keep_play_tier` / `play_game` /
  `deploy_runtime` / `runtime_*`，不再自己拼参数或部署文件。

待拍板：

1. **更新策略**：继续锁版本（随启动器发 payload + `kept.toml`），还是让内置 Timbre
   跟随官方自更新（`auto_update`）？前者稳定、可预测；后者能拿到官方新功能但要处理
   IPC/契约漂移（Phase 0 契约测试是前提）。
2. **游戏运行中热导入**：接受原生限制（关游戏导入→重启）还是保留 `timbre_guard`
   兼容补丁（需继续维护 RVA/偏移）？
3. **保留哪些壳子辅助能力**：图集缺失崩溃自动换 SD、FadeKey 自动避让、语言自动写入、
   描述仓库等，哪些继续保留在壳子层、哪些完全交给原生？
4. **Timbre 的联网/站点功能**：在线模组库（`site::*`）、检查更新（`release::*` /
   `install_update`）是否也接入本启动器，还是只保留本地 Mod 管理？若接入，需确定
   是否沿用官方更新源（与锁版本冲突，需要单独设计）。
