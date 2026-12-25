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
- 消除页面切换与启动残影：每个页面放在独立的 owned 无边框顶层表面中（侧栏、顶栏与页面内容在同一表面内），切换时只提升目标表层，由 DWM 原子交换；设置子标签同样使用独立表面；启动时全部预构建并透明预热，准备完成后一次 `reveal`。60fps 无损录屏逐帧验证：8 次页面切换、8 次设置子标签切换、启动显示均严格单帧变化（过渡帧 old=0/new=1，无旧新混合帧、无逐控件重绘）；启动阶段一次性设定窗口几何、首帧后预热其余页面，Mod 页延迟刷新、备份列表异步读取与目录签名缓存。修复拖动/缩放窗口时页面表面散架：所有页面表面统一声明为主窗口的 owned 顶层，主窗口通过 `WM_WINDOWPOSCHANGED` 钩子同步移动/缩放全部卫星表面（含设置子标签），拖动期间冻结几何重采样；设置子标签表面自带静态标签栏副本，避免标签高亮与内容分帧/错位。其他页内点击（模式卡、开关、分段、普通按钮）通过置顶快照覆盖层实现原子更新：点击时先覆盖旧画面，等 Tk 后台重绘完成后再揭示最终画面，消除多帧残影；移除按钮延迟 140ms 的按压回弹重绘。
- 修复把 zip / exe / 文件夹拖进窗口时启动器直接退出：`WM_DROPFILES` 窗口过程
  不再从 ctypes 回调里重入 Tk/Tcl（会破坏主循环 GIL 线程状态并触发
  `PyEval_RestoreThread` 致命错误），改为只入队路径，由 Tk 主循环定时轮询处理。

## 五、验证

- 453 个单元测试通过（`py -3.12 run_tests.py`）。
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
