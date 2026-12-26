# 鸣潮 DX11 / DX12 三模式启动器 v0.6.0

发布日期：2026-12-24

本版把「DX12 Overtone」模式重构为 **Timbre 原生能力的壳子**：启动器不再用
Python 复刻 Timbre 的部署、启动、档位、Mod 导入/开关/库管理逻辑，而是隐藏启动
内置的 **Timbre 26.1223.0**，通过 loopback WebView2 IPC 直接调用它自己的 Rust
后端命令。用户始终只看到本启动器，不需要安装或打开官方 Timbre。

## 一、Overtone 启动与部署改走 Timbre 原生

- 隐藏启动 `payload\timbre\timbre.exe`（WebView2 `--remote-debugging-port`，
  只监听 `127.0.0.1`，窗口/托盘由现有窗口守卫隐藏）。启动器以管理员权限运行时，
  通过 explorer 中权限令牌的隐藏宿主（`--timbre-host`）拉起 Timbre，避免 WebView2
  在提权进程里拒绝创建浏览器进程、DevTools 页面不就绪。
- 部署：调用原生 `deploy_runtime`（不再由启动器按哈希复制文件）；状态读取
  `runtime_standing` / `runtime_launcher` / `runtime_settings` /
  `runtime_diagnostics` / `runtime_wanted`。
- 档位与启动：`play_tiers` 探测档位；用户手选档位时调用 `keep_play_tier`
  由原生写入 `-krqlv=<tier>`；启动调用原生 `play_game`（部署 + 启动 Kuro 封装
  `Wuthering Waves.exe`）；不再自己拼 `-dx12 -d3d12 -krqlv`。
- 切回 DX11 / DX12 时先调用原生 `remove_runtime`，再执行原 DX11/DX12 切换流程。

## 二、Mod 管理全部在本启动器内完成

- 「Mod 管理」窗口在原生模式下改为直接使用 Timbre 数据与命令：
  - 列表来自 `mod_index`（原生角色/武器对象、作者、封面等字段），支持搜索；
  - 启用/停用逐个或批量调用 `set_mod_states`（由原生写
    `overtone.profile.toml`，不再改名 `DISABLED_` 前缀或手写 profile）；
  - 「Timbre 导入」调用 `describe_library` + `rescan`；「重扫 Mod 库」调用
    `rescan`；显示原生 `library` 对象数、`presets` 数量与 `loadout` 搭配；
  - 库目录从 Timbre 的 `%APPDATA%\com.timbre.app\games\wuwa\config.json` 读取。
- 游戏运行中安装/导入 Mod 直接走原生热更新（用户已实测 Timbre 运行中安装 Mod
  会同步出现在游戏内）；原生模式下不再启动旧的影子库、后台桥接、文件夹监视与
  描述仓库，避免和原生 Timbre 抢写 profile/settings。
- 旧版 Python 实现保留在 `overtone_native_backend=false` 回退开关后面（过渡用，
  后续版本清理）。

- 修复首页「Mod 已检测到 N 个」数量偏大：改为按真实 Mod 根目录统计
  （`count_mod_roots`，与原生 `mod_index` 一致；不再把同一 Mod 的子目录 ini 重复
  计数，也不再漏掉没有 ini 的原生 GLB Mod）。
- 第三个启动方式（DX12 WWMI）的说明去掉「RenoDX DLSS5」文案，该模式不含 DLSS5。

## 二点五、拖动安装 Mod（参考 JASM）

