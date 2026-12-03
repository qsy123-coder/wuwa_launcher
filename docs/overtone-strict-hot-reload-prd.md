# Overtone DX12 严格热更新 PRD

- 文档版本：v1.0
- 日期：2026-12-01
- 目标平台：Windows 10/11 x64
- 关系：本文档只解决「JASM 浮窗做 Mod 管理、Overtone 只负责 DX12 启动」这条链路上的热更新问题；不改变 DX11/DX12 现有启动逻辑。
- 依据：`docs/wuwa-triple-coexist-prd.md`、Overtone 运行时日志、Timbre 26.1114.0 实测。

## 0. 已确认的需求决策

| # | 决策 | 用户选择 |
|---|---|---|
| D1 | Timbre「游戏运行中拒绝入库」的处理 | **运行时内存 patch**：Timbre 以挂起方式启动，hook 其进程扫描辅助函数（`+0xB728CD`）返回 0，并把入世界检测调用（`+0x192B18A`）改成 `xor eax,eax; nop`；磁盘上的 timbre.exe 不动 |
| D2 | 后台热更新进程的生命周期 | **独立隐藏后台进程**：随 Overtone 启动拉起，游戏退出后自动结束；关闭启动器窗口不影响 |
| D3 | 「严格热更新」时延口径 | **勾选/取消/删除 ≤ 2 秒；新增 ≤ 15 秒**（新增包含 Timbre 导入耗时） |
| D4 | 是否修改 JASM 仓库 | **不改 JASM**：启动器侧监视 Mods 目录；JASM 浮窗继续独立发版 |
| D5 | 入世界后 Timbre 自动 intake 停住 | **直接驱动 Timbre 自身 IPC**：用 WebView2 DevTools 端口调用 `describe_library`（带 `timbre-game: wuwa` 头）；日志等待仅作回退 |

---

## 1. 背景与问题

### 1.1 当前链路

1. 玩家用启动器点「DX12 Overtone」启动。
2. Overtone 以 `dxgi.dll` + `d3d12.dll` 注入游戏，只画 `overtone.profile.toml` 中 `[drawn] selected` 列出的 Mod。
3. Mod 的增删和勾选全部发生在 **JASM 浮窗（Ctrl+Alt+J）**：
   - 勾选/取消勾选：把 Mod 文件夹改名加/去 `DISABLED_` 前缀，并给游戏发 F10；
   - 删除：把 Mod 文件夹移入 Windows 回收站，并给游戏发 F10；
   - 安装：把 Mod 解压到 JASM 配置的 `ModsFolderPath`。
4. Overtone 不按文件夹前缀画 Mod，只认 profile 的 `id`；新 Mod 还必须先被 Timbre 写入 `overtone.mod.toml` 才会出现在 Home 面板。

### 1.2 现有实现

- `core/overtone_mods.py`：
  - `OvertoneModLibrary.sync_from_prefix()` 按文件夹前缀重写 profile；
  - `OvertoneModWatcher` 在**启动器 GUI 进程内**每 1 秒轮询一次并同步；
  - 写入采用临时文件 + `os.replace`，带 mtime 重试和 `.overtone/backups` 备份。
- `core/overtone_import.py` / `core/overtone_shadow.py`：
  - 启动前用影子库跑 Timbre 导入；
  - 游戏运行中检测到未描述 Mod 时，直接提示「重启 Overtone」，不再尝试。
- `app.py`：
  - `OvertoneModWatcher` 只在 `window.mainloop()` 期间存在；窗口关闭即停止；
  - 自动导入只在启动游戏前执行一次。

### 1.3 实测证据

