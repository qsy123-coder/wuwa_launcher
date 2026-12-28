# 鸣潮 DX11 / DX12 三模式启动器 v0.6.13（Program Files 游戏目录提权部署 Overtone 运行时）

发布日期：2026-12-28

## 一、问题定位（DESKTOP-420QJ79 诊断包）

- 游戏安装在 `D:\Program Files\Wuthering Waves\Wuthering Waves Game`；
  启动器主进程为管理员（`admin=True`），隐藏 Timbre 运行在中权限
  （`elevated=False integrity=0x2000`）。
- Timbre 的 `deploy_runtime` 在写入游戏 `Client\Binaries\Win64` 时被拒绝访问：
  `dxcompiler.dll: 拒绝访问。 (os error 5) (Refused)`、
  `overtone.settings.json: 拒绝访问。 (os error 5) (Refused)`，后续
  `d3d12` / `native` / `start` 步骤未执行；游戏目录里没有 `dxgi.dll`、
  `d3d12.dll`、`version.dll`、`dxcompiler.dll`、`overtone.settings.json`。
- 启动器没有检查部署步骤是否失败，继续 `play_game` 启动游戏，游戏能进去但
  Overtone 从未注入：`%LOCALAPPDATA%\Overtone\wuwa\overtone.log` 不存在、
  `launch_result run=null`，所以按 Home 无反应、Mod 不生效。
- 该机运行的是 0.6.11；0.6.12 的旧格式描述自动升级也包含在本版中。

## 二、改动

- `core/overtone_mode.py`
  - 新增 `_runtime_files_missing()`、`_step_refused()`：
    检查 Timbre `deploy_runtime` 返回步骤是否出现 `Refused`/“拒绝访问”/
    `os error 5`，或部署步骤为空且五个运行时文件缺失。
  - 新增 `_deploy_runtime_with_launcher()`：在启动器已提权时，从
    `payload\overtone` / `%APPDATA%\Overtone\payload` 按官方映射复制五个固定
    文件到游戏 `Client\Binaries\Win64`：
    `overtone-dxgi.dll→dxgi.dll`、`overtone-d3d12.dll→d3d12.dll`、
    `overtone-start.dll→version.dll`、`dxcompiler.dll`、
    `overtone.settings.json`；被覆盖的旧文件备份到
    `<cache>\overtone-deploy-backup\<时间>\`，临时文件原子替换；
  - 新增 `_ensure_runtime_deployed()`：Timbre 部署被拒绝时自动走上述管理员
    兜底；启动器本身不是管理员时抛出 `E023 ELEVATION_REQUIRED`，由启动页
    提示「以管理员重启」；兜底后仍缺文件则报部署不完整；
  - `native_deploy()` 与 `_launch_native()` 的 `service.deploy()` 之后统一调用
    `_ensure_runtime_deployed()`，并在日志/返回值追加
    `launcher-elevated-deploy` 步骤。
  - 0.6.12 的 `upgrade_legacy_descriptions()`（旧格式 `format < 98` 升级）
    原样保留。
- `_launch_native()` / `native_deploy()` 在部署前也会通过
  `_upgrade_legacy_library_descriptions()` 升级库中旧格式描述，无需先打开 Mod 管理。
- 版本号 0.6.13，625 个单元测试通过。

## 三、验证

- 625 个单元测试通过（`py -3.12 run_tests.py`），新增：
  - Timbre 部署返回 `Refused` 时，提权启动器自动复制五个运行时文件并生成旧
    文件备份；
  - 非管理员遇到 `Refused` 时返回 `E023 ELEVATION_REQUIRED`；
  - 正常 `Wrote` 部署不会触发兜底复制；
  - 原生启动前自动升级旧格式 Mod 描述。
- 打包 exe 实测见交付说明（`--portable-check`、`--diagnose`、GUI 标题
  v0.6.13、正常退出无残留）。
