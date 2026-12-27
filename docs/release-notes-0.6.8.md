# 鸣潮 DX11 / DX12 三模式启动器 v0.6.8（DX12 Overtone 启动诊断）

发布日期：2026-12-27

本版**只补充诊断日志与诊断包内容**，不改变启动策略，用于定位 PC1-20-213 上
DX12 Overtone 点击启动后「任务管理器里有鸣潮进程，但游戏窗口一直不出现」的根因。

## 一、0.6.7 日志已确认的现象

- 权限问题已解决：Timbre 通过派生中权限宿主正常启动，`deploy_runtime` 成功部署五件套，
  `play_game` 被调用并返回，启动器日志显示 `界面：DX12 Overtone 已启动`。
- 但 `overtone.log` 从 14:56:42 到 15:00:37 出现 **401 次** `run started`（约每 0.52 秒
  一个新进程），每次只有三行 native 初始化日志，没有 `library ... drawn` / `event=load`；
  最新 `Client.log` 仍是 14:43（DX11 那次），没有新的 CrashSight 日志。
- 15:00:26 的诊断快照中同时存在 4 个 `Client-Win64-Shipping.exe`，进程列表里没有
  `Wuthering Waves.exe`；无法从当前日志知道是谁在反复拉起客户端、客户端以什么参数启动、
  进程退出码是什么、为什么没有窗口。
- 用户确认第一个启动方式（DX11）可正常进游戏，问题只在 DX12 Overtone。

## 二、新增诊断日志

- `core/overtone_mode.py`
  - `_launch_native` 记录：档位选择（requested/chosen/selected/explicit/follow_game）、
    `keep_play_tier` 调用、启动前后 `runtime_launcher` 完整 JSON、部署步骤、
    `play_game` 返回值和最终 `launch_result`。
  - 新增游戏进程监视（`_ensure_game_process_watch`，启动后监视 300 秒）：
    - 每次出现 `Client-Win64-Shipping.exe` / `Wuthering Waves.exe` 记录 PID、父进程 PID、
      父进程名称/exe/命令行、自身 exe/命令行/创建时间（前 80 次）；
    - 为每个新进程挂等待线程，记录退出码与存活时间；
    - 轮询可见窗口，记录游戏进程创建的窗口标题/窗口类；
    - 记录 `进程快照[watch-start]` / `进程快照[after_play]`（含窗口列表与完整进程行）。
- `core/diag_bundle.py`
  - 新增 `processes.txt`：所有进程的 pid/ppid/name/exe/cmdline/create_time/username（JSON 行）；
  - 新增 `events.txt`：最近 30 分钟 Windows Application 日志中的错误/警告与
    Application Error / Hang / Windows Error Reporting 事件；
  - `files.json` 增加目录列表（`Client\Saved\Logs`、`Client\Saved\Crashes`、CrashSightLog、
    `%LOCALAPPDATA%\Overtone`、`%LOCALAPPDATA%\Overtone\wuwa`、CrashReportClient 等）及
    Timbre/Overtone 配置文件存在性；
  - 日志收集增加 `Client\Saved\Crashes` 下文件与 `%LOCALAPPDATA%\CrashReportClient\Saved\Logs`；
  - 配置副本增加 `Timbre-wuwa-config.json`、`Overtone-payload.ini`、`Overtone-kept.toml`、
    `UserEngine.ini`、`launcherDownloadConfig.json`。

## 三、验证

- 608 个单元测试通过（`py -3.12 run_tests.py`），新增 `tests/test_launch_diag.py` 覆盖
  进程过滤、进程监视日志（父进程/窗口/退出码）与 `processes.txt` 生成。
- 打包产物仅重建 `WuWaLauncher-Standard.exe`，继续使用 15MB 级补丁包替换即可。
- 打包 exe 实测：`--diagnose` 生成的诊断包包含 `processes.txt`、`events.txt` 及新增配置
  副本（`Timbre-wuwa-config.json`、`launcherDownloadConfig.json`、`Overtone-payload.ini`、
  `Overtone-kept.toml` 等）；GUI 启动标题 v0.6.8，退出码 0 且无残留进程。