**Overtone 自身会热重载库（无需 F10）**，来自 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log`：

```
settings, in full: ... Watch=1 ... OverlayKey=Home ... ReloadKey=F10 ...
library  3 mods drawn from F:\XXMI\WWMI\Mods, chosen by the profile | event=load serial=68 says=seen
reload   the library moved: overtone.profile.toml
reload   reading the library
reload   read; swapping
library  ... event=load serial=67 says=seen
reload   the library moved: character\aemeath\...
reload   read the library: a file moved that the plan was not built from
```

结论：
- profile 文件变更 → Overtone 立即重载并重建绘制列表；
- Mod 文件夹内文件变化 → Overtone 也会重载；
- 因此「JASM 改名 + 启动器改 profile」这条桥只要**写到盘上**就能生效，不需要再给游戏发按键。

**Timbre 的游戏检测是进程名匹配**，实测（Timbre 26.1114.0，隔离 `APPDATA`/`LOCALAPPDATA`，影子库）：

| 场景 | 结果 |
|---|---|
| 同时运行名为 `Client-Win64-Shipping.exe` 和 `Wuthering Waves.exe` 的假进程，**未 patch** | 启动后只到 `install took the library`，不进入 `intake taking in` |
| 改为 patch `CreateToolhelp32Snapshot` 的 IAT | 能工作（`1 described ... ms=1961`），但偶发启动卡死：该 API 还被单实例/其他检查使用，整体替换会让某些启动在等一个不存在的“第二个实例” |
| **最终方案**：挂起阶段只改写嵌入式 wuwa 配置的 `start` 和 `client` 两个值 | 两个假进程同时在跑时仍 `intake took 1 drops in: 1 described ... ms=822`；连续多次复测稳定 |

Timbre 的拒绝文案在二进制中为：

```
the game is running. Close it first. Not taken:
The game is running, or a download or a share is going.
```

嵌入式配置里参与匹配的两行是：

```toml
start  = "Wuthering Waves.exe"
client = "Client/Binaries/Win64/Client-Win64-Shipping.exe"
```

在 `CREATE_SUSPENDED` 阶段把两个引号内的值等长替换成 `zzz...`，再 `ResumeThread`。Timbre 解析配置后得到的是不存在的进程名，自然匹配不到游戏；而进程枚举本身没有被破坏，其他检查照常工作。写入只落在子进程的私有映射页，`timbre.exe` 的磁盘内容与哈希不变。

**实测边界**：必须在挂起状态、`ResumeThread` 之前改写；`Resume` 之后写会与配置解析抢跑，偶发失效。字符串使用等长替换，避免改动 TOML 的偏移。

---

## 2. 目标 / 非目标

### 2.1 目标

| ID | 目标 | 验收 |
|---|---|---|
| G1 | JASM 浮窗勾选/取消勾选，Overtone Home 热更新 | 游戏内完成，≤ 2 秒体现在 Home 的已绘制列表 |
| G2 | JASM 浮窗删除 Mod，Overtone Home 热更新 | 游戏内完成，≤ 2 秒从 Home 消失；回收站可恢复 |
| G3 | JASM 浮窗安装新 Mod，游戏内完成描述与上屏 | 新 Mod 出现在 Home，常规 ≤ 15 秒 |
| G4 | 关闭启动器窗口后仍生效 | 只开游戏、启动器已退出时，G1–G3 仍然成立 |
| G5 | 不修改 JASM 仓库 | JASM 可独立升级，无需同步发版 |
| G6 | 不修改磁盘上的 timbre.exe | 只在被启动的 Timbre 进程内改写两个游戏名字符串；Overtone/Timbre 升级不受影响 |
| G7 | 失败可诊断、可回滚 | profile 有备份；日志含「谁触发、改了哪个 id、耗时、失败原因」；失败不破坏原 profile |

### 2.2 非目标

- 不把启动器变成 Mod 管理器；启动器里的 Mod 管理窗口在 Overtone 模式下不是主入口，本次不改其交互。
- 不保证 Timbre 无法描述的辅助 Mod（RabbitFX/UID 等）出现在 Home。
- 不处理「游戏不是由启动器启动」的场景（没有桥接进程，按现状等下次启动）。
- 不在运行中热替换 Mod 的贴图/模型内容；本次只保证 **增、删、勾选、取消勾选** 四类操作。
- 不修改 Overtone 自身的 Home 面板快捷键与绘制逻辑。

---

## 3. 用户故事

1. 玩家在游戏里打开 JASM 浮窗，勾选一个已装好的角色 Mod → 2 秒内 Overtone Home 出现该 Mod，角色外观立即变化。
2. 玩家取消勾选 → 2 秒内 Home 消失，角色恢复原样。
3. 玩家在浮窗点删除 → 2 秒内 Home 消失；误删可从回收站恢复，下次勾选后重新出现。
4. 玩家在浮窗拖入新 Mod → 15 秒内 Home 出现；无需退出游戏，也无需重开启动器。
5. 玩家启动游戏后直接关掉启动器窗口 → 上述操作仍然有效。
6. 玩家把网线拔掉 / 磁盘卡顿 → 只影响新增 Mod 的速度，勾选和删除仍然 ≤ 2 秒。

---

## 4. 方案设计

### 4.1 总体结构

```
WuWaLauncher.exe / run.py
  ├─ GUI（可关闭）
  └─ OvertoneLauncher.launch()
        └─ 游戏进程出现后 spawn：
             WuWaLauncher.exe --overtone-bridge --library <Mods> --game-pid <pid>
             （隐藏、无控制台、独立进程组；游戏退出后自行结束）

