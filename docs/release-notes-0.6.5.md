# 鸣潮 DX11 / DX12 三模式启动器 v0.6.5

发布日期：2026-12-27

本版修复打包版在**管理员/云电脑环境（explorer 也已提权）**下启动隐藏 Timbre 失败的问题，
并去掉 Standard 版启动界面时的无条件 UAC 提权提示。

## 一、修复提权环境下 Timbre 无法启动

诊断包（PC1-20-187 / Administrator，explorer 同在高权限）显示：
`启动中等权限 Timbre 失败：explorer 进程已提权，无法借出其令牌`，导致 Mod 管理加载和
DX12 Overtone 部署失败并误报 `[E030] 检查游戏目录权限`。

- `core/medium_process.py` 的 `spawn_medium` 改为多级中权限启动链：
  1. 优先借用 `explorer.exe` 的中权限令牌（普通用户环境与原行为一致，完整性级别必须为中）；
  2. explorer 已提权或不存在时，扫描同会话其它中权限进程（`ShellExperienceHost`、
     `StartMenuExperienceHost`、`SearchHost`、`RuntimeBroker`、`sihost`、`ctfmon`、
     `TextInputHost`、`ApplicationFrameHost`）并借用其令牌；
  3. 都不可用时（Administrator / 关闭 UAC / 无中权限进程的云电脑）：从当前令牌创建受限令牌
     （`CreateRestrictedToken` 禁用最高权限 + `LUA_TOKEN`），设置
     `TokenIntegrityLevel = Medium (S-1-16-8192)`，启用所需特权后创建隐藏宿主；
  4. 仍失败才以当前权限直接启动（仅作最后兜底），并记录每步失败原因。
- `TimbreClient` 增加 `WUWA_TIMBRE_NO_MEDIUM=1` 调试开关；`native_deploy` 对 Timbre 启动类
  错误给出「内置 Timbre 后端启动失败，查看 medium-process / timbre.log」提示，不再误报游戏目录权限。
- 实测：静默派生中权限令牌可启动 26.1224.0 隐藏 Timbre，WebView2/CDP 就绪，
  `mod_index` 返回测试 Mod；explorer 令牌路径同样通过。

## 二、Standard 版启动不再自动请求管理员权限

- `WuWaLauncher-Standard.exe` 启动界面时不再调用 `ShellExecuteW("runas")` 弹 UAC；
  以当前用户权限直接打开窗口（日志 `startup_elevation=deferred`）。
- 需要管理员权限的操作（启动/切换模式、部署、修复/回退等）在窗口内弹出
  「需要管理员权限」确认框，点「以管理员重启」后先释放单实例互斥量、再提权重启，
  在新窗口中继续操作；取消则留在当前窗口并提示。
- 管理员清单版 `WuWaLauncher.exe` 行为保持不变；`--no-admin` 仍跳过管理员要求。
- 非管理员普通环境下启动器直接以中权限运行，隐藏 Timbre 直接启动，不再需要借用令牌。

## 三、验证

- 599 个单元测试通过（`py -3.12 run_tests.py`），新增 `tests/test_medium_process.py` 覆盖
  令牌选择顺序、派生中权限令牌、直接兜底、管理员重启提示与启动不自动提权。
- 真实测试：
  - 源码 GUI 以非管理员直接启动（不带 `--no-admin` / `WUWA_NO_ELEVATE`）窗口正常出现，
    日志 `gui: is_admin=False ... startup_elevation=deferred`，隐藏 Timbre 直接启动成功；
  - 强制走派生中权限令牌路径启动隐藏 Timbre（屏蔽 explorer 与其它进程令牌），
    `mod_index` IPC 返回 Mod 列表成功（约 2.8 秒）；
  - 通过 explorer 中权限令牌路径启动隐藏 Timbre 成功（约 2.8 秒）；
  - 打包产物 `dist\WuWaLauncher-portable-0.6.5-20261227a.zip` 实测：
    `WuWaLauncher-Standard.exe` 直接启动不弹 UAC（`gui: is_admin=False ...
    startup_elevation=deferred`），窗口正常显示，隐藏 Timbre 启动成功；
    `--switch overtone --no-launch --no-admin` 走原生 `deploy_runtime` 成功，
    `--switch dx11 --no-launch --no-admin` 恢复 DX11 成功；优雅关闭后
    `last-run.json` 为 `phase=exit, code=0`，无残留宿主或 `timbre.exe` 进程。

## 四、注意

- 云电脑/网维环境若安全软件拦截 `CreateProcessAsUser` 等令牌调用，仍会在日志中给出具体
  Win32 错误码并回退到当前权限直接启动。
- 启动游戏时如当前非管理员，仍会按需弹出窗口内「以管理员重启」提示；游戏 exe 自身需要的
  UAC 提示保持原样。
