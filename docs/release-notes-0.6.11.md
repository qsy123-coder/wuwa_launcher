# 鸣潮 DX11 / DX12 三模式启动器 v0.6.11（Overtone 提权直启固化 + 弹窗取证）

发布日期：2026-12-27

## 一、0.6.10 诊断结果

0.6.10 在 PC1-20-213 上提权直启成功：

- `ShellExecuteW=42` 启动
  `Client\Binaries\Win64\Client-Win64-Shipping.exe -dx12 -krqlv=hd`，
  pid 6452 稳定（`churn=False pids=[6452]`，令牌 `elevated=True integrity=0x3000`）；
- 游戏窗口 `UnrealWindow`（标题「鸣潮」）出现，`Client.log` 进入 D3D12 RHI 与
  着色器预编译（15:44:53 进度 3%，包体 SHA-1 校验持续进行）；
- 启动约 20 秒后出现 `pid=6452 title="" class="#32770"` 对话框。0.6.10 只记录
  顶层窗口标题/类名，取不到对话框正文（正文在子控件 `Static`/`DirectUIHWND`
  里），因此需要补充窗口子控件文本与截图；
- `Client.log` 中的 `KuroSDKWindows: 初始化失败，请重新初始化SDK`、
  `更新渠道事件失败`、`不可使用push push 初始化失败` 在 15:06/15:07/15:08
  能正常登录的 DX11 备份日志里同样各出现 1 次，属于正常初始化流程，
  不是本次弹窗的直接证据。

另外，0.6.10 每次启动仍会先走一遍 Timbre `play_game`（wrapper 循环 → 直启
循环）再回退提权直启，浪费约 10 秒并产生大量循环进程日志。

## 二、0.6.11 改动

- 新增 `core/window_probe.py`：
  - `enumerate_windows()` 枚举可见顶层窗口，返回 `hwnd`/`pid`/`title`/`class`/
    `rect`/`owner`/`enabled`，并对对话框及游戏窗口用 `SendMessageTimeoutW`
    跨进程读取子控件文本（`WM_GETTEXT`/`WM_GETTEXTLENGTH`，兼容 Static/Button/
    DirectUI 等）；
  - `capture_window_png()` 用 Pillow `ImageGrab` 按窗口 rect 截图（加 8px 边距、
    裁剪到虚拟桌面内），失败时逐级降级参数重试，不抛异常。
- `core/overtone_mode.py`：
  - 进程监视的「游戏窗口出现」日志现在包含 `hwnd`/`rect`/`texts`/`text`，
    窗口去重改用 `hwnd`（同一进程多个空标题弹窗不再互相覆盖）；
  - 对 `#32770`、空标题或带子控件文本的非 `UnrealWindow` 窗口，自动保存
    `dialog-<pid>-<hwnd>-<时间>.png` 到启动器日志目录，并在日志中记录
    `screenshot` 路径；
  - **提权直启固化**：配置新增 `overtone_elevated_direct`（默认 `false`）。
    首次回退提权直启且 2.5 秒早期检查稳定后自动置 `true` 并写入
    `config.json`；之后启动仍执行 Timbre `play_tiers`/`deploy`/`keep_play_tier`，
    但跳过 `play_game`，直接 `ShellExecuteW("runas")` 启动
    `Client-Win64-Shipping.exe -dx12 -krqlv=<tier>`。若已保存模式下仍循环或
    启动失败，自动清除该标记以便下次回退到 Timbre 流程。
- `core/diag_bundle.py`：
  - 新增 `windows.txt`：全部可见顶层窗口（含进程名、标题、类名、rect、
    owner、子控件文本）；
  - 导出诊断包时截取游戏进程窗口、`#32770` 及标题/文本含
    `错误/失败/警告/提示/异常/崩溃/无法/Error/Failed/Warning/Crash` 等关键字
    的窗口到 `windows/win-<pid>-<hwnd>.png`，索引写入
    `windows/INDEX.txt`；
  - 日志收集支持启动器日志目录里的 `dialog-*.png` / `window-*.png`
    会话截图（≤8MB）；
  - 配置副本额外收集 `KrPcSdk_Mainland/Config.txt`。

## 三、验证

- 618 个单元测试通过（`py -3.12 run_tests.py`），新增：
  - 保存的 `overtone_elevated_direct=true` 跳过 Timbre `play_game`、直接
    `ShellExecuteW runas` 启动 `Client-Win64-Shipping.exe -dx12 -krqlv=hd`；
  - 提权直启配置写入/读取/清除；
  - 对话框子控件文本与截图记录、`windows.txt` 生成、诊断包窗口截图索引。
- 打包产物：完整便携包
  `dist\WuWaLauncher-portable-0.6.11-20261227.zip`（管理员版 + 标准版 + payload，
  2593 个文件，约 883 MB），以及仅替换 `WuWaLauncher-Standard.exe` 的约 15MB
  轻量补丁包。
- 打包 exe 实测（完整包解压后）：`--portable-check` 成功
  （`payload_version=2026.12.27.1637`）；`--diagnose` 生成包含
  `windows.txt`、`windows/INDEX.txt` 的诊断包；GUI 标题
  「鸣潮 DX11 / DX12 三模式启动器 v0.6.11」，正常退出码 0，
  `last-run.json` 为 `phase=exit, code=0`，无残留 `timbre.exe` / 宿主进程。
