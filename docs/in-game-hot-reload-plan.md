# 游戏内 Overtone Home 热更新实现计划

> 日期：2026-12-26
> 状态：已实现并通过真实游戏验收（2026-12-26）
> 范围：在启动器内新增/导入 Mod 后，运行中的游戏 Overtone Home/Wardrobe 面板同步显示新 Mod，无需重启游戏或按 F10。

---

## 0. 目标与结论

### 0.1 目标

在启动器中通过拖入安装或「Timbre 导入」新增 Mod 后，正在运行的游戏中打开 Overtone Home/Wardrobe 面板应能看到新增 Mod（并在启用后正常显示），不要求用户退出游戏、重启启动器或手动按 F10。

### 0.2 根因（已核实）

当前原生后端拖入安装流程：

```text
app.install_dropped_mods()
  -> install_dropped() 复制文件夹到 Timbre mods_root
  -> service.rescan()
  -> service.describe_library()   # 生成 overtone.mod.toml
  -> service.rescan()
```

问题在于：**只描述、不写 profile**。

- 2026-12-26 17:23 实际测试库中，拖入的 `心月狐-余烬之夜降临（修复版） by 혐끼선봉자` 和
  `绯雪-国韵·落红-完整版 by 晨星（0切换）` 都已生成 `overtone.mod.toml`，Timbre 日志显示
  `describe 1 described, 8 already, 0 refused`，但 `overtone.profile.toml` 的 mtime 仍是
  2026-12-25 17:53、`serial=660`、`[drawn]` 没有这两个新 id。
- 原生 Timbre 的 `describe_library` 只负责生成描述；把 Mod 放进 `[drawn]`、升高 `serial`
  是 `set_mod_states`（以及官方 Timbre UI 的导入流程）的职责。启动器跳过了这一步。
- 同时，直接拖入的 Mod 位于库根目录（没有 `DISABLED_` 前缀），按 `enable_on_import=true`
  的既有设置应当自动入库并启用；旧版 Python `sync_from_prefix` 也是这么做的，但原生壳子
  关闭了旧同步逻辑后没有补上原生命令。

---

## 1. Overtone 热更新机制（REA 逆向 + 运行时日志证据）

### 1.1 REA 静态证据

对 `assets`/`.build/payload` 中的 Overtone 运行时 `overtone-dxgi.dll`
（26.1223.0，SHA-256 `bff04947…6fa7ad`）：

- REA `inspect_pe_imports` 确认导入 **`ReadDirectoryChangesW`**，并导入
  `CreateFileW` / `WaitForSingleObject` / `CreateFileMappingA` 等文件与同步 API。
- 二进制内 Rust 源路径与符号字符串包含：
  - `runtime\overtone\src\core\overtone-plan\src\plan\reload.rs`
  - `reload\read.rs`、`reload\reprofile.rs`、`reload\together.rs`、`reload\softened.rs`
  - 类/闭包名：`LibraryWatch`、`SettingsWatch`、`KeyWatch`、`Reload` worker
  - 日志文案：`the library moved: `、`reading the library`、`read; swapping`、
    `the profile moved; the mods it adds read, those it stops leaving, swapping`、
    `the library moved: overtone.profile.toml`、
    `library  N mods drawn from <lib>, chosen by the profile | event=load serial=N says=seen`
- 结论：Overtone 在游戏进程内启动一个**目录/文件监视器**（`ReadDirectoryChangesW`）和
  一个异步 reload worker；不是靠启动器发按键或重启生效。

### 1.2 运行时日志证据

从 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 可直接观察到：

- 写 `overtone.profile.toml` 后：
  ```text
  DEBUG reload   the library moved: overtone.profile.toml
  INFO  reload   the profile moved; the mods it adds read, those it stops leaving, swapping
  INFO  library  N mods drawn from F:\XXMI\WWMI\Mods, chosen by the profile | event=load serial=N says=seen
  INFO  reload   swap: 1.0 ms at Present
  ```
- 库内 Mod 描述/目录变化时：
  ```text
  DEBUG reload   the library moved: character\...\overtone.mod.toml
  DEBUG reload   the library moved: overtone.profile.toml
  INFO  reload   reading the library
  INFO  reload   read; swapping
  ```
- 只有 Mod 的 `.overtone/state.toml` 变化时，Overtone 会记录
  `what moved is what the plan was built from; nothing read`，不会重建计划；
- profile 的 `serial` 是版本标记，每次原生修改 `[drawn]` 都会递增，Overtone 会重新读库
  并交换绘制计划（`event=load serial=...`），Home/Wardrobe 页随之刷新。

