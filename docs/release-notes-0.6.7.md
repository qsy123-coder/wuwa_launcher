# 鸣潮 DX11 / DX12 三模式启动器 v0.6.7（权限修复）

发布日期：2026-12-27

本版修复 PC1-20-213（Administrator / explorer 同提权云电脑）上 0.6.6 诊断日志定位到的
隐藏 Timbre 启动失败根因。

## 一、根因

0.6.6 诊断日志显示：

- explorer（pid 3920）以及同会话全部 5 个中权限候选进程（explorer.exe 14700、
  ShellExperienceHost、sihost、ctfmon、TextInputHost）都已提权，只能走**派生中权限令牌**；
- 宿主进程通过派生令牌成功启动，令牌为
  `elevated=False elevation_type=1 has_restrictions=True integrity=0x2000`；
- 宿主内所有 `subprocess.Popen`（包括 `timbre.exe`、`whoami.exe`、`icacls.exe`）都在
  `subprocess._get_handles` 的 `CreatePipe(None, 0)` 处报
  `PermissionError: [WinError 5] 拒绝访问。`；
- 原因是派生受限令牌的默认 DACL 只包含 `Administrators`（受限后为仅拒绝组）和
  SYSTEM，没有当前用户 SID，创建匿名管道等使用默认 DACL 的对象被拒绝。

## 二、修复

- `core/medium_process.py`
  - `_synthesized_medium_token` 创建受限 Medium 令牌后，显式设置包含当前令牌用户 SID
    （`TokenUser`）与 SYSTEM 的默认 DACL（`TokenDefaultDacl`），恢复普通用户令牌的
    默认对象权限；设置失败会写入 `startup.log` WARNING。
- `core/timbre_host.py`
  - 启动 Timbre 时显式传 `stdin=subprocess.DEVNULL`（stdout/stderr 本就为 DEVNULL），
    让 Python `_get_handles` 不再调用 `CreatePipe`；
  - 若 `subprocess.Popen` 仍抛 `OSError`，回退到 ctypes 原生 `CreateProcessW`
    （`_create_process_native` + `_NativeProcess`，无管道句柄）；
  - 失败诊断用的 `whoami /groups`、`icacls` 从 `capture_output` 管道改为临时文件重定向
    + `stdin=DEVNULL`，保证在受限令牌下也能采集。

## 三、验证

- 604 个单元测试通过（`py -3.12 run_tests.py`），新增：
  - `test_run_host_uses_native_create_process_when_popen_denied`（Popen 被拒时走原生
    CreateProcessW 并成功写 ready）；
  - `test_synthesized_token_has_user_default_dacl`（派生令牌默认 DACL 可查询）。
- 轻量补丁：只替换 `WuWaLauncher-Standard.exe`（`dist\WuWaLauncher-Standard-0.6.7-patch.zip`，
  约 15MB），无需重传完整便携包。
- 打包产物实测（覆盖到 0.6.5 便携目录后）：
  - `--portable-check` / `--bootstrap` 成功；
  - GUI 正常启动（标题 v0.6.7），隐藏 Timbre 启动成功，退出码 0、无残留；
  - `--timbre-host` 指向目录触发 `CreateProcess` 失败时，`startup.log` 正确记录
    `改用 CreateProcessW`、失败步骤、traceback，且 `whoami /groups` / `icacls` 输出了
    真实权限信息（不再是 PermissionError）。
