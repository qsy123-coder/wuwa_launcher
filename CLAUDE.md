# CLAUDE.md — 项目上下文与工程规范

> 本文件是 wuwa_launcher 仓库的入口与长期规则，适用于本仓库的所有会话。
> 细节、历史设计与版本说明已拆分到 `README.md`、`docs/`（见文末索引）；
> 本文件与旧笔记冲突时以本文件和最新实测为准。

---

## 1. 固定规则（用户定的，必须遵守）

### 1.1 每次任务完成后自行提交并推送

- **每次完成任务后必须提交并推送**（参考其它项目工作流，无需每次先问）：
  只 `git add` 本次任务相关的文件 → `git commit`（提交信息末尾带
  `Co-Authored-By: Claude Code <noreply@anthropic.com>`）→ `git push origin <当前分支>`。
- 禁止提交 `data/`、`dist/`、`.build/`、`.diag/`、日志、截图、媒体、备份、本地密钥或大文件
  （已在 `.gitignore`）；不要把无关的未提交改动一并提交。
- 只有用户明说「先别提交 / 先别推送 / 不要推」时才停下等待。
- 创建/更新 PR、上传 Release 资产、`force-push`、打 tag 等高风险远端动作仍需用户明确指示。

### 1.2 开发新功能必须先建分支

- 动手改代码前先建分支，再写第一行：
  - 新功能：`git switch -c feat/<简述>`
  - 缺陷修复：`git switch -c fix/<简述>`
- 不在 `main` 上直接开发新功能或做实验性改动。
- 分支内完成后自行提交并推送到该分支；是否合并到 `main`、是否开 PR，由用户决定（用户明确要求合并时再合并）。

### 1.3 收尾动作

- 任务结束时报告：当前分支、提交号、是否已推送（已推则给出远端分支）。
- 每次完成改动 / 打包后必须做**真实启动验收测试**：实际运行构建产物（打包后的 exe / 桌面 GUI / CLI 链路），不接受只凭单元测试或口头说“通过”。如实报告已测与未测项。

---

## 2. 项目概述

- **项目**：鸣潮 DX11 / DX12 三模式启动器（`wuwa-dx12-launcher`，当前版本 **0.6.18**），
  GPL-3.0-only，Windows 10/11 x64，Python 3.12。
- **职责**：检测游戏 / XXMI / WWMI / ReShade / add-on，冻结 DX11 基线，准备各模式资产，
  一键结束进程、切换 `Win64` 文件、启动游戏并校验模块/日志；失败自动回滚。
- **三条启动链路**：

| 模式 | 入口 | 关键参数 | Mod 层 |
|---|---|---|---|
| DX11 | `XXMI Launcher.exe -x WWMI -n`（无窗口） | XXMI 配置 + `d3d11_mode_cmd_args=-dx11` | 3DMigoto + WWMI + ReShade/RenoDX |
| DX12 | `Wuthering Waves.exe`（UAC 提升） | `-krqlv=<uhd\|hd\|sd> -dx12` | ReShade `dxgi.dll` + `wwmi_dx12.addon64` |
| DX12 Overtone | `Wuthering Waves.exe`（UAC 提升，可改直启） | `-dx12 -d3d12 -krqlv=<uhd\|hd\|sd>` | Overtone `dxgi.dll` + `d3d12.dll` + `version.dll` + `dxcompiler.dll` |

- **0.6.0 起的 Overtone 模式是 Timbre 26.1224.0 原生后端的壳子**：隐藏启动内置
  `payload\timbre\timbre.exe`，通过本机 WebView2 DevTools 端口调用 Timbre 自己的 Rust 命令
  （`deploy_runtime` / `play_game` / `play_tiers` / `keep_play_tier` / `describe_library` /
  `rescan` / `set_mod_states` / `look_at_releases` / `install_update` 等）。Mod 管理全部都在
  本启动器 UI 内完成，用户不安装、不打开、看不到官方 Timbre 界面或托盘。
- **联网范围**：只做上游 Timbre 更新检查/手动安装 + 原生运行时按需拉取 payload +
  第二个启动方式（DX12 Overtone）失败日志上报到隔离服务（`remote_base_url`）+
  启动器补丁包自动检查/下载/替换更新；不接在线模组库（`site::*` 浏览/下载界面不做）。