overtone_bridge（隐藏子命令）
  ├─ 单实例：命名互斥体 + 锁文件
  ├─ 轮询监视 Mods 树（默认 0.4s）
  ├─ 变化稳定确认（两次快照一致）后：
  │    ├─ sync_from_prefix()  → 原子重写 [drawn]，serial+1
  │    └─ 未描述 Mod → TimbreGuard.shadow_intake()
  │           ├─ 硬链接影子库 + 隔离 APPDATA/LOCALAPPDATA（复用 overtone_shadow）
  │           ├─ 挂起阶段改写嵌入式 start/client 游戏名
  │           ├─ 等待 intake 完成
  │           └─ 写回 overtone.mod.toml / .overtone
  └─ 再次 sync_from_prefix()，Overtone 自动重载
```

### 4.2 关键取舍

| 备选 | 为什么不选 |
|---|---|
| 只修现有 `OvertoneModWatcher`（留在 GUI 内） | 用户关掉启动器窗口就失效，正是当前「不严格」的主因之一 |
| 给游戏发 F10 触发重载 | 游戏以管理员权限启动，非提权进程发键会被 UIPI 拦截；且 Overtone 已自带库监视，发键没有必要 |
| 直接 patch payload 里的 timbre.exe | 改文件会破坏签名/固定哈希，Overtone 更新会覆盖，升级后必须重新打包；运行时 patch 与版本无关 |
| 游戏运行时直接让 Timbre 吃真实库 | Timbre 会整理并改写真实 profile，与 Overtone 自己的写入冲突；影子库隔离 + 只回写描述更安全 |
| 改变 JASM 让它调启动器 | 两个仓库强耦合，JASM 每次发版都要同步；文件监视已经足够覆盖 JASM 的所有落盘操作 |
| 自己生成 overtone.mod.toml | 需要解析 ini、识别角色/纹理/可选项，等价于重写 Timbre 的导入器，失败率和维护成本都不可接受 |

### 4.3 后台桥接进程

新增 `core/overtone_bridge.py`：

- 入口：`--overtone-bridge --library <dir> [--game-pid <pid>] [--interval 0.4]`，在 `cli.main()` 里先于 `Application()`/GUI 处理，避免触发单实例互斥体和提权重启。
- 生命周期：
  - 启动后等待游戏进程出现（`client-win64-shipping.exe`/`wuthering waves.exe`）；
  - 游戏退出后再跑一轮收尾同步（处理退出前最后一次操作），然后退出；
  - 最长空闲 12 小时自动退出，防止孤儿进程。
- 单实例：`Global\WuWaOvertoneBridge.<library-hash>` 命名互斥体；重复启动直接退出。
- 触发源：轮询快照（路径、文件夹名、`overtone.mod.toml` 是否存在、目录/元数据 mtime）。不引入 `watchdog` 依赖；现有代码已经证明每秒扫描目录足够便宜。
- 稳定确认：新增/变化的 Mod 根需要**连续两次快照一致**才进入 Timbre 导入，避免 JASM 解压中途被描述。

### 4.4 勾选 / 删除（≤ 2 秒）

复用 `OvertoneModLibrary.sync_from_prefix()`：

- 轮询间隔默认 0.4s，稳定确认 0.4s，一次 profile 写入 + Overtone 重载通常 < 1.5s。
- 批量操作合并：JASM 单选模式会先禁用旧 Mod 再启用新 Mod，两次 rename 落在同一个稳定窗口内只写一次 profile。
- 删除：文件夹消失 → 对应 id 从 `[drawn]` 移除。`sync_from_prefix()` 已实现「文件夹消失就删条目」，但必须保留当前保护：库根目录整体消失时跳过，绝不写空 profile。
- 写入冲突：Overtone 自己也可能写 profile（Home 面板操作）。新增 Windows 共享冲突重试：
  - 捕获 `PermissionError`/`OSError(winerror=32/33)`，退避 50/100/200/400/800ms，最多 2 秒；
  - 每次写前重读并比较 mtime/size/serial，被抢先修改就基于新内容重算；
  - 2 秒仍失败：记录 `profile_busy`，保留旧 profile，下一轮继续，不抛出到 UI。

### 4.5 新增 Mod（≤ 15 秒）：TimbreGuard + DevTools describe

游戏进世界后，Timbre 的自动 intake 会停在 `found its install`：渲染线程已经在画，后端不再触发自动入库；但同一个后端仍然响应它自己的 IPC `describe_library`。因此把「等日志」换成「直接驱动后端」：

1. **隐藏游戏窗口**：提权桥接用 `ShowWindow(SW_HIDE)` 真正隐藏游戏主窗口（按面积选最大的可见窗口，排除 `MainDialog` 这类小对话框；最小化仍带 `WS_VISIBLE`，游戏还会自己恢复），每 0.4 秒重新隐藏；描述结束后 `SW_SHOW + SW_RESTORE` 恢复。
2. **在中完整性 worker 里启动 Timbre**：WebView2 不支持提权进程，提权桥接 spawn 出的 Timbre 不会创建浏览器进程/DevTools 端口。桥接复制 `explorer.exe` 的中完整性令牌，用 `CreateProcessWithTokenW` 启动 `launcher --timbre-worker <request.json>`；worker 在非提权进程里：
   - 对提权桥接创建的一次性影子库执行 `icacls /grant:r <user>:(OI)(CI)F` 与 `/setintegritylevel (OI)(CI)M`（否则中完整性进程写不进影子库）；
   - Frida spawn Timbre（环境变量指向影子库的 `APPDATA`/`LOCALAPPDATA`），hook `timbre.exe+0xB728CD` 进程扫描返回 0，把 `timbre.exe+0x192B18A` 的 `call qword ptr [rax+0x28]` 改成 `xor eax,eax; nop`；
   - 原「改写嵌入式 start/client 进程名」路径保留为 Frida 不可用时的回退。
3. **打开 DevTools / 调用 describe_library**：子进程环境追加
   `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=<空闲端口>`；
   轮询 `http://127.0.0.1:<port>/json`（上限 90 秒），找到 `http://tauri.localhost/` 页面；用内置最小 RFC 6455 客户端连上页面 WS，`Runtime.evaluate` 执行
   `window.__TAURI_INTERNALS__.invoke("describe_library", undefined, { headers: { "timbre-game": "wuwa" } })`。
   - 页面/执行上下文未就绪、或启动导航断开连接时重连重试；
   - 结果 `{written, already, refused}`；`written | already > 0` 即可；worker 把结果写回 request 的 result 文件。
