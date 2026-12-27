# 鸣潮 DX11 / DX12 三模式启动器 v0.6.10（Overtone 自启循环继续定位）

发布日期：2026-12-27

## 一、0.6.9 诊断结果

0.6.9 在 PC1-20-213 上：

- wrapper 启动（`Wuthering Waves.exe -dx12 -krqlv=hd` → `Client -krqlv=hd`）
  触发自启循环后被检测；
- 自动切换到 Timbre `start_client_directly=true` 直启
  `Client-Win64-Shipping.exe -dx12 -krqlv=hd`，**仍然出现同样的自启循环**：
  每约 0.5 秒由当前 Client 拉起下一个 Client，均未创建窗口、未写新的 Client.log；
- 说明 `Wuthering Waves.exe` 剥离 `-dx12/-d3d12` 不是唯一原因，循环发生在
  DX12 启动的客户端初始化早期（在 UE 打开 Client.log / 第一次 DirectX 调用之前）。

## 二、0.6.10 新增诊断与回退

- `core/overtone_mode.py`
  - 进程快照/进程出现日志增加 `token`（`elevated`、`integrity`，通过
    `OpenProcessToken`/`GetTokenInformation` 读取游戏进程令牌）；
  - 循环判定后先等待首个进程自然退出（最多 3.5 秒），让 watcher 记录真实
    `exit_code`，再结束剩余进程；
  - 在 Timbre 直启仍循环后，新增**启动器提权直启**回退：`ProcessGuard` 清理循环进程，
    用 `ShellExecuteW("runas")` 直接启动
    `Client\Binaries\Win64\Client-Win64-Shipping.exe -dx12 -krqlv=<tier>`，记录
    ShellExecuteW 返回值、进程令牌、命令行并再次做 2.5 秒循环检查；成功后继续启动流程。
- `core/diag_bundle.py`
  - 新增收集：`Client\Saved` 根目录、`KRLauncherGameRestarting.lock`、
    `PatchTemp`、`Saved\Resources`、`LauncherBridge`、`Client\Resources`、
    `Win64\reboot.bat`、`cgsdk_.log`、`GameUserSettings.ini`、`Engine.ini`；
  - `Client\Saved\Logs` 改为按 mtime 取最新 6 个（含 `cgsdk_.log`），递归收集
    `LauncherBridge/PatchTemp/Resources` 下日志/配置；
  - 配置文件副本增加 `GameUserSettings.ini`、`Engine.ini`；
  - `events.txt` 过滤 `Microsoft-Windows-Security-SPP` 噪音。

## 三、验证

- 611 个单元测试通过（`py -3.12 run_tests.py`），新增游戏进程令牌摘要测试。
- 打包产物仅重建 `WuWaLauncher-Standard.exe`，继续用约 15MB 轻量补丁包替换。
- 打包 exe 实测：`--portable-check` 成功；`--diagnose` 生成包含
  `GameUserSettings.ini`、`Engine.ini`、`cgsdk_.log` 等新条目；GUI 标题 v0.6.10，
  正常退出无残留。