## 3. 技术栈

- **语言/运行时**：Python 3.12（`requires-python >= 3.12`）。
- **GUI**：`customtkinter==5.2.2` + Tkinter；界面有简洁版 `SimpleWindow` 与高级版 `MainWindow`。
- **依赖**：`psutil`、`frida`、`cryptography`、`requests`、`pillow`、`darkdetect`（见 `pyproject.toml`）。
- **打包**：Nuitka standalone（管理员清单 `WuWaLauncher.exe` + 标准用户 `WuWaLauncher-Standard.exe`），
  便携包由 `build_release.ps1` / `build_portable.ps1` 生成。
- **Win32 交互**：`ctypes` 直接调用 user32/shell32/advapi32（窗口守卫、提权令牌、拖放、进程/窗口隐藏）。
- **Timbre 桥接**：loopback WebView2 CDP（`timbre_cdp.py` 自带最小 RFC 6455 WebSocket 客户端）；
  提权启动器通过 explorer 中权限令牌的 `--timbre-host` 隐藏宿主拉起 Timbre。
- **本地数据**：便携版在 `WuWaLauncher\data\`；开发模式在 `%APPDATA%\WuWaDX12Launcher\`。

## 4. 架构原则（必须严格遵守）

1. **Overtone 不再复刻 Timbre**：默认 `overtone_native_backend=true`，部署/启动/档位/Mod 导入/
   开关/预设/诊断/更新全部调用 Timbre 原生命令；旧 Python 实现仅保留在
   `overtone_native_backend=false` 回退开关后面，不要给旧实现继续加功能。
   - **游戏内热更新**：Overtone 运行时通过 `ReadDirectoryChangesW` 的 `LibraryWatch` 监视
     Mod 库与 `overtone.profile.toml`；启动器拖入/导入新 Mod 时在
     `archive_extract`/`mod_installer` 落盘、`rescan -> describe_library -> rescan` 之后，
     调用 `core/overtone_hot.hot_sync_after_install`：用原生 `mod_index` 按落盘路径匹配新
     Mod id（包目录需双向包含匹配多根），遵循 Timbre 游戏配置 `enable_on_import`（默认
     true）调用原生 `set_mod_states(new_ids, True)` 写 profile 并递增 serial，由 Overtone
     自动 reload（`the library moved: overtone.profile.toml` -> `swap` ->
     `event=load serial=...`）。不得手写 `overtone.profile.toml`/serial、不得为热更新启动
     旧 `overtone_bridge` 或让壳子与 Timbre 抢写；热同步失败只记录日志/提示，不抹掉已落盘安装。
2. **隐藏后端生命周期**：
   - 启动前清理同路径残留的内置 `timbre.exe`（WebView2 用户数据目录被占用会 `0x8007139F` 崩溃）；
     不杀不同路径的官方 Timbre，只在错误提示里报告 PID。
   - 中权限宿主必须携带 `owner_pid` 监视启动器，启动器异常退出时结束隐藏 Timbre。
  提权环境下启动隐藏 Timbre 依次尝试 explorer 中权限令牌、同会话其它中权限 shell/broker 进程、
  从当前令牌派生的受限中权限令牌（`CreateRestrictedToken` + Medium 完整性）以及当前权限直接启动；
  `Standard` 版 GUI 默认不在启动时自动请求 UAC，需要管理员权限的操作在窗口内提示「以管理员重启」。
   - Timbre 启动后立即退出要快速报错并给出 `timbre.log` 原因，不空等 90 秒；`close()` 不能被
     后台网络检查持锁阻塞。
3. **更新策略**：启动后静默读取官方镜像 CDN 的 release 索引
   （`https://dl.tonewright.dev/tonewright/overtone-releases/releases/latest/download/index.toml`），
   同时比较 Timbre（本地 `timbre.exe` PE 版本）与 Overtone 运行时（本地 `overtone-dxgi.dll`
   哈希对照 `kept.toml` 官方哈希）两个版本；不调用原生 `look_at_releases`、不依赖 GitHub。
   自动检查不显示进度条/状态文字、不自动重试；发现新版本弹窗（「立即更新」/「稍后」）并在顶栏
   `更新 <版本>` 按钮画红点，选「稍后」保留红点按钮；断网静默失败，切到 DX12 Overtone 时状态栏
   提示并给「重试检查更新」按钮；同一会话确认最新后不再重复检查，仅短暂显示「已是最新版本」。
   用户点「立即更新」通过官方镜像 CDN 同时更新两个组件：Timbre 下载 x64 安装包校验 SHA-256 后用
   内置 7-Zip 解包替换 `timbre.exe`；Overtone 只下载哈希有变化的运行时文件写入
   `%APPDATA%\Overtone\payload`（旧文件备份到 `payload-backup-*`）并同步 `kept.toml`；下载用
   1MB Range 分块流式回调进度，界面为实时百分比进度条，完成自动重启隐藏后端。
   启动页 Hero 版本 chip 按当前启动方式同步切换：DX11 显示 `WWMI <版本> · XXMI <版本>`，
   DX12 WWMI 显示 `WWMI <版本> · ReShade <版本>`（有 add-on 版本时追加 `· Add-on <版本>`），
   DX12 Overtone 显示 `Overtone <运行时版本> · Timbre <Timbre 版本>`；切到 DX12 Overtone 卡片时
   自动检查更新并在版本号右侧显示旋转检查动画。
   `paths.xxmi_version()` 从 WWMI 同级 `XXMI Launcher.exe` 的文件版本读取（末尾 `.0` 归一化为三段）。
   启动器 Logo：`assets/app.ico`（多尺寸 ICO：16–256）与 `assets/logo.png`（512，由 `tools/generate_logo.py`
   生成：白底黑框大 W + 右上黄色块）；`gui/logo.py` 定位资源并设置 `iconbitmap`/AppUserModelID，
   Sidebar 品牌位使用自绘 `FlatLogo`；构建脚本 `build_portable.ps1`/`build_release.ps1`/`build_cloud_kit.ps1`
   通过 `--windows-icon-from-ico=assetspp.ico` 嵌入 exe 图标，并把 `assetspp.ico` 复制到便携包
   `assets\`（运行时图标路径解析用）；`build_portable.ps1`/`build_release.ps1` 支持 `-OvertonePayload`
   与 `-TimbreDir` 指定锁定版本 payload / Timbre 源。`auto_update=false`，绝不自动安装。
4. **Timbre 前端不可见**：隐藏 `timbre.exe` 的窗口/托盘/任务栏；窗口守卫由
   `timbre_window.py` 负责；不要引导用户去安装或打开官方 Timbre。
5. **Tk / 线程安全**：
   - 界面必须是**单个主窗口**（页面在 `PageStack` 内 `grid_remove` / `grid` 单映射，设置子标签同样单映射）。**不要**把侧栏、顶栏或页面放进额外的 owned 顶层表面：多顶层窗口会导致 Windows 任务栏最小化/还原动画中背景与内容分离、拖动/缩放错位等问题。
   - 启动时主窗口先 `attributes("-alpha", 0.0)` 完整构建/绘制，`LaunchPage` 准备完成后由 `AppWindow.reveal()` 把 alpha 设为 1.0；不要用 `withdraw()` 隐藏 CTk 主窗口。
   - 所有点击（导航、设置子标签、模式卡、画质分段、开关、普通按钮）都通过 `WuWaAtomic` bindtag + `click_overlay.py` 的快照覆盖层实现原子更新：按下时截图覆盖旧画面（不启用慢速 `CAPTUREBLT`）→ widget 回调在背后更新 → `after_idle` 调度的 `_settle_atomic` 执行 `update_idletasks` / `update()` / `update_idletasks` 等待新画面完整绘制 → 撤掉覆盖层（不要再加全局 `RedrawWindow`，会额外阻塞 100ms+）。遍历 widget 必须用 Tcl `winfo children`（CTk 覆盖了 `winfo_children` 会漏掉内部 canvas/label）；动态生成的行（Mod / 备份列表）在 populate 后调用 `_apply_atomic_tags`。不要给按钮加延迟按压/回弹重绘。
   - 页面和设置子标签**保持构建并常驻映射**，切换只用 `tkraise()`（不要反复 `grid_remove/grid` 重新触发布局，单页映射会让启动页切换从 40ms 退化到 250ms）。启动方式切换热路径不要做全量刷新/尺寸变化：`_select_mode` 不扫磁盘（不调用 `_refresh_values`），hero 名称/描述/标签固定尺寸，模式卡状态未变时跳过重绘，Overtone 专属复选框用 `state=disabled` 而非隐藏/显示（避免整页布局回流）。
   - 启动页保持精简：Hero 只保留大标题 + 状态/Mod/游戏 chips（不要恢复重复的「当前启动方式」黑块、长副标题、模式卡多行描述和标签墙）；模式卡只留图标/标题/徽标/一行副标题；Overtone 专属复选框仅在 Overtone 模式显示。字体比例见 `theme.Fonts`（display 42 / title 28 / section 18 / body 15 / small 13 / button 15），修改布局时不要挤压成小字号多行堆叠。
   - `LaunchPage` 整页只用一个 `tk.Canvas` 自绘（无子控件）：`_redraw()` 按当前尺寸/模式/悬停/滚动偏移绘制全部 Hero、模式卡、画质选项、主按钮、快捷操作、运行环境卡和右侧 12px 细滚动条（内容溢出才显示，支持滚轮/拖动）；点击用 `_regions` 命中区回调，悬停用 `_hover_key`，状态变化通过 `_request_redraw()` 合并到 `after_idle` 后整页 Canvas 重绘，缩放/滚动/模式切换不再递归创建子窗口。绘制文本使用 `_font_str()`（Tk 字体名，比直接传 `CTkFont` 快约 3 倍）并缓存 `_tw()` 字宽与 `_wrap_height()`；Canvas 需覆盖 `tkraise()/lower()` 转发给 `tk.Misc`（`Canvas.tkraise` 是 item 操作，会被 PageStack 调用）。保留 `primary/download/status/progress/tier_segment/follow_tier_check/auto_fallback_check/hero_*_chip/card_*` 代理接口和 `mode_var` 等业务字段，保持 `mode_cards` 只做 key 集合校验；窄窗口下模式卡标题/副标题用 `_ellipsis()` 截断加省略号。
   - 窗口缩放分两种：当前页是 `fast_live_resize=True` 的单 Canvas 页（`LaunchPage`）时**不走快照预览**，`<Configure>` 尺寸变化立即 `stack.detach_inactive(current)` 只保留侧栏/顶栏/当前 Canvas，让 Canvas 实时重排（每步约 20–35ms，画面清晰、松手即最终画面），停手 700ms 后再 `remap_all` 映射其余页面并刷新快照缓存；其余页面（设置/Mod/备份）仍走快照预览：把缓存的 sharp 快照通过 `ClickAtomicOverlay` 拉伸覆盖客户区，临时 `grid_remove` 侧栏/顶栏/页面栈让 Tk 只缩放空窗口（每步约 5–30ms，避免 Tk 逐控件重排导致 600–1300ms/步），停手 50ms 后先只恢复 shell + 当前页面并在快照遮挡下 `update_idletasks()`，隐藏快照后约 700ms 再后台 `remap_all`；快照缓存在 reveal、点击结算和页面导航后异步刷新；移动窗口（尺寸不变）不触发预览。
   - `FlatScrollFrame` 使用单 Canvas + 自绘 `FlatScrollbar` 细滚动条（覆盖在右侧 12px 预留槽，内容放不下时才显示，可用滚轮/拖动）；内容宽度始终减去 12px 槽宽，绝不能让滚动条显示/隐藏改变内容宽度（会引起布局振荡）。
   - 热路径统一使用 `widgets.py` 的轻量自绘控件：`FlatLabel`（单 Canvas 文本，按 bbox 自适应/固定像素尺寸）、`FlatFrame`、`FlatButton`（单 Canvas 按钮，`_canvas` 指向自身）、`FlatEntry`、`FlatCheckBox`、`FlatOptionMenu`、`FlatSwitch`（单 Canvas 开关）、`FlatThumbnail`（单 Canvas 96×60 缩略图/占位）、`FlatScrollFrame`（单 Canvas + 经典 Scrollbar）；不要在这些页面重新引入 CTk 的 Label/Frame/Button/Entry/CheckBox/OptionMenu/ScrollableFrame（每个 CTk 控件内部多层子窗口，曾导致 300+ 节点和 100–250ms 切换耗时）。`widgets.py` 中修补了 CTkScrollbar `_draw` 递归 `update_idletasks` 和线程安全 `make_threadsafe_post`。
   - Mod 管理缩略图：`core/mod_thumbs.py` 优先使用 Timbre `mod_index.cover`（相对 Mod 目录，拒绝越界路径），缺失时按 JASM 规则在根目录与一层子目录找 `.jasm_cover`（含 `.JASM_Cover.*`）> `preview*` > `cover*` 图片；Pillow 后台线程解码并按 UniformToFill 裁剪到 96×60，主线程生成 `ImageTk.PhotoImage` 并缓存到 `_photo_cache`，刷新/搜索复用缓存；解码失败或无图显示黑底 ✦ 占位；禁止在后台线程调用 Tk/PhotoImage。
   - Mod 管理「添加模组」：页头右上角主按钮 `add_button` 调用 `AppWindow.choose_add_source()`（窗口内黑色遮罩选择卡：选择压缩包 / exe 或选择文件夹，不额外常驻顶层窗口），再调用 `filedialog.askopenfilenames`（`*.zip *.rar *.7z *.exe`）或 `filedialog.askdirectory`，选中后走与拖入完全相同的 `install_dropped_mods` / Timbre 导入 / 热同步链路；`_set_busy` 同时禁用按钮；文件选择框筛选与安装均复用现有安全解压与固定密码逻辑，不弹密码框。
   - 后台线程不直接操作 Tk 控件，**也不要从后台线程调用 `after()` / `winfo_exists()` 等任何 Tk API**（会静默丢失回调、卡死准备流程）；页面统一用 `widgets.make_threadsafe_post(widget)` 返回的投递函数把回调放进队列，由主线程定时 drain，窗口销毁后 drain 自动退出。窗口销毁后回调必须通过 `winfo_exists()` 守卫跳过控件更新。
   - **禁止在 ctypes 窗口过程（`drop_target.py` 的 `WM_DROPFILES`）里调用 `widget.after` 或任何
     Tk/Tcl API**：Tk mainloop 的 C 事件循环可能已释放 GIL，重入会触发
     `PyEval_RestoreThread` 致命错误并 `abort()`。拖放路径只入队，由 Tk 主循环定时 `_poll` 消费。
6. **Mod 安装与热更新**：
   - 拖入 zip / rar / 7z / 自解压 exe / 文件夹走 `core/mod_installer.py` + `core/archive_extract.py`：
     先按 PE overlay 魔数确认 `.exe` 真是 SFX（普通 PE 拒绝，绝不执行），再用随包
     `assets/7z/7z.exe`（便携包 `payload/7z/`）非交互解压：`stdin=DEVNULL`、`-sccUTF-8`、
     固定内置密码 `ARCHIVE_PASSWORD="x77syq"`（`-p***` 脱敏进日志，不弹密码框、不写日志/异常/通知）；
     7-Zip 退出码与输出经 `classify_7z_failure` 分成 `WRONG_PASSWORD/NOT_AN_ARCHIVE/CORRUPT/DISK_FULL/EMPTY_OUTPUT/TOOL_FAILED`。
     解压到 Mod 库同卷 `WuWaLauncher_TMP`（失败回退 `%TEMP%`）的 GUID 临时目录，结束后清理；
     `_collect_targets` 去包装层并保留 JASM 包/JASM `Mods/` 多根语义。完成后调用原生
     `rescan` + `describe_library` + `rescan` 热导入；拖入时先用 `native_mods_root()` 轻量读
     Timbre 游戏配置的 `mods_root`，避免解压前被隐藏 Timbre 初始化/更新检查锁阻塞；不建影子库、
     不再用 `timbre_guard` 内存补丁。
   - 拖入测试必须用隔离的 `%APPDATA%` + 临时 `mods_root`，不要污染用户真实 Mod 库。
   - Mod 删除与目录监视：Mod 管理每行有「删除」按钮，确认后调用原生 `delete_mods {"ids":[id]}`
     （Timbre 会把 Mod 文件夹移入 Windows 回收站并同步移除 profile/loadout；已实测启用中的 Mod
     删除后 loadout=0，文件夹在回收站）；旧后端回退用 `core/recycle.py` 的
     `SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO)` 并 `sync_from_prefix()`。`core/mod_watch.ModsFolderWatcher`
     每 0.3s 用 `iter_mod_roots` 快照监视 Mod 库（settle 0.25s），外部在文件夹层新增、删除、改名
     Mod 后自动调用 `refresh()` 刷新 Mod 管理列表；`<Destroy>` 时停止线程，后台线程只通过
     `_post` 投递 UI 回调。
7. **DX11 / DX12 规则**：
   - DX11 只调用 XXMI 自带 `-x WWMI -n`，不自行注入 `3dmloader`（重复注入会 1114）；
     不改 `extra_libraries` / 签名 / `d3dx.ini`。
   - 3DMigoto 在非 ASCII 路径下会在游戏首帧退出；选到含中文路径的 XXMI 时自动改用内置 XXMI。
   - DX11 启动前强制 `[RenoDX.DLSS5] NRPasses<=1`、`NRResolutionScale<=0.6`、`NRLookStabilize=0`。
   - Overtone 模式只通过 Overtone 的 `<base>.reshade.dll` 约定链入 ReShade 作为 DLSS5 NR add-on 宿主（`dxgi.reshade.dll` + `ReShade.ini` + `dlss5-nr.addon64` + 按代际选择的 `nvngx_dlssnr.dll`，20/30/40 系另带 `renodx-mfgunlock.addon64`），不加载滤镜预设；切回 DX11/DX12 要清理 `dxgi.reshade.dll`、`d3d12.reshade.dll` 与全部 DLSS5 文件，切回 DX11 还要清理残留的 DX12 ReShade `dxgi.dll`。
8. **可回滚**：模式切换 / 部署 / 写 ini 前先备份（`core/backup.py`）；切换失败自动恢复旧文件并
   清理新写文件；一键回退快照在 `data/rollback/first-run`；备份与回退不动 Mod 内容与存档。
9. **随包 baseline**：`payload\overtone` + `kept.toml` + `payload\timbre` 只在 `%APPDATA%` 缺失或
   更旧时 seed，绝不覆盖原生更新后的版本；升级时只在缺失或更旧时拷贝。
10. **隐私/安全**：诊断包不得包含 `private_key.der`、凭证、`.env`；密钥与证书文件不入库。

## 5. 目录结构

```text
wuwa_launcher/
├── CLAUDE.md                 # 本文件（长期规则 + 文档索引）
├── README.md                 # 用户/开发者说明（功能、CLI、构建、FAQ）
├── pyproject.toml            # 版本号（当前 0.6.18）、依赖、entry point
├── run.py / run_tests.py     # 本地入口 / 单元测试入口（py -3.12）
├── build_release.ps1         # 发布包：管理员版 + 标准版 + zip + SHA256SUMS
├── build_portable.ps1        # 仅构建管理员版 WuWaLauncher.exe + payload
├── build_overtone_only.ps1   # Overtone 专用便携包
├── build_cloud_kit.ps1       # 云电脑测试包
├── src/wuwa_dx12_launcher/
│   ├── app.py / cli.py       # Application 装配、CLI 参数分发
│   ├── core/
│   │   ├── config.py / paths.py / portable_paths.py / payload.py
│   │   ├── bootstrap.py / mode_assets.py / mode_service.py / mode_switcher.py
│   │   ├── launcher.py / process_guard.py / dx11_injector.py / dx12_mode.py
│   │   ├── overtone_mode.py / overtone_mods.py / overtone_import.py / ...
│   │   ├── timbre_client.py / timbre_service.py / timbre_cdp.py
│   │   ├── timbre_host.py / timbre_window.py / medium_process.py
│   │   ├── drop_target.py / mod_installer.py
│   │   ├── backup.py / rollback.py / diag_bundle.py / startup_log.py / ...
│   ├── gui/
│   │   ├── app_window.py     # 单窗口 SPA 壳子（单主窗口 + 点击快照覆盖层）
│   │   ├── theme.py          # 设计 token（颜色/字体/间距）
│   │   ├── launch_page.py    # 启动页（模式、画质、状态、启动）
│   │   ├── mods_window.py    # Mod 管理页（原生命令驱动；兼容别名 ModsWindow）
│   │   ├── settings_page.py / backup_page.py / key_menu.py / widgets.py
│   │   ├── simple_window.py / main_window.py  # 旧入口兼容别名
├── tests/                    # 单元测试（当前 670 个，py -3.12 run_tests.py）
├── tools/                    # build_payload.py、timbre_probe.py、e2e_dual_mode.py 等
├── docs/                     # 计划/PRD/契约/发布说明
├── assets/                   # DLSS5 运行时等大文件（部分被 .gitignore 排除）
├── dist/                     # 构建产物（gitignore）
├── data/                     # 本地运行态（gitignore）
└── overtone_汉化/            # 第三方汉化补丁（gitignore）
```

## 6. 运行、测试与构建

在这台机器上裸 `python` 可能是 3.10 且没有 `psutil`；统一用 `py -3.12`（或 `WUWA_PYTHON`
指向带 Nuitka/依赖的 Python 3.12）。

```powershell
# 本地运行（开发模式）
py -3.12 run.py
py -3.12 run.py --check
py -3.12 run.py --status
py -3.12 run.py --switch overtone --no-launch
py -3.12 run.py --diagnose