### 1.3 复刻结论（可以完全照抄）

官方 Timbre 在导入新 Mod 时走的是同一套原生命令组合：

1. 把 Mod 复制/解压到 Timbre 的 `mods_root`；
2. `rescan` + `describe_library` 让 Timbre 写 `overtone.mod.toml` 并更新索引；
3. 当游戏配置 `enable_on_import=true` 时，通过 Timbre 原生
   `set_mod_states {ids:[新 id], enabled:true}` 把新 Mod 写入
   `overtone.profile.toml`（原生写文件、原生递增 `serial`）；
4. Overtone 的 `LibraryWatch` 检测到 `overtone.profile.toml` 变化 → reload worker
   重读 library/profile → `read; swapping` → Home/Wardrobe 与绘制计划同步刷新。

启动器不需要、也不应该自己手写 `overtone.profile.toml`、自己改 `serial` 或注入
按键；全部通过 Timbre 原生 IPC 完成。

### 1.4 目标链路

```text
启动器拖入 / 导入 Mod
  -> archive + mod_installer 落盘到 Timbre mods_root（已有）
  -> Timbre rescan -> describe_library -> rescan（已有）
  -> [新增] Timbre mod_index 找出本次落入的新 Mod id（按落盘路径匹配）
  -> [新增] 读取 Timbre 游戏配置 enable_on_import（默认 true）
  -> [新增] set_mod_states(new_ids, enabled=true)  # 原生写 profile，serial 递增
  -> [新增] 记录热同步结果（ids、serial 前后、耗时、错误）
  -> Overtone LibraryWatch 自动 reload（实测 Present swap 约 1–2ms）
```

游戏未运行时也执行同样的 profile 更新：下次启动游戏直接加载新 Mod，不增加额外分支。

---

## 2. 实施方案

### 2.1 新模块 `core/overtone_hot.py`（纯逻辑、可单测）

新增一个独立的热同步模块，避免把逻辑散落在 `app.py` / `mods_window.py`：

```python
@dataclass
class HotSyncReport:
    installed_targets: list[str]       # 本次落盘的相对/绝对目标
    matched_mod_ids: list[int]         # mod_index 中匹配到的新 Mod id
    enabled_ids: list[int]             # 实际调用 set_mod_states 的 id
    enable_on_import: bool
    profile_updated: bool              # set_mod_states 是否产生变化
    reason: str = ""                   # 未启用/跳过时的简短原因
    error: str = ""                    # 热同步错误（不使安装失败）
```

核心函数：

- `timbre_game_config(service_or_path) -> dict`：读取 Timbre 的
  `games/wuwa/config.json`（`enable_on_import`、`mods_root`）；无法读取时默认 `True`；
- `match_imported_mod_ids(service, targets: list[Path]) -> list[int]`：
  - 调用 `service.mod_index()` 得到 `[{id, path, folder_name, enabled, ...}]`；
  - 将落盘目标目录（`library / relative`）与 `mod_index.path` 规范化后匹配：
    - 精确匹配目标目录；或
    - 目标目录是 Mod 根路径的父目录（多根包如 `不归孤军-信念/sheath` 与
      `mod_index.path` 位于其下）；或
    - `mod_index.path` 是目标目录本身（普通单根包/心月狐 JASM 包）；
  - 去重并按 id 排序；匹配不到时返回空列表（只记录告警，不影响文件已安装事实）；
- `hot_sync_after_install(service, library_root, targets, game_config=None) -> HotSyncReport`：
  1. 读取 `enable_on_import`（默认 true）；
  2. 匹配新 Mod id；
  3. 若 `enable_on_import` 且存在**尚未 enabled** 的 id（或需要确保在 profile 中），调用
     `service.set_mod_states(ids, True)`；返回 `plan.changed.rows` / `plan.steps` 长度用于
     判断是否写入 profile；
  4. 若 `enable_on_import=false`：不主动启用；记录 `reason="enable_on_import=false"`。
     仍调用一次 `service.rescan()`/描述流程确保库已更新；后续真实游戏验收确认 Home
     是否仍会因库目录变化刷新（若不会，再按需求增加“只刷新 serial”的 fallback，但必须
     走原生能力，不手写 profile）。
  5. 任何异常只写入 `report.error` 与 `startup_log`，不把已成功落盘的安装改写为失败
     （状态栏显示“已安装 N 个 Mod；Overtone 热同步失败：…”）。
