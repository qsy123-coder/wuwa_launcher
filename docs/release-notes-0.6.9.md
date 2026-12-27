# 鸣潮 DX11 / DX12 三模式启动器 v0.6.9（Overtone 自启循环修复）

发布日期：2026-12-27

## 一、0.6.8 诊断日志定位到的根因

PC1-20-213 上 0.6.8 诊断包记录了完整证据：

- `play_game` 启动 `Wuthering Waves.exe -dx12 -krqlv=hd`；
- 但 UE `BootstrapPackagedGame` 启动壳 `Wuthering Waves.exe` 会把命令行里的
  `-dx12` / `-d3d12` 剥离后再启动 `Client-Win64-Shipping.exe`，因此客户端实际收到：
  `Client-Win64-Shipping.exe Client -krqlv=hd`（没有任何 DirectX 参数）；
- 随后客户端进入自启循环：每约 0.5 秒产生一个新的 `Client-Win64-Shipping.exe`，
  父进程是上一个 `Client-Win64-Shipping.exe`，每个进程存活约 2.3–2.6 秒后
  `exit_code=0` 退出，3 分钟内出现 342 次，且从未创建任何窗口；
- 每次进程里 Overtone native 都能加载（`overtone.log` 有 `run started` 和
  `native D3D12 backend loaded`），但都没有走到第一次 DirectX 调用 / 窗口创建；
- 对照：第一个启动方式（DX11）经 XXMI 传入 `-krqlv=hd -dx11`，把 `-dx11` 保留给客户端，
  游戏可以正常启动。

## 二、修复

- `core/overtone_mode.py`：
  - `_launch_native` 启动后做 2.5 秒早期检查（`_detect_client_restart_loop`）：若在
    窗口内出现 ≥3 个不同的 `Client-Win64-Shipping.exe` PID，或首个 PID 已退出且出现
    新 PID，判定为 wrapper 自启循环；
  - 检测到循环时记录 WARNING，调用 `ProcessGuard` 结束反复重启的游戏/wrapper 进程，
    通过 Timbre 原生 `set_runtime_launcher` 把 `start_client_directly` 设为 `true`，
    重新调用 `play_game` 直启 `Client-Win64-Shipping.exe`（绕过 `Wuthering Waves.exe`
    启动壳）；直启后再次做 2.5 秒早期检查，若仍循环则报 E021 并提示导出诊断包；
  - 直启成功后 Timbre 的 `start_client_directly=true` 会保留，下次启动自动走直启。
- `core/diag_bundle.py`：`events.txt` 过滤掉无关的 VBScriptDeprecationAlert 噪音。

## 三、验证

- 610 个单元测试通过（`py -3.12 run_tests.py`），新增自启循环检测单元测试
  （三 PID 链判定为循环、单 PID 稳定进程不误判）。
- 打包产物仅重建 `WuWaLauncher-Standard.exe`，继续用约 15MB 轻量补丁包替换。
- 打包 exe 实测：`--portable-check` 成功，GUI 启动标题 v0.6.9，正常退出码 0 且无残留进程。