4. **收尾**：提权桥接读取 worker 结果；影子库由 `overtone_shadow` 写回 `overtone.mod.toml` 与 `.overtone/`；live 已有同内容文件时跳过重写（避免运行中的 Overtone 持有文件导致 WinError 32）；桥接随后 `sync_from_prefix()` 写 profile，Overtone 观察文件变化并在 Present 里热换（实测 4.0 ms）。随后恢复游戏窗口。
5. **回退**：隐藏游戏窗口失败（桥接权限不足）时记录明确警告并回退最小化；中完整性 worker 启动失败（explorer 令牌不可用等）时退回进程内路径；DevTools 不可用（端口被占、Timbre 版本变化、页面未出）时，退回监听 `timbre.log` 的旧路径；游戏未运行时旧路径本来就快。

其余沿用 `overtone_shadow.py`：

- 只为「本次新增/变化且未描述」的 Mod 建影子库（硬链接优先、同卷失败再复制）；
- `vault_pass` 已经把同内容描述恢复出来的 Mod 不再排队（pending 以文件系统为准，不信旧快照）；
- 写回后再同步 profile，Overtone 自动重载。

### 4.6 启动器侧改动

- **界面一打开就拉起桥接**（`Application.ensure_overtone_bridge`，`window.after(900)`），不再等 `launch()`：
  - 冻结版：`[sys.executable, "--overtone-bridge", ...]`；
  - 源码版：`[sys.executable, run.py, "--overtone-bridge", ...]`；
  - `CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`，不接管 stdout。