- 可选 `wait_for_overtone_reload`：游戏运行时读取 `%LOCALAPPDATA%/Overtone/wuwa/overtone.log`
  的新增片段，等待 `event=load serial=` 或超时 3s，用于日志/UI 报告（不阻塞安装完成）。

### 2.2 接入安装入口

- `app.install_dropped_mods`：
  - 在 `install_dropped` 返回后，记录本次 `report.installed + report.replaced` 对应的
    绝对目标路径（`library/relative`）；
  - 保持现有原生导入顺序 `service.rescan()` → `describe_library()` → `rescan()`；
  - 随后调用 `hot_sync_after_install(service, library, targets, game_config)`；
  - `report.to_dict()` 增加 `hot_sync` 字段（不含密码等敏感信息）；
  - 日志：`app: 拖入安装热同步 ids=[...] enabled=[...] profile_updated=... error=...`。
- `gui/mods_window.py` 的 `_native_import`（“Timbre 导入”按钮）：
  - 导入完成后同样对本次新出现/已描述且未启用的 Mod 执行 `hot_sync_after_install`
    （以 `mod_index` 中本次新增或 `describe written>0` 的 id 为候选，默认按
    `enable_on_import` 启用）；
  - Banner 显示“已同步到 Overtone”，失败只警告不阻断。
- `set_mod_states` 启停路径（现有 `_native_toggle` / `_native_apply_all`）：
  - 已是 Timbre 原生写 profile，无需改逻辑；补充真实游戏验收确认 toggle 也热更新。
- 不修改 Overtone/Overtone.settings、不写 `overtone.profile.toml`、不调用旧
  `OvertoneModWatcher` / `OvertoneModLibrary` 热同步，不启用旧后台桥接（保持原生模式
  关闭旧路径）。

### 2.3 与旧逻辑/桥接的边界

- 原生模式 `overtone_native_backend=true` 下，`ensure_overtone_bridge()` 不启动后台桥接；
  本次不恢复它，避免壳子与 Timbre 抢写 profile。
- 不修改 `overtone_mods.sync_from_prefix` 等旧实现，只保留在 `overtone_native_backend=false`
  回退分支。
- 如果 Timbre 当前进程/`mod_index` 调用失败：安装结果仍以文件落盘为准，UI 明确显示
  “Timbre 热导入/热同步失败”，不吞掉错误。

### 2.4 日志与可诊断性

新增/更新日志点（全部中文，敏感信息无）：

- `app: 拖入安装热同步 targets=[...] ids=[...] enable_on_import=true changed=N error=...`
- `app: 拖入安装 installed=... errors=...`（保留）
- Overtone 自身日志继续由运行时写：
  `the library moved: overtone.profile.toml` → `profile moved` → `swap` → `event=load serial=...`

---

## 3. 单元测试计划

新增 `tests/test_overtone_hot.py`（或扩展 `test_mod_installer.py`）：

1. `match_imported_mod_ids`：
   - 单根 Mod 路径精确匹配；
   - JASM 包/多根包的父目录匹配（`library/Pack` 对上 `library/Pack/Sub`）；
   - 多个新目标、重复路径、大小写/规范化；
   - 不匹配时返回空、不抛异常。
2. `hot_sync_after_install`：
   - `enable_on_import=true` 且新 id 未启用 → 调用一次
     `set_mod_states(ids, True)`，report `profile_updated=True`；
   - 新 id 已启用 → 不重复调用（或按实现记录 skipped）；
   - `enable_on_import=false` → 不调用 set_mod_states；
   - `mod_index` 抛异常 / 服务为 None → `report.error` 记录，不抛；
   - `set_mod_states` 抛异常 → `report.error` 记录，不抛。
3. `app.install_dropped_mods`：
   - 更新现有 `AppInstallTests` 的 fake service 增加 `mod_index`/`set_mod_states` 并断言
     调用顺序 `rescan -> describe -> rescan -> mod_index -> set_mod_states`；
   - 没有 `mod_index` 的旧 fake service 仍能走通（容错，不破坏既有 474 测试）；
   - 报告 `to_dict()` 有 `hot_sync` 且不包含敏感字段。
4. `ModsPage._native_import` 的热同步行为（mock service）。

---

## 4. 真实启动游戏验收（必须执行）

### 4.1 环境

- 使用真实游戏目录 `F:\Wuthering Waves\Wuthering Waves Game` 与真实 Overtone 库
  `F:\XXMI\WWMI\Mods`（游戏内 Overtone 只认这个库）。
- 验收前备份 `F:\XXMI\WWMI\Mods\overtone.profile.toml` 到 `.diag/`；同时备份
  `com.timbre.app/games/wuwa/config.json`。
