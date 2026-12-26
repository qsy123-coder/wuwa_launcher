# Timbre 26.1223.0 原生 IPC 契约记录（Phase 0）

- 日期：2026-12-24
- 工具：`tools/timbre_probe.py`（隔离环境，假游戏目录、临时 APPDATA/LOCALAPPDATA）
- 目标：为 `docs/overtone-native-shell-plan.md` 的 Phase 1–3 提供已验证的命令契约；
  未验证项列在文末「待补测」，Phase 1 接线前补齐。

## 1. 调用方式

Timbre 是 Tauri 2 应用，后端命令通过 WebView2 页面里的
`window.__TAURI_INTERNALS__.invoke(command, args, {headers: {'timbre-game': 'wuwa'}})` 调用。

- 启动：`timbre.exe`，环境变量
  `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=<free_port>`；
  `http://127.0.0.1:<port>/json` 取 `webSocketDebuggerUrl`；
  CDP `Runtime.evaluate`（`returnByValue=true`, `awaitPromise=true`）。
- 命令名是**扁平**的（如 `deploy_runtime`、`release_list`、`describe_library`），
  不是 Rust 模块路径（`timbre_lib::ipc::release::release_list` 只是符号名，
  `release::release_list` 这种带 `::` 的名字不能调用）。
- 返回：
  - 成功：直接是命令返回值（可能为 `null`）；
  - 失败：`{"id":"e1","kind":"Failed"|"Refused"|"NotFound", "message":"...", "retry_in_ms":null}`；
  - 参数缺失/类型错误：`invalid args \`<key>\` for command \`<cmd>\`:
    command <cmd> missing required key <key>` 或
    `invalid type: ... expected ...`；
  - 不存在的命令：`"Command <name> not found"`。
- `args` 缺省可传 `undefined`；若命令需要参数对象会返回上述参数错误。

## 2. 运行时 / 部署

| 命令 | 参数（已实测） | 返回值（已实测） | 备注 |
|---|---|---|---|
| `deploy_runtime` | 无 | `[{id,label,did:"Wrote"\|"Held"}]`；`id` 含 `cleanup`,`library`,`dxcompiler.dll`,`overtone.settings.json`,`d3d12`,`native`,`start`,`console` | 写 5 个文件：`dxgi.dll`、`d3d12.dll`、`version.dll`、`dxcompiler.dll`、`overtone.settings.json`。依赖 `%APPDATA%\com.timbre.app\releases\kept.toml`（或联网）与 `%APPDATA%\Overtone\payload` |
| `remove_runtime` | 无 | `[]`（未部署时） | 移走 Overtone 部署的文件 |
| `clean_runtime_files` | 无 | `[{kind, files, bytes, rotated_at, newest, most, keys}]` | 只读统计/清理运行日志、dump、缓存；假环境 `files=0` |
| `runtime_standing` | 无 | `{install, deployed, stale, running, guarded}` | `install` 来自配置/自动发现；`deployed=false`、`running=false` 等 |
| `runtime_launcher` | 无 | `{start_client_directly, launch_arguments, keys_held, addon}` | `keep_play_tier` 后 `launch_arguments` 变为 `-krqlv=hd` / `-krqlv=sd` |
| `set_runtime_launcher` | `{said: {...}}`（缺 `said` 报错；`{said:{}}` 被接受且状态不变） | 返回当前 `runtime_launcher` 状态 | `said` 的具体字段（推测同 `runtime_launcher` 返回的字段）待补测 |
| `runtime_settings` | 无 | `{schema:"", values:{}, standing:"Absent"}` | 未跑过游戏时为空 |
| `runtime_diagnostics` | 无 | `{started,build,health,headline,counters,measures,course,trends[]}` | 未跑游戏时 `health:"Quiet"`，trends 全空 |
| `runtime_wanted` | 无 | `{names:[{name,url}], sources:"...payload.ini"}` | 演示了缺失 `d3d10warp.dll`、`dxilconv.dll` 的来源 |
| `runtime_loaded` | 无 | `null` | 未跑游戏时 |
| `last_session` | 无 | `{of:"no_session"}` | 未跑游戏时 |
| `runtime_chained` | 无 | `[]` | 未配置链式时 |
| `fetch_runtime_payload` | 无 / `{}` | `{got:[...], nowhere:[...], failed:[...]}` | 首次调用返回了取到的 `d3d10warp.dll`/`dxilconv.dll`；第二次 `got:[]` |
| `deploy_runtime_elevated` | 待补测 | — | 参数与返回待测 |
| `hang_dump` / `prepare_report` / `report_archive` / `save_diagnostics` | 待补测 | — | 诊断相关 |