- 桥接启动时 `game_pid=0`，用 Toolhelp 快照按名字找 `Client-Win64-Shipping.exe` / `Wuthering Waves.exe`，找到后锁住 pid；最长等 12 小时。这样游戏无论是本启动器、官方启动器还是 JASM 启动的都能接上。
- `OvertoneLauncher.launch()` 仍会调用一次，但先检查 `bridge_is_running()`，已在运行就跳过。
- GUI 内 `OvertoneModWatcher` 在 Overtone 模式停用（桥接独占 profile）。
- 启动前的一次性 `sync_overtone_mods()` 与 Timbre 自动导入保留（用于「游戏未运行」时的快速路径）。

### 4.7 配置与命令行

`config.py` 新增：

| 键 | 默认 | 说明 |
|---|---|---|
| `overtone_bridge` | `True` | 是否启动后台桥接进程 |
| `overtone_bridge_interval_ms` | `400` | 轮询间隔，允许 200–2000 |
| `overtone_intake_timeout_s` | `180` | 单次 Timbre 导入超时 |
| `overtone_bridge_idle_hours` | `12` | 孤儿进程自动退出 |

CLI 新增隐藏参数（不出现在帮助主列表或标为 `argparse.SUPPRESS`）：

```
--overtone-bridge
--bridge-library <path>
--bridge-game-pid <pid>
--bridge-interval-ms <int>
```

### 4.8 数据与接口变更

- `overtone.profile.toml`：结构不变；只改 `serial` 与 `[drawn] selected`。
- 新增日志事件（写 `startup.log` 与桥接自己的日志）：
  - `bridge: started library=... game=... pid=...`
  - `bridge: change +N -N ~N`
  - `bridge: profile written serial=old->new ms=...`
  - `bridge: intake start mods=[...]`
  - `bridge: intake done described=[...] ms=...`
  - `bridge: intake failed reason=...`
- 诊断包 `diag_bundle` 自动收集 `overtone-bridge.log`；其中包含每次 intake 的 patch 结果（`patched=['start','client']`）与耗时。

---

## 5. 边界与异常

| 场景 | 行为 |
|---|---|
| 游戏未运行就启动桥接 | 等待最多 120s；没等到就退出并记录 |
| 游戏退出时正在导入 | 停止等待、杀掉自己启动的 Timbre、保留影子目录，不写回半成品 |
| 用户自己开着 Timbre | 不杀用户进程；报 `timbre_busy`，等下一轮；用户关闭后自动继续 |
| Timbre 版本更新、嵌入式配置里找不到 `start`/`client` 行 | 报 `timbre_profile_missing`，不启动导入；勾选/删除不受影响 |
| 字符串改写失败（读值与原值不符/权限不足） | 记录具体 label 与 RVA；本轮导入失败，不运行未打补丁的 Timbre |
| profile 被 Overtone 占用 | 2 秒退避重试；失败则保留旧文件，下一轮再来；不弹错误对话框 |
| 库根目录消失/盘符卸载 | 跳过整轮，绝不把 `[drawn]` 写成空数组 |
| Mod 目录正在解压 | 连续两次快照一致才处理；不同就继续等 |
| Mod 被 JASM 删除后 Overtone 仍持有句柄 | profile 先移除条目，Overtone 停止绘制；文件夹删除由 JASM/回收站负责 |
| 同一 Mod 反复增删 | 每次都以最后一次快照为准；profile 写入幂等 |
| 辅助 Mod（Timbre 无法描述） | 记录 `not described` + 指纹，不每轮重试；指纹变化（重装/更新）后再试 |
| 启动器被强杀 | 桥接是独立进程，继续工作；游戏退出后自行结束 |
| 桥接被强杀 | 下一次启动器启动或下次启动游戏时重新同步 profile |
| 玩家用官服启动器绕过本启动器 | 无桥接；维持现状（下次用本启动器启动时同步） |