- 如磁盘空间不足，先清理本仓库 `.diag` 测试用临时目录（此前已清理 2.8G，使游戏可启动）。
- 真实游戏启动：
  - 通过启动器/Timbre 原生 `play_game` 启动游戏；若 wrapper 触发 5.86GB 补丁而
    `--overtone-direct` 只需小补丁，则按游戏实际可用路径启动；记录实际使用的命令/日志。
  - 等待 `Client-Win64-Shipping.exe` 启动，确认 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log`
    出现本次 `=== run started ... by overtone 26.1223.0 ... process <pid> ===` 与
    `event=load serial=660` 等启动加载记录。
  - 进入游戏世界（或至少让 Overtone overlay 可打开；如可登录则进入能打开 Home 的界面）。

### 4.2 验收步骤

1. 在运行中的游戏内打开 Overtone Home/Wardrobe 面板（默认 `OverlayKey=Home`；用管理员
   权限的输入助手向游戏窗口发送 Home 键，绕开 UIPI），截图记录“新增前”；
2. 启动/保持真实启动器窗口（`py -3.12 run.py`，正常真实 `%APPDATA%`，不覆盖真实游戏
   库以外的文件）；确认隐藏 Timbre 已启动；
3. 在启动器中新增一个真实的**测试 Mod**（临时文件夹/zip，例如只含合法 `mod.ini` 的
   `HotReloadProbe`，复制到库前确认 Timbre 可描述）；通过真实拖放到启动器窗口或等价
   的启动器内导入路径触发 `install_dropped_mods`；
4. 观察：
   - 启动器状态：已安装 → 正在通过 Timbre 导入 → 已同步到 Overtone；
   - 库中出现 `HotReloadProbe/overtone.mod.toml`；
   - `overtone.profile.toml` 的 `serial` 递增且 `[drawn]` 出现新 id；
   - `overtone.log` 出现 `the library moved: overtone.profile.toml` →
     `profile moved; ... swapping` → `event=load serial=<新>`；
   - 打开/刷新 Home/Wardrobe 截图，新 Mod 出现在列表（必要时由 Overtone 原生 Home
     面板触发读库，但不需要重启游戏）。
5. 关闭游戏与启动器；清理测试 Mod 目录，恢复验收前备份的 `overtone.profile.toml` 与
   Timbre 游戏配置；确认真实库中其他 Mod 未变化。

### 4.3 额外回归验收

- 游戏运行中在启动器 Mod 管理页启用/停用已存在的 Mod（`set_mod_states`），确认
  Overtone 日志 reload 且 Home 同步；
- 游戏未运行时拖入新 Mod：下一次启动游戏后 Home 显示新 Mod；
- 多条新增/多根包（`不归孤军-信念.exe` 已解析为 `sheath`/`sword` 两个根）热同步 id
  匹配正确；
- 真实启动器进程退出后无遗留隐藏 Timbre / 7z / 临时目录。

---

## 5. 风险与处理

| 风险 | 处理 |
|---|---|
| 新 Mod 被 Timbre 描述但 `mod_index` 的 path 规范不一致（大小写、长路径、斜杠） | 统一 `Path.resolve()`/normcase 比较，并同时按相对路径从 `library_root` 匹配 |
| 新 Mod 是多根包（`heart/Alter`、`sword` 等） | 目标目录可能是父目录，按“目标目录包含 mod 根”双向匹配 id |
| `enable_on_import` 为 false | 不主动启用；记录原因并真实游戏确认 Home 是否仍刷新；必要时只请求原生 `rescan`/刷新，不手写 profile |
| Timbre `set_mod_states` 在游戏运行中失败 | 捕获并保留文件安装结果；日志明确记录热同步失败，UI 提示；用户可重新点导入/重启游戏 |
| Timbre 被其他隐藏实例/更新检查锁占用 | 继续使用 `native_mods_root` 轻量路径；热同步作为安装后置步骤，失败不逆转安装 |
| 真实游戏首次启动需要大版本更新/磁盘空间 | 记录当前阻塞；按游戏允许的最小更新/直启路径继续，验收前清理测试临时文件；不得伪称已进入世界 |
| 旧桥接/旧 watcher 与原生争写 profile | 原生模式保持不启动旧桥接，不改旧回退路径 |

---

## 6. 参考位置

- `src/wuwa_dx12_launcher/app.py`（`install_dropped_mods`、`ensure_overtone_bridge`）
- `src/wuwa_dx12_launcher/gui/mods_window.py`（`_native_import`、`_native_toggle`）
- `src/wuwa_dx12_launcher/core/mode_service.py`（`native_mods_root`、`native_mod_service`）
- `src/wuwa_dx12_launcher/core/timbre_service.py`（`rescan` / `describe_library` /
  `mod_index` / `set_mod_states` / `game_config`）
- `src/wuwa_dx12_launcher/core/overtone_mods.py`（旧回退 `sync_from_prefix`）
- `data/logs/startup.log`、`%LOCALAPPDATA%\Overtone\wuwa\overtone.log`、
  `%LOCALAPPDATA%\Overtone\timbre.log`、`F:\XXMI\WWMI\Mods\overtone.profile.toml`
- Overtone 二进制：`.build/payload/overtone/overtone-dxgi.dll`
  （REA `inspect_pe_imports` 确认 `ReadDirectoryChangesW`；字符串含 `LibraryWatch`/`Reload`）

---

## 7. 实际验收记录（2026-12-26）

### 7.1 环境与启动

- 真实游戏目录 `F:\Wuthering Waves\Wuthering Waves Game`，真实 Overtone 库
  `F:\XXMI\WWMI\Mods`，Overtone 26.1223.0（proces 24232）。
- 先通过原生 Timbre `play_game` 启动：wrapper 触发 5.86GB 补丁下载；随后使用
  `--overtone-direct` 直启客户端（`Client-Win64-Shipping.exe`）进入游戏加载界面。
  游戏启动后 `wuwa/overtone.log` 写入：
  `=== run started 2026-12-26 17:47:45 by overtone 26.1223.0 in Wuthering Waves, process 24232 ===`，
  并完成 `library 7 mods drawn ... | event=load serial=660 says=seen`。
- 客户端在标题界面提示需更新 4.12GB（实测下载速度约 100–250KB/s，未等待完成）；
  但 Overtone 已注入且 Home/Wardrobe 面板（`OverlayKey=Home`）可在标题/更新界面上正常打开，
  因此验收在**真实运行的游戏进程 + 已打开的 Overtone Home 面板**上完成。未进入游戏世界，
  原因是官方客户端强制更新带宽不足（如实记录，不伪称已进入世界）。

### 7.2 热同步实测

1. 打开 Overtone Home 面板（初始显示 Aemeath 的已有 Mod），截图
   `.diag/game-home-elev3.png`；
2. 在真实 `%APPDATA%` 下打开真实 `AppWindow` 启动器（不覆盖库外数据），调用真实
   `LaunchPage.on_drop_paths` 拖入路径，安装测试夹具
   `.diag/hot-fixture/HotReloadProbe`（仅复制真实 `mod.ini`，Timbre 可描述）；
3. 启动器日志（`data/logs/startup.log`）：

   ```text
   18:00:18.281 INFO [pid 27052] mod-installer: HotReloadProbe 完成 installed=1 replaced=0 errors=0
   18:00:23.321 INFO [pid 27052] app: 拖入安装热同步 targets=['F:\XXMI\WWMI\Mods\HotReloadProbe'] ids=[1261] enabled=[1261] enable_on_import=True profile_updated=True skipped=- error=-
   18:00:23.321 INFO [pid 27052] app: 拖入安装 installed=1 replaced=0 skipped=0 errors=0 paths=[...]
   ```

4. `overtone.profile.toml` 由 `serial = 660` 变为 `serial = 661`，`[drawn]` 写入新
   id `18f4c56cf729ca5c0000`；
5. `overtone.log` 实时出现：

   ```text
   18:00:23:309 DEBUG reload   the library moved: overtone.profile.toml
   18:00:23:341 INFO  reload   the profile moved; the mods it adds read, those it stops leaving, swapping
   18:00:23:344 INFO  library  7 mods drawn from F:\XXMI\WWMI\Mods, chosen by the profile | event=load serial=661 says=seen
   ```

6. 把游戏窗口重新置于前台（无需重新按 Home）截图 `.diag/hot-after-game.png`：
   Home 面板从原有 Aemeath Mod **即时切换为新增 `HotReloadProbe`**，说明运行中的
   Overtone 已完成热重载并刷新 Home 面板。
7. 测试后已关闭游戏/启动器进程，删除 `F:\XXMI\WWMI\Mods\HotReloadProbe`，
   恢复验收前备份的 `overtone.profile.toml`（serial 660）、Timbre 游戏配置以及
   启动器 `overtone_start_client_directly=false`；未清理/改动真实用户其他 Mod。

### 7.3 单元与回归测试

- `py -3.12 run_tests.py`：480 个测试通过。
- GUI smoke 测试通过并正常退出。