### 2.1 档位与启动（关键）

| 调用序列 | 实测结果 |
|---|---|
| `play_tiers`（首次，空库/假游戏） | `{tiers:[{tier:"sd",has:"Ready"},{tier:"hd",has:"Absent"},{tier:"uhd",has:"Absent"}], chosen:"sd", launcher:false}` |
| `keep_play_tier {tier:"hd"}` | `null` |
| `runtime_launcher`（之后） | `launch_arguments: "-krqlv=hd"` |
| `play_tiers`（再次调用） | `null`（**注意**：调用 `keep_play_tier` 之后 `play_tiers` 返回 `null`；需要档位状态时用 `runtime_launcher` 或先 `play_tiers` 再 `keep_play_tier`） |
| `keep_play_tier {tier:"sd"}` | `null`；随后 `runtime_launcher.launch_arguments == "-krqlv=sd"` |
| `play_game`（无参数 / `{}`） | 在假环境尝试启动 `Wuthering Waves.exe`，因 stub 不是有效 Win 程序返回 `Failed` envelope `os error 216`；说明其无必填参数，原生完成"检查/部署/启动封装" |

结论：壳子 UI 应先 `play_tiers` 显示档位检测/当前档位；用户手选档位时调用
`keep_play_tier {tier}`；启动直接调用 `play_game`（不需要自己拼 `-dx12 -d3d12
-krqlv`）。`play_game` 的真实启动/部署/UAC 行为需在 Phase 1 用真实游戏目录验证。

## 3. 更新检查与安装（已确认策略：自动检查 + 手动按钮）

| 命令 | 参数（已实测） | 返回值（已实测） | 备注 |
|---|---|---|---|
| `release_list` | `{since: [ReleaseOf, ...]}`（`since:[]` 接受；元素必须是 struct `ReleaseOf`，字符串报错） | `{releases:[{id:"runtime 26.1223.0", name:"26.1223", day:"2026-12-23", products:[{product:"runtime"\|"mcp"\|"timbre", version}]} , ...]}` | 列表按新到旧；`since` 结构待补测（可先传 `[]` 取全量） |
| `look_at_releases` | `{asked: bool}`（`true`/`false` 都实测接受；非 bool 报错） | `{timbre, build, runtime, update, fetching, mcp, shortfalls}`；当前最新时 `timbre/build/runtime="26.1223.0"`, `update:null` | 耗时约 5–14s（访网络）；结果与当前版本比较，`update` 有值时推测为可用更新 |
| `release_notes` | `{ids: [release_id, ...]}`，id 取 `release_list.releases[].id`（如 `"runtime 26.1223.0"`） | `[{product, version, highlight, picture, page, notes:[{section,text,issues}]}]`；`ids:[]` 返回 `[]` | 传不存在的 id 返回 `NotFound`：`the release index holds no release <id>` |
| `install_update` | 无 / `{}` | 当前已是最新（26.1223.0）时返回 `NotFound`：`not found: no newer Timbre to install` | 推测会安装 `look_at_releases`/`release_list` 得知的最新 Timbre 更新包；**更新到更新版本时的真实安装行为待补测** |
| `open_installed` | 无 | `NotFound`：`not found: no other Timbre is installed` | 有独立安装的 Timbre 时行为待测 |

壳子流程：启动后调 `look_at_releases {asked:true}` 检查（实测新进程首次 `{asked:false}`
即使存在新版也可能返回 `update:null`，`{asked:true}` 才稳定返回 `update`）；若 `update` 非空/有新版，显示「更新」按钮 → `release_notes {ids:[...]}` 展示
更新说明 → 用户点击后调用 `install_update`（无参）→ 停掉隐藏 Timbre、重启并重新
握手。`com.timbre.app/config.json` 保持 `auto_update=false`，确保只检查不自动装。

> 注：`look_at_releases {asked:false}` 实测 14.25s，`{asked:true}` 5.59s；两者都做了
> 网络访问。壳子应在后台线程调用，不阻塞 UI。

## 4. 首次设置 / 游戏与库发现