- 主启动器窗口与 Mod 管理窗口支持把 **zip / exe / 文件夹** 直接拖进窗口安装：
  - zip 用 Python 自带 zipfile 安全解压；exe（自解压包 / NSIS / 7z 安装包）优先
    zipfile，必要时调用系统 7-Zip（7z.exe，找不到会明确提示）；文件夹直接复制；
  - 自动识别 Mod 根目录（mod.ini / 任意顶层 *.ini / overtone.mod.toml / model.glb），
    支持 `Mods/character/...` 嵌套结构并去掉包装目录；同名 Mod 先备份旧版到
    `dataackups\mod-install\` 再覆盖更新；
  - 安装完成后自动调用 Timbre 原生 `rescan` + `describe_library` 导入/描述，
    首页 Mod 数量同步刷新；不创建任何额外浮窗，不会抢前台。
- 修复点击「Mod 管理」后窗口出现在启动器后面：ModsWindow 打开时置顶闪一下并
  `focus_force`，重复点击会复用并抬升已有窗口。
- 原生模式下跳过启动前冲突清理，避免把已部署的 Overtone 文件再次移走。

## 三、更新策略：自动检查 + 手动更新按钮

- 内置 Timbre 不再锁更新源：保留官方 `tonewright/overtone-releases`，启动器启动后
  自动调用原生 `look_at_releases` 检查上游 Timbre/Overtone 更新（失败静默）。
- 有新版本时，简易界面/高级界面显示「更新」按钮；用户点击后调用原生
  `install_update`，**直接使用 Timbre 自己的更新包**安装并重启隐藏后端；
  Timbre 配置保持 `auto_update=false`，只检查、不自动安装。
- 不接入在线模组库（`site::*` 浏览/下载界面不做）；联网只用于检查更新/安装更新
  与原生运行时按需拉取 payload。

## 四、辅助能力交给原生

- FadeKey 避让、语言写入（`[Overtone] Language`）、图集缺失崩溃自动换档、
  描述仓库/备份、profile 同步/格式标记等提交给原生 Timbre/Overtone 行为，启动器
  不再改写 `settings.ini` 或做自研兜底。
- 随包 baseline：`payload\overtone` 带官方 26.1223.0 完整 7 个运行时/助手文件 +
  `dxcompiler.dll` + `payload.ini` + `kept.toml`；`payload\timbre` 为未锁 updater 的
  官方 26.1223.0。只在 `%APPDATA%` 缺失或更旧时 seed，绝不覆盖原生更新后的版本。

## 四、稳定性修复（实机验收）

- 启动隐藏 Timbre 前清理残留的内置 `timbre.exe`（避免 WebView2 用户数据目录
  被占用导致 `0x8007139F` 崩溃）；若 Timbre 启动后立即退出则快速报错并给出
  原因提示，不再空等 90 秒超时。
- 中权限宿主会监视启动器进程：启动器异常退出时自动结束隐藏 Timbre，避免
  `timbre.exe` 孤儿进程锁住后端。
- 启动器退出时不再被后台更新检查持锁阻塞，立即结束隐藏 Timbre。
- 修复 Mod 管理窗口加载过程中关闭窗口时，后台回调操作已销毁控件触发的
  `_tkinter.TclError`。
- 界面重构为单窗口单页（左侧导航：启动 / Mod 管理 / 设置 / 备份与回退），采用极简扁平风
  （黑白结构、2px 黑描边、零圆角、无阴影渐变，信号粉/薄荷青/亮黄/赭色分工明确），
  Mod、设置、备份页面内嵌在同一窗口，确认与提示改为窗内遮罩 / 横幅，不再弹出
  额外的 `CTkToplevel` 或系统 messagebox。
- 消除页面切换、启动方式切换与其它点击残影：界面回归单主窗口（解决任务栏最小化/还原动画中背景与内容分离、拖动错位）；所有点击通过主窗口置顶快照覆盖层原子呈现（按下截屏覆盖旧画面，背后完成重绘并 RedrawWindow 后才揭示新画面）；页面与设置子标签单映射切换；启动时透明预热后一次 reveal。60fps 录屏逐帧验证：模式卡切换、页面导航、设置子标签切换均为严格单帧完整切换。启动方式切换不再全量扫描/重建控件（复用 hero 标签、固定尺寸避免布局回流、跳过未变卡片重绘），切换耗时从约 200ms 降到约 30ms；并修补 CTkScrollbar 递归 `update_idletasks` 造成的启动/重绘卡顿。修复后台线程直接调用 Tk `after`/`winfo_exists` 导致环境准备回调丢失、界面一直停在「正在准备运行环境」的问题：Launch/Mods/Backup 改用线程安全队列投递，由主线程定时消费。
- 修复把 zip / exe / 文件夹拖进窗口时启动器直接退出：`WM_DROPFILES` 窗口过程
  不再从 ctypes 回调里重入 Tk/Tcl（会破坏主循环 GIL 线程状态并触发
  `PyEval_RestoreThread` 致命错误），改为只入队路径，由 Tk 主循环定时轮询处理。

- 界面性能第二轮优化：页面与设置子标签改为常驻映射 + `tkraise` 切换；`LaunchPage/ModsPage/SettingsPage/BackupPage` 热路径控件替换为单 Canvas/单控件轻量实现（`FlatLabel`/`FlatFrame`/`FlatButton`/`FlatEntry`/`FlatCheckBox`/`FlatOptionMenu`/`FlatScrollFrame`），控件树节点数约为原来的 40%（启动页 325→130、设置页 287→117、Mod 页 64→31、备份页 20→11）；启动方式切换去掉全量扫描与布局回流；覆盖层改为 `after_idle` 调度并移除冗余 `RedrawWindow`，截图去掉 `CAPTUREBLT`。实测（DPI-aware，点击到最终帧/热切换）：页面切换约 25–43ms（原 65–230ms）、设置子标签约 25–28ms、启动方式切换约 28–39ms（原 90–180ms），窗口构建约 0.55s（原约 1.4s）；60fps 录屏确认页面/子标签/模式切换均为单帧完整画面。

- 启动页精简与字号提升：移除重复的「当前启动方式」侧栏、长副标题、模式卡多行描述和标签墙、启动方式分区标题；Hero 改为大标题 + 状态/Mod/游戏 chips；模式卡只保留图标、标题、徽标与一行副标题；Overtone 专属选项仅在 Overtone 模式显示。全局字体比例上调（display 42 / title 28 / section 18 / body 15 / small 13 / button 15），启动页控件节点进一步降到约 97 个，整页在默认窗口内基本无滚动。页面切换约 34–41ms，启动方式切换约 29–49ms，设置子标签约 21–25ms；60fps 录屏仍为单帧完整切换。

- 修复启动页滚动条并优化窗口缩放：`FlatScrollFrame` 改为单 Canvas + 自绘细滚动条，内容不溢出时自动隐藏，可用滚轮和拖动，右侧固定 12px 槽避免显隐引起布局振荡。窗口缩放增加快照预览：拖拽边框时隐藏重控件并用缓存的拉伸快照覆盖客户区，实测每步缩放从约 600–1300ms 降到约 5–30ms（首步约 37ms），停止 50ms 后先恢复侧栏/顶栏和当前页面并隐藏快照（实测松手到清晰画面约 0.10s），其余页面延迟 700ms 再后台重新映射；移动窗口不受影响。

- 启动页改为单 Canvas 自绘：`LaunchPage` 从 CTkFrame + 约 97 个轻量控件重写为整页一个 `tk.Canvas`（Hero、模式卡、画质分段、Overtone 选项、主按钮、快捷操作、运行环境卡、右侧细滚动条全部自绘），保留原业务逻辑与控件代理接口；文本使用 Tk 字体名并缓存字宽/换行高度，窄窗口标题与副标题自动省略截断。启动页控件节点降到 1 个，模式切换只重绘 Canvas（约 16–20ms）；点击快照覆盖层、滚轮滚动、滚动条拖动均正常；`LaunchPage` 覆盖 `tkraise()/lower()` 以兼容 PageStack。启动页缩放改为快速实时模式（`fast_live_resize`）：缩放开始时只保留侧栏/顶栏和当前 Canvas，Canvas 每步实时重排（约 20–35ms，画面不再被拉伸快照模糊），松手即为最终清晰画面，700ms 后后台重映射其余页面；设置/Mod/备份页仍使用快照预览。新增 `tests/test_launch_canvas.py` 覆盖代理接口、省略截断与实时缩放标记（测试数 459）。

- 拖入自解压 exe 安装重构（对齐本地 JASM）：修复拖入桌面加密 exe 后 7-Zip 等待密码输入导致“一直卡在安装”的问题——内置 7-Zip 24.09 随包分发（`assets/7z` / 便携包 `payload/7z`），拖入 `.exe` 先按 PE overlay 魔数识别真正的自解压包（普通 PE 拒绝、绝不执行），解压时关闭 stdin、传 `-sccUTF-8` 与固定内置密码 `x77syq`（日志脱敏为 `-p***`，无密码输入框），退出码/输出分类成密码错误、非归档、损坏、磁盘满、空输出、工具失败等原因并给出对应中文提示；解压临时目录优先放在 Mod 库同卷 `WuWaLauncher_TMP/<guid>` 并始终清理；JASM 单子目录包装/`.JASM_ModConfig.json` 多形态根与原有 `Mods/` 多根规则均兼容。拖入时先轻量读取 Timbre `mods_root` 并在解压完成后再 `rescan/describe_library` 热导入，避免更新检查锁阻塞；真实 Explorer 鼠标拖拽桌面 `心月狐-余烬之夜降临（修复版）...exe` 到隔离启动器端到端约 2.3 秒安装成功（无挂起 7z、真实 Mod 库未改动、日志无密码）；新增 `tests/test_archive_extract.py` 等使测试数达到 474。

- 游戏内 Overtone Home 热更新：新增 `core/overtone_hot.py`，在启动器拖入安装 / 「Timbre 导入」完成 `rescan → describe_library → rescan` 后，通过原生 `mod_index` 将落盘目录匹配到新增 Mod id，并按 Timbre `enable_on_import` 配置调用原生 `set_mod_states(ids, true)` 写入 `overtone.profile.toml`（原生递增 serial）；运行中的 Overtone `LibraryWatch`（`ReadDirectoryChangesW`）检测 profile 变化后自动 reload 并刷新 Home/Wardrobe，无需重启游戏或按 F10，启动器不手写 profile/serial。已用真实游戏（Overtone 注入、Home 面板打开）验收：启动器中拖入新增测试 Mod 后，profile `serial 660→661`，Overtone 日志出现 `the library moved: overtone.profile.toml` → `profile moved ... swapping` → `event=load serial=661`，Home 面板立即出现 `HotReloadProbe`；测试后已清理测试 Mod 并恢复 profile/Timbre 配置。新增 `tests/test_overtone_hot.py`（测试数 480）。

- Mod 管理缩略图：新增 `core/mod_thumbs.py` 与 `FlatThumbnail` 单 Canvas 控件；优先显示 Timbre `mod_index.cover`（`.timbre/cover.jpg`、`.JASM_Cover.*`、`preview.*` 等），无 cover 字段时按 JASM 优先级（`.jasm_cover` > `preview` > `cover`，根目录及一层子目录）自动查找；Pillow 后台解码并居中裁剪为 96×60，`ImageTk.PhotoImage` 在主线程创建并缓存，刷新和搜索复用缓存；无图或解码失败显示黑底 ✦ 占位。真实启动器 Mod 管理页实测 13 个 Mod 中 11 个显示真实缩略图、2 个无图占位，搜索过滤与缓存复用正常；新增 `tests/test_mod_thumbs.py`（测试数 486）。

- Mod 管理「添加模组」按钮：页头右上角新增主按钮 `添加模组`，点击弹出窗口内选择卡（`AppWindow.choose_add_source()`），可选「选择压缩包 / exe」（Windows 原生多选文件框，筛选 `*.zip *.rar *.7z *.exe`）或「选择文件夹」（目录选择框）；选中后走与拖入完全相同的安全解压 / 固定内置密码 / 文件夹安装、原生 `rescan → describe_library → rescan` 与 Overtone 热同步链路，任务期间禁用按钮。隔离环境真实 GUI 验收（鼠标点击按钮与选择卡、原生文件框标题「选择 Mod 压缩包或 exe」、文件夹安装 `AddFolderProbe` 与 zip 安装 `AddZipProbe` 均成功，原生热同步写入 profile，真实 Mod 库未改动）；新增 `tests/test_mods_add_button.py`（测试数 493）。

- Overtone / Timbre 更新提醒：检测到上游新版本时不再只静默显示按钮，而是立即弹出窗口内提示（显示新版本、当前版本，「立即更新」/「稍后」），并在顶栏「更新 <版本>」按钮右上角绘制红点（`FlatButton.set_dot`）；选「稍后」保留带红点的更新按钮和状态栏提示，之后点击按钮再次确认；顶栏刷新会强制重新检查，每次检测到新版本都重新弹窗；任务进行中确认更新会排队到任务结束后自动开始；「立即更新」走原生 `install_update`，失败保留红点并显示「重试更新」，成功后隐藏按钮清除红点；`auto_update=false` 保持不变。隔离环境真实 GUI 验收（模拟上游 26.1224.0：首次自动检查弹窗→真实鼠标点「稍后」保留带红点按钮与状态提示→点顶栏刷新第二次检查再次弹窗→真实鼠标点「立即更新」调用安装并隐藏按钮清除红点）；新增 `tests/test_update_notify.py`（测试数 501）。

- Overtone / Timbre 静默更新（不弹出 Timbre 管理器）：修复点击「立即更新」后官方 NSIS 更新器拉起 `F:\Timbre\timbre.exe` 管理器窗口、且启动器内置 Timbre 副本仍未更新的问题。新增 `core/timbre_update.py`：更新期间启动全局 `TimbreWindowGuard.all_timbre()`（Win32 快速进程名查询 + 1ms 枚举）隐藏所有 `timbre.exe` 窗口，watcher 线程立即结束安装器拉起的新 Timbre 管理器；等待安装器退出并识别新版 `timbre.exe`（PE 文件版本、安装器进程、启动的新进程）后，停止旧隐藏后端并用原子替换把新版同步到启动器实际使用的 Timbre 副本，随后自动重启隐藏后端（`TimbreClient.stand_down()` + 3 次重启重试；仍失败则下次 IPC 懒加载）。另修复更新检测：`native_check_updates` 必须使用 `look_at_releases {"asked": true}`（实测首调 `asked:false` 返回 `update:null`），启动后自动检查成功后直接弹窗，不依赖手动刷新；自动检查失败按 3s/6s/9s 重试并写 `update-check:` 日志，检查期间状态栏显示「正在自动检查 ...」。启动页 Hero 版本 chip 按当前启动方式同步切换：DX11 显示 `WWMI 1.22 · XXMI 2.5.0`，DX12 WWMI 显示 `WWMI 1.22 · ReShade <版本>`（有 add-on 版本时追加 `· Add-on <版本>`），DX12 Overtone 显示 `Overtone <版本>`；切换模式即时更新，更新完成后自动刷新为新版本。隔离环境真实 GUI 更新验收：启动后无需点击刷新约 22 秒自动弹窗，版本 chip 显示 `Overtone 26.1223.0`；点击「立即更新」后约 11 秒更新完成，状态显示「后台已重启」，隐藏后端自动重启为新版本且 chip 刷新为 `Overtone 26.1224.0`，安装器拉起的管理器窗口未保留；真实 GUI 模式切换验收：DX11 chip `WWMI 1.22 · XXMI 2.5.0`，Overtone chip `Overtone 26.1223.0`，DX12 chip `WWMI 1.22 · ReShade 未知`（本机当前未检测到 ReShade）；新增 `tests/test_timbre_update.py` 与模式版本测试（测试数 521）。

- 启动器 Logo 与打包图标：新增 `tools/generate_logo.py`、`assets/logo.png`、`assets/app.ico`（16/20/24/32/40/48/64/128/256 多尺寸，白底黑框大 W + 右上黄色块，呼应扁平黑白黄设计）；`gui/logo.py` 在启动时设置 Tk `iconbitmap` 与 AppUserModelID，Sidebar 品牌位改用自绘 `FlatLogo`；`build_portable.ps1` / `build_release.ps1` / `build_cloud_kit.ps1` 为 Nuitka 添加 `--windows-icon-from-ico=assets\app.ico` 并复制 `assets\app.ico` 到发布树（`build_overtone_only.ps1` 同步兜底）。真实打包验收：`build_release.ps1 -Stamp 20261226a -OvertonePayload .diag\pinned-overtone-261223` 生成 `WuWaLauncher-portable-0.6.0-20261226a.zip`，ExtractAssociatedIcon 确认 `WuWaLauncher.exe` 与 `WuWaLauncher-Standard.exe` 内嵌图标均为新 Logo；解压外 Standard exe 实机启动正常，标题栏与侧栏均显示 Logo；新增 `tests/test_logo.py`（测试数 526）。

- Mod 管理删除与外部目录即时同步：每行新增「删除」按钮，确认后调用 Timbre 原生 `delete_mods` 将文件夹移入 Windows 回收站并同步更新 Overtone profile/loadout（旧后端回退使用 `SHFileOperationW` + `FOF_ALLOWUNDO`）；新增 `core/mod_watch.py` 监视 Mod 库根集合（0.3s 轮询 + 0.25s 稳定），在资源管理器 / JASM 等外部新增、删除、改名 Mod 文件夹后自动刷新 Mod 管理列表，无需手动点刷新。真实 GUI 验收（隔离 Mod 库 + 真实 Timbre）：外部新增 `ExternalAdd` 0.64s、外部删除 0.54s 自动同步；两 Mod 外部加入 0.54s 后点击「删除」→ 确认框「移到回收站」→ 列表 1.76s 更新且保留另一个 Mod，`DeleteMe` 已进入回收站；另验证启用中的 Mod 调用 `delete_mods` 后 loadout 归零、文件夹进入回收站；新增 `tests/test_mods_watch.py`（测试数 536）。

- 拖影与性能优化（Phase 1–5）：`FlatSwitch` 重写为单 Canvas 控件并移除 Mod 页根/搜索框/旧复选框的 CTk 多层子窗口；Mod 列表改为按 mod id 行 diff（复用行与缩略图，仅创建新增行、销毁删除行），开关成功只更新目标行、删除成功只移除单行，不再全量 `refresh()`；状态徽标/开关/删除按钮统一垂直居中（72×32 徽标，详情列不再覆盖徽标列）。点击快照覆盖窗改为 owned window，并在模态对话框/原生文件框/最小化期间通过 `suspend/resume_click_overlay` 隐藏与抑制；Mod 页按钮设为 `atomic=False` 走单帧局部更新。新增 `<Unmap>/<Map>` 生命周期：最小化隐藏覆盖层、取消 remap/snapshot 定时器、只保留当前页；还原延迟 220ms/300ms 恢复与刷新快照。真实 GUI 验收：开关 0.55s 同行更新、删除 1.32s 只移除目标行、对齐误差 0px、选择卡/Folder/zip 流程无覆盖层残留、iconify 最小化/还原状态恢复；新增 `tests/test_widgets_switch.py`、`tests/test_window_lifecycle.py`、`tests/test_mods_ui_diff.py`（测试数 553）。

## 五、验证

- 553 个单元测试通过（`py -3.12 run_tests.py`）。
- 隔离环境实测（假游戏目录、临时 APPDATA）：隐藏 Timbre 启动 → `runtime_standing`
  → `deploy_runtime`（五件套）→ `set_tier` → `remove_runtime` → `check_updates`
  → `rescan` / `describe_library` / `set_mod_states` 全链路通过。
- 手动检查点：
  1. 干净机器首次启动 Overtone：自动 seed baseline → 原生部署五件套 →
     `overtone.log` 出现 `by overtone 26.1223.0`；
  2. 「Mod 管理」里能看到所有 Mod、能启用/停用/导入/重扫；
  3. 有新版本时出现「更新」按钮，点击后走 Timbre 更新包（不自动更新）；
  4. 全程不出现 Timbre 窗口/托盘。

## 六、注意

- 原生模式是默认路径；如需临时回退旧实现，可在 `data\config.json` 将
  `overtone_native_backend` 设为 `false`（不推荐）。
- Timbre 更新到更新版本后，启动器自动按原生命令契约调用；若未来官方改动 IPC
  导致契约不符，界面会给出错误提示，可先用回退开关。
- 隐藏后端在启动器退出时自动结束；若异常残留，可在任务管理器结束
  `timbre.exe`。