# 单元测试（当前 670 个）
py -3.12 run_tests.py

# 发布打包（同一天重打包用 -Stamp 区分，别覆盖已发出的 zip）
powershell -ExecutionPolicy Bypass -File .\build_release.ps1 -Stamp 20261224i
# 仅管理员版 / Overtone 专用包 / 云电脑包
powershell -ExecutionPolicy Bypass -File .\build_portable.ps1
powershell -ExecutionPolicy Bypass -File .\build_overtone_only.ps1
```

- 在 Git Bash 里调用 PowerShell 时用完整路径或 `MSYS_NO_PATHCONV=1`，避免
  `.\build_release.ps1` 被路径转换吃掉。
- 打包产物：`dist\WuWaLauncher-portable-<版本>-<日期><Stamp>.zip` +
  `dist\SHA256SUMS-<版本>.txt`；`dist\`、`.build\`、`data\` 不入库。
- 发布说明在 `docs/release-notes-<版本>.md`；改测试数量/行为差异时同步更新该文件里
  的测试数与说明。

## 7. 测试与真实启动验收

### 7.1 单元测试

- 每个修复/功能补对应测试；测试尽量 mock 进程/窗口/文件系统，避免依赖真实游戏或改用户机器状态。
- 与 Overtone/Timbre 相关的回归点：残留 Timbre 清理、启动即退快速失败、`timbre_host` 跟随
  启动器退出、`close()` 非阻塞、Mod 窗口销毁安全、`drop_target` 的队列/轮询语义。

### 7.2 真实启动验收（必做）

改动/打包完成后必须实际运行构建产物，建议隔离环境（临时 `%APPDATA%` / `%LOCALAPPDATA%`、
临时 `mods_root`，不要动用户真实 Mod 库）：

1. **GUI 启动**：解压新包，运行 `WuWaLauncher-Standard.exe`；确认自动 bootstrap、隐藏 Timbre
   经中权限宿主在数秒内就绪、无 Timbre 窗口/托盘。
2. **Mod 管理**：打开「Mod 管理」能看到 Mod 列表、计数与原生库信息；加载中关闭窗口无 `TclError`。
3. **拖入安装 / 热更新**：真实拖放（不是只发合成消息）zip/exe/文件夹到窗口，确认不崩溃、
   `startup.log` 出现 `mod-installer:` 完成与 `app: 拖入安装 installed=... errors=0`、
   文件写入 `mods_root` 且原生 `rescan`/`describe_library` 被调用。
4. **原生切换**：打包 CLI `--switch overtone --no-launch --no-admin` 走 `deploy_runtime`；
   `--switch dx11 --no-launch --no-admin` 走 `remove_runtime` 并恢复 DX11 文件。
5. **退出清理**：优雅关闭主窗口后确认 GUI、隐藏宿主、`timbre.exe` 全部退出（通常 1 秒内），
   `last-run.json` 为 `phase=exit, code=0`。
6. 已知检查点：`startup.log` 里的 `timbre-client: Timbre 已启动`、`data\logs\last-run.json`、
   `%LOCALAPPDATA%\Overtone\timbre.log`（隔离环境时在对应 `localappdata\Overtone\timbre.log`）。

注意：Nuitka 打包程序的崩溃可能不会留下 Python traceback —— 无控制台日志时查 Windows 事件日志
（`Application Error` / `Windows Error Reporting`）与 `startup.log` / `last-run.json`；
必要时用 `WUWA_NO_ELEVATE=1 ... --gui --no-admin` 重定向 stderr 复现。

## 8. 编码规范

- 遵循现有代码风格：`from __future__ import annotations`、类型标注、4 空格缩进、行宽约 88；
  注释语言与所在文件保持一致（中文/英文混排即可），不要重排无关代码。
- 业务错误用 `AppError`（错误码 + 中文提示 + hint）；日志走 `startup_log` / `log_error`，
  不要裸 `print`；不要在日志或界面暴露密钥与敏感路径细节。
- 原生 IPC 返回差异集中在 `timbre_client.py` / `timbre_service.py`，界面层不直接拼 JS/CDP。
- 删除/移动文件、改 payload、改模式切换顺序属于破坏性操作：先备份、失败能回滚，不随意覆盖
  用户已有配置或原生更新后的版本。
- 不要提交 `data/`、`dist/`、`.build/`、`.diag/`、日志、截图、本地密钥或 `Overtone 衣柜简中*.zip`
  等大文件（见 `.gitignore`）。
- 依赖变更需同步 `requirements.txt` / `pyproject.toml`；版本号变更同步 `__init__.py`、`pyproject.toml`、
  `docs/release-notes-*.md` 与测试 `test_version`。

## 9. Git 提交规范

- 一个任务/一类改动尽量一个 commit，先 `git add` 本次相关文件，不要把无关未提交改动一起提交；
  不要提交被忽略的运行态文件。
- 提交前缀用 Conventional Commits：`feat:` / `fix:` / `docs:` / `test:` / `refactor:` / `chore:`，
  提交信息末尾带：
  `Co-Authored-By: Claude Code <noreply@anthropic.com>`
- 提交后直接 `git push origin <当前分支>`（见 1.1，无需先问）；提交信息与改动相符，失败时先查明
  原因（网络/代理）再重试，不跳过提交或推送。
- 本机代理（`127.0.0.1:7897`）偶发 TLS 握手失败而直连 GitHub 正常；push 失败时可尝试绕过代理：
  `env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY git -c http.proxy= -c https.proxy= push origin <当前分支>`。

## 10. 文档与代码索引

- `README.md`：功能、便携包用法、CLI、构建、本地数据、FAQ、许可证。
- `docs/overtone-native-shell-plan.md`：Overtone 原生壳子重构计划（Phase 0–5、决策、风险、验收清单）。
- `docs/timbre-ipc.md` + `tools/timbre_probe.py`：Timbre 26.1224.0 IPC 契约与探测记录。
- `docs/overtone-strict-hot-reload-prd.md`：Overtone 严格热重载 PRD。
- `docs/ghosting-performance-plan.md`：Mod 管理/添加模组/任务栏最小化拖影与整体性能优化计划（Phase 1–5）。
- `docs/release-notes-<版本>.md`：各版本发布说明（当前 0.6.18）。
- `docs/wuwa-*.md`：双模式/三模式共存/一键便携等历史 PRD。
- 关键实现入口：
  - Overtone 壳子：`core/overtone_mode.py` → `core/timbre_service.py` → `core/timbre_client.py`
  - 隐藏宿主/窗口：`core/timbre_host.py`、`core/timbre_window.py`、`core/medium_process.py`
  - Mod 与拖放：`core/mod_installer.py`、`core/drop_target.py`、`gui/mods_window.py`
  - 模式切换/回滚：`core/mode_switcher.py`、`core/mode_assets.py`、`core/backup.py`、`core/rollback.py`
  - CLI 入口：`cli.py`（`--gui/--check/--status/--switch/--launch/--diagnose/...`）