| 命令 | 参数（已实测错误/结果） | 返回值（已实测） |
|---|---|---|
| `game_installs` | 无 | `["<fake game>", "F:\\Wuthering Waves\\Wuthering Waves Game"]`（自动发现列表） |
| `suggested_library` | 无 | `null`（有有效设置时） |
| `setup_locate` | 必填 `{id}`（缺 `id` 报错） | 待补测 |
| `setup_library_pick` | 必填 `{folder}` | 待补测 |
| `finish_setup` | 必填 `{games}` | 待补测 |
| `setup_write_keys` | 必填 `{games}` | 待补测 |
| `adopt_suggested_library` | 无 | 无建议库时 `NotFound: no library to suggest: one is set, or the install is not known` |

壳子初始化（干净机器）在 Phase 0/1 只需确认：是否直接写最小 `settings.ini` /
`games/wuwa/config.json`（当前实测可行）还是走 `setup_*` 命令；倾向能用原生命令就用
原生命令，最少量 seed 仅作首次启动保底。

## 5. Mod 库（真实 Mod 副本实测）

测试库：`F:\tmp\t_iso\testmods2`（一份原生 GLB Mod 副本，`format = 97`，含
`.overtone/`、`overtone.mod.toml`、`.JASM_ModConfig.json`）。

| 命令 | 参数 | 返回（实测） | 备注 |
|---|---|---|---|
| `rescan` | 无 | `{found:1, unchanged:0, indexed:1, added:0, removed:0, reach:null, profile_moved:false, duration_ms:12}` | 扫描并建立索引 |
| `mod_index` | 无 | `[{id:1, name, short_name, author, folder_name, path, object_slug:"anna", object_name:"Anna", enabled:false, grouped:null, cover:"preview1.jpg", cover_w, cover_h}]` | `id` 是整数主键 |
| `library` | 无 | 201 个对象 `[{object:{slug, display_name, site_name, kind, element, weapon_class, rarity, release_date, assets, remote}, counts:{total,enabled}, worn:[...]}]` | 角色/武器全表；计数随 `set_mod_states` 更新 |
| `loadout` | 无 | `{groups:[{slug,name,mods:[{id, object_slug, folder_name, path, display_name, short_name, author, description, source_url, ...}]}], conflicts:[], cards:[], clashing:[], total:...}` | 启用后返回该角色的 Mod 分组 |
| `installed_mods` | 无 | `[]`（测试库 1 个 Mod 时为空；推测是"已安装到游戏"或其它语义，待补测） | 不用于列表，列表用 `mod_index`/`loadout` |
| `presets` | 无 | `[]` | 预设列表 |
| `describe_library` | 无（header `timbre-game: wuwa`） | `{written:0, already:0, refused:[], noted:[], unread:null}`（已全部 `format=97` 时） | 原生 intake；生成/更新 `overtone.mod.toml`，不返回逐 Mod 详情 |
| `set_mod_states` | `{ids:[int], enabled:bool}` | `{plan:{steps:[{mod_id, op:{kind:"choose", target}, from_state, to_state}], unchanged, blocked}, changed:{rows:[...]}}` | 实测 `{ids:[1], enabled:true}` 把 Mod 写进原生 `overtone.profile.toml`，`mod_index[0].enabled` 变为 `true` |
| `mod_tiles` | `{id:int}`（`names` 可省略） | `""`（空字符串；推测为渲染数据/HTML，待补测） | |
| `mod_pane` | `{id:int, names:[str]}`（缺任一报错；`names` 元素为 string） | 待补测 | `names` 语义待测（推测是选项/开关名列表） |
| `mod_switches` | `{id:int, names:[str]}` | 待补测 | 同上 |
| `mod_press_switches` | `{set: ...}`（缺 `set` 报错） | 待补测 | |
| `rederive_mod` | `{id: ...}` | 待补测 | |
| `update_anyway` | `{folders: [...]}` | 待补测 | |
| `recover_mod_pictures` | `{id: ...}` | 待补测 | |

其它已从符号表确认存在、Phase 1 接线时再探参数的命令：
`describe_mod`、`make_native_library`/`make_native_library_here`、`copy_library`、
`copy_state`、`rename_mod`、`move_mods`、`delete_mods`、`duplicate_mods`、`split_mod`、
`groups::*`（`group_mods`/`part_mods`/`rename_group`/`wear_groups`）、
`importing::*`、`outfit::*`、`body::*`、`face*`、`presets::*`、`model::*`、
`paint::*`、`tune::*`、`shader::*`、`live::*`、`site::*`（不接在线库）等。

## 6. 工具用法