---

## 6. 验收标准（逐条勾选）

- [ ] 游戏内通过 JASM 浮窗勾选一个已描述 Mod，Overtone Home 在 2 秒内出现该 Mod。
- [ ] 游戏内通过 JASM 浮窗取消勾选，2 秒内 Home 消失。
- [ ] 游戏内通过 JASM 浮窗删除一个已勾选 Mod，2 秒内 Home 消失；回收站里能找到该文件夹。
- [ ] 游戏内通过 JASM 浮窗安装一个新 Mod，15 秒内 Home 出现；`overtone.mod.toml` 已写入真实 Mod 目录。
- [ ] 关闭启动器窗口后重复上述四项，结果不变。
- [ ] 游戏运行期间 `%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 出现对应的 `reload the library moved: overtone.profile.toml` / `event=load serial=...`。
- [ ] `startup.log` 能看到 `bridge: started`、`profile written`、`intake done` 三类记录。
- [ ] 手动把 `overtone.profile.toml` 设为只读后勾选：不崩溃，2 秒后日志有 `profile_busy`，恢复可写后下一轮成功。
- [ ] 拔掉 Mod 所在磁盘后：不写空 profile，Home 不变化。
- [ ] 杀进程测试：强杀桥接后游戏继续运行；重新启动启动器后 profile 自动恢复一致。
- [ ] 磁盘上的 `timbre.exe` SHA-256 与发布包一致（运行前后不变）。

---

## 7. 测试计划

### 7.1 单元测试（pytest）

- `test_bridge_snapshot.py`：快照 diff（新增/删除/改名/内容 mtime 变化）、稳定确认、库根消失保护。
- `test_bridge_profile.py`：Windows 共享冲突重试（mock `os.replace` 连续 `PermissionError(winerror=32)`）、mtime 被抢先修改时重算、serial 递增、备份生成。
- `test_timbre_guard.py`：
  - 嵌入式配置解析：在真实 timbre.exe 上找到 `start`/`client` 两行并算出 RVA；
  - 替换值与原值等长，且原值在写前会被校验；
  - 找不到配置行时抛 `timbre_profile_missing`；非 PE 返回空列表；
  - 宽字符环境块以双 NUL 结尾。
- `test_bridge_lifecycle.py`：单实例锁、游戏不存在超时、游戏退出收尾。

### 7.2 集成测试（无游戏）

- 用假的 `Client-Win64-Shipping.exe`（拷贝 `ping.exe` 改名）模拟游戏进程，验证：
  - 桥接能启动并保持；
  - 新建 Mod 文件夹 → 影子库导入 → 写回描述 → profile 更新；
  - 改名加 `DISABLED_` → profile 移除；
  - 删除文件夹 → profile 移除；
  - 杀假游戏进程 → 桥接退出。
- 用隔离的 `APPDATA`/`LOCALAPPDATA` 跑 Timbre，断言 patch 后 `intake took` 出现、未 patch 时不出现（复现本次 spike）。

**已执行结果（2026-12-01，假 `Client-Win64-Shipping.exe` + `Wuthering Waves.exe`，真实 Timbre 26.1114.0，临时库）：**

| 用例 | 结果 |
|---|---|
| 新 Mod（121 个文件）装入库并描述 | 3.8–4.3 秒出现在 profile |
| 勾选/取消（改名 `DISABLED_`） | 1.0–1.2 秒写回 profile |
| 删除 Mod 文件夹 | 1.0–1.2 秒移出 profile |
| **Timbre 正在导入时**做勾选/取消 | 关 1.0 秒、开 1.3 秒 |
| 连续两轮完整流程 | 全部 PASS，耗时稳定 |
| `timbre.exe` 运行前后哈希 | 不变（只在子进程映射页写入） |

### 7.3 E2E（真游戏，手动/脚本辅助）

- 启动 Overtone，进入游戏，打开 JASM 浮窗依次做勾选、取消、删除、安装；
- 每步记录 Home 变化时间戳与 `overtone.log` 对应行；
- 关闭启动器窗口后重复；
- 记录三次重复的耗时，验收按第 6 节。

---

## 8. 分期

| 期 | 内容 | 交付 |
|---|---|---|
| P0（已完成） | 可行性 spike：确认 Overtone 监听 profile；确认改写嵌入式游戏名能绕过 Timbre 检测（两个假进程同时在跑时 `1 described ... ms=822`）；确认镜像字符串必须在 `ResumeThread` 前写 | 本 PRD 第 1.3 节 |
| P1 | 后台桥接进程 + 生命周期 + 勾选/删除热同步 + profile 冲突重试 | G1/G2/G4 可验收 |
| P2 | TimbreGuard（挂起阶段游戏名改写）+ 影子库新增 Mod + 写回 | G3 可验收 |
| P3 | 诊断、单实例、异常处理、配置项、测试补齐 | G7 可验收 |
| P4 | 移除对话框里的「重启 Overtone」提示，更新 README/使用说明 | 文档一致 |

---

## 9. 风险与回滚

### 9.1 风险

| 风险 | 影响 | 处理 |
|---|---|---|
| 游戏/杀软把「改写 timbre 进程内存」当成可疑行为 | 可能拦截桥接或 Timbre | 只写两段等长字符串、不注入 DLL、不改磁盘文件；失败时新增 Mod 退化为「下次启动生效」，勾选/删除不受影响 |
| Timbre 后续版本改动嵌入式 wuwa 配置 | 找不到 `start`/`client` 行 | 按完整行字节查找，不按固定偏移；写前校验原值；找不到就明确报错并跳过新增导入 |
| 未来 Timbre 的检测改用其它字段 | 游戏名改写失效，intake 被拦 | 日志出现 `the game is running`，本轮新增失败但不影响勾选/删除；更新 guard 的匹配行即可 |
| Overtone 自己改 profile 与桥接写入冲突 | profile 短暂不一致 | 读-改-写 + mtime/serial 校验 + 退避重试；保留 `.overtone/backups` 最近 30 份 |
| 桥接进程成为孤儿 | 占资源 | 游戏退出后收尾一次即退出；12 小时空闲上限；下次启动先杀同库的旧桥接（仅限本程序创建） |
| 轮询在超大 Mod 库上耗时 | CPU 抖动 | 只 stat 目录与 `overtone.mod.toml`，不遍历文件内容；默认 0.4s，可配置到 2s |

### 9.2 回滚

- 配置 `overtone_bridge = false`：启动器不再拉起桥接；GUI 内旧 watcher 继续可用（如保留）。
- 运行时：结束 `WuWaLauncher.exe --overtone-bridge` 进程即可；游戏与 Overtone 不受影响。
- profile：从 `<库>/.overtone/backups/overtone.profile.toml.*` 恢复最近一份。
- 代码：P1/P2 分两个提交，可单独 revert；不修改 timbre.exe，无需恢复二进制。

---

## 10. 未决问题

1. 启动器 GUI 内的旧 `OvertoneModWatcher` 在 Overtone 模式下是否直接停用？（建议停用，避免双写；由桥接进程独占。）
2. 桥接日志是并入 `startup.log` 还是单独 `bridge.log`？（建议两者都写：status 进 startup，细节进 bridge。）
3. 新增 Mod 时是否需要在 Overtone Home 里显示「正在导入」？（Overtone 面板由 Overtone 自己绘制，本启动器只能通过日志提示；建议启动器托盘/状态栏提示，不改 Overtone UI。）
