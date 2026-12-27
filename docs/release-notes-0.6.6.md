# 鸣潮 DX11 / DX12 三模式启动器 v0.6.6（诊断补丁）

发布日期：2026-12-27

本版**只补充诊断日志**，不改变启动策略与权限回退顺序，用于定位
PC1-20-213（Administrator / explorer 提权）上
`Timbre 中等权限宿主失败：PermissionError: [WinError 5] 拒绝访问。` 的根因。

## 一、新增诊断日志

- `core/timbre_host.py`
  - 启动时记录 `request` 路径、宿主令牌摘要（`elevated` / `elevation_type` /
    `has_restrictions` / `integrity`）与 `exe` / `cwd` / `result` 路径的存在性和访问结果；
  - 记录分步阶段：`read_request` / `check_owner` / `popen_timbre` /
    `hide_windows` / `write_ready` / `wait_owned`；
  - 失败时写出完整 traceback（`startup.log` + `crash-*.txt`），记录失败步骤、
    `whoami /groups` 输出，以及 `icacls` 对 `exe` / `cwd` / `result` 的权限输出；
  - 先写回失败结果，再收集耗时诊断，保证主进程能及时拿到错误。
- `core/medium_process.py`
  - 逐条记录 explorer 令牌与同会话中权限候选进程的失败原因
    （找不到进程 / OpenProcess 错误 / 已提权 / 完整性级别不对 / CreateProcess 失败），
    以及候选进程数量；
  - 成功路由日志附带宿主进程 `exit_code`，非 0 时以 WARNING 记录。
- `core/timbre_client.py`
  - 记录实际发给中权限宿主的命令、工作目录、request/result 路径；
  - 等待宿主超时和宿主导出差错时记录原始 `ready.json` 内容。

## 二、验证

- 602 个单元测试通过（`py -3.12 run_tests.py`），新增
  `tests/test_timbre_host_diag.py` 与 `test_each_route_failure_is_logged` 覆盖
  宿主失败步骤/traceback 记录与各级令牌回退日志。
- 打包验收：只重新构建 `WuWaLauncher-Standard.exe`（46,678,016 字节），复制到
  0.6.5 便携目录覆盖同名文件后实测：
  - `--portable-check` / `--bootstrap` 成功；
  - GUI 正常启动（窗口标题 v0.6.6），`startup_elevation=deferred`，隐藏 Timbre 启动成功，
    关闭退出码 0、无残留 `timbre.exe` / 宿主进程；
  - 用 `--timbre-host` 指向目录触发 `PermissionError: [WinError 5] 拒绝访问。`，
    `startup.log` 记录 `步骤=popen_timbre`、完整 traceback、令牌摘要、`whoami /groups`
    与 `icacls`，`ready.json` 返回 `ok=false`。
- 轻量补丁包 `dist\WuWaLauncher-Standard-0.6.6-patch.zip`（约 15.3MB，只含替换 exe
  与说明），无需重传完整 883MB 便携包。