```powershell
# 核心状态
py -3.12 tools\timbre_probe.py --timbre-dir "F:\tmp\timbre-ext-1223" --suite core --out core.json
# 部署链路
py -3.12 tools\timbre_probe.py --timbre-dir "F:\tmp\timbre-ext-1223" --suite deploy --out deploy.json
# 自定义调用（命令 + 可选 JSON 参数）
py -3.12 tools\timbre_probe.py --timbre-dir "F:\tmp\timbre-ext-1223" `
  --call play_tiers --call 'keep_play_tier {"tier":"hd"}' --call runtime_launcher --out tiers.json
# Mod 库（传副本，绝不传在线库）
py -3.12 tools\timbre_probe.py --timbre-dir "F:\tmp\timbre-ext-1223" --library "D:\copy\Mods" --suite mods --out mods.json
```

- 隔离保证：游戏目录永远是工作目录里的 stub；库默认是空 stub；`--library`
  原样使用（请传副本）；`--keep` 保留工作目录与 Timbre 日志。
- 默认 `--payload-dir` 为 `%APPDATA%\Overtone\payload`，`--kept-toml` 为
  `%APPDATA%\com.timbre.app\releases\kept.toml`，`--payload-ini` 为
  `%APPDATA%\Overtone\payload.ini`。
- 注意：`--timbre-dir` 若是 `F:\Timbre`（已锁 updater 的副本），可做离线/部署探测但
  不能测联网更新；测更新请用未锁的官方 `timbre.exe`（如
  `F:\tmp\timbre-ext-1223` 或后续构建里不再 pin 的 `payload\timbre`）。

## 7. 本次探测定格结论

1. 原生 IPC 可稳定调用；启动隐藏 Timbre → CDP 页面约 1–3s 就绪。
2. `deploy_runtime` 在已 seed `kept.toml` + `payload` 时离线成功，产出官方 5 文件。
3. 档位：`play_tiers` 首次探测 → `keep_play_tier` 写入 `-krqlv=<tier>`；之后
   `play_tiers` 返回 `null`，状态从 `runtime_launcher` 读。
4. 更新：`look_at_releases {asked:bool}` 返回 `{timbre,build,runtime,update,...}`；
   `release_list {since:[]}` 返回版本索引；`release_notes {ids:[release_id]}` 返回
   更新说明；`install_update` 无参安装（当前版本最新时返回 NotFound）。
5. Mod 库：`rescan` → `mod_index`/`loadout`/`library` 数据完整；`set_mod_states
   {ids,enabled}` 由原生写 profile；`describe_library` 原生 intake 可用。
6. 仍待补测（Phase 1 真实游戏/真机 e2e）：`play_game` 真实启动与 UAC、
   `describe_library` 在真实游戏运行中的热更新路径（用户已在官方 Timbre UI 实测
   通过）、`deploy_runtime_elevated`、`set_runtime_launcher.said` 字段、
   `set_runtime` 的 key/value、`mod_pane`/`mod_switches` 的 `names` 语义、
   `mod_press_switches.set`、`release_list.since`（`ReleaseOf` 结构）、
   `install_update` 在存在更新版本时的实际安装落点。


## 8. 补充：提权场景与启动器宿主（2026-12-24 真机验收发现）

- WebView2 不能在管理员（高完整性）进程里创建浏览器进程：提权启动器直接
  `Popen(timbre.exe)` 时 Timbre 继承提权令牌，DevTools 页面 90s 不就绪，
  `deploy_runtime`/`look_at_releases` 全部失败。
- 解决：提权启动器用 `medium_process.spawn_medium`（explorer 中权限令牌）启动
  隐藏的 `WuWaLauncher-Standard.exe --timbre-host <request.json>`；helper 在
  中权限下启动 `timbre.exe` 并运行 `hide_timbre_windows`，把
  `{ok, timbre_pid, helper_pid}` 写入 ready 文件后保持存活；提权启动器再通过
  回环 DevTools 端口连接该 Timbre。helper 退出/清理时由启动器一并结束。
- `set_runtime_launcher` 的 `said` 实测需完整结构：`{start_client_directly: bool,
  launch_arguments: str, keys_held: int}`，返回更新后的 `runtime_launcher`。
- `mod_pane` / `mod_switches` 需要 `{id: int, names: [str]}`；`mod_tiles {id: int}`
  返回字符串（空库/无内容时为空串）；`set_mod_states {ids:[int], enabled: bool}`
  返回 `{plan:{steps,unchanged,blocked}, changed:{rows}}` 并由原生写
  `overtone.profile.toml`。
