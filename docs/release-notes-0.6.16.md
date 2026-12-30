# 鸣潮 DX11 / DX12 三模式启动器 v0.6.16（同步 Timbre/Overtone 游戏安装目录）

发布日期：2026-12-30

## 一、问题定位（诊断包 WuWaDiagnostics-ZFJ-20261230-131201）

- 用户启动 DX12 Overtone 失败并回退 DX11，界面报：
  `[E030] Overtone 运行时部署失败（Timbre 原生） 处理：检查游戏目录权限，或重启启动器后重试`。
- 诊断信息：
  - 启动器配置 `game_root = D:\KuroGames Launcher\Wuthering Waves Game`（实际存在且完整）；
  - Timbre 配置 `%APPDATA%\com.timbre.app\games\wuwa\config.json` 的
    `game_folder = D:\Wuthering Waves\Wuthering Waves Game`（旧路径，已失效）；
  - Overtone `%APPDATA%\Overtone\settings.ini` 的 `[Game.wuwa] Install` 同样是旧路径；
  - Timbre 日志 `deploy_runtime` 返回
    `[NotFound] not found: no Wuthering Waves install is set; choose its folder in Settings`。
- 根因：游戏被移动/重装到新目录后，启动器只填「缺失」的 `game_folder` / `Install`，
  不覆盖已有的旧路径；Timbre 又在启动时缓存了旧安装路径，于是 `deploy_runtime`
  找不到游戏目录。旧版 E030 还把该错误误报成“检查游戏目录权限”。
- 用户当时运行的是 0.6.11（无 0.6.13 的管理员兜底部署），但 0.6.15 同样存在旧路径
  不同步的问题，因此本版在最新代码上统一修复。

## 二、改动

- `core/timbre_client.py`
  - `ensure_game_provision()` 返回是否改写配置；当传入的 `install` 目录存在且与
    Timbre 现有 `game_folder` 不同（或为空）时，强制同步为启动器当前游戏根目录；
    `mods_root`、`loader`、`enable_on_import` 等其它字段保持不变；
    `install` 路径不存在时不覆盖已有有效配置。
- `core/timbre_service.py`
  - `provision()` 检测到 Timbre 游戏配置被改写时调用 `client.stand_down()`，
    让下一次 IPC 启动新的隐藏 Timbre 读取新路径，避免复用内存里的旧安装路径；
    返回值加入 `game_config_changed`。
- `core/overtone_mode.py`
  - 新增 `ensure_overtone_install()`：已有 `settings.ini` 的 `[Game.wuwa] Install`
    为空或指向旧路径、且启动器游戏目录存在时，只替换 `Install=` 行，保留
    `Library`、`StartClientDirectly`、`LaunchArguments`、CRLF 等其余内容；
  - `ensure_overtone_library()` 同样会同步过期 `Install`；
  - `native_provision()` 在原生部署/启动/Mod 管理前同步 Overtone 游戏目录，并在
    `settings.ini` 改写时 `stand_down()` 隐藏后端；
  - `native_deploy()` / `_launch_native()` 遇到
    `no Wuthering Waves install is set` 时给出准确提示“Timbre 未识别到游戏安装目录”，
    不再误报权限问题。
- 版本号 0.6.16，647 个单元测试通过。

## 三、验证

- 647 个单元测试通过（`py -3.12 run_tests.py`），新增 `tests/test_game_path_sync.py`：
  - 旧 `game_folder` 同步为新目录且保留 `mods_root/loader/enable_on_import`；
  - 不存在的安装路径不会覆盖已有配置；
  - 配置改写时 `TimbreService.provision()` 调用 `stand_down()`，第二次相同路径不重启；
  - `ensure_overtone_install()` 只改 `Install=` 且保留 Library/其它键/CRLF；
  - `ensure_overtone_library()` 会同步过期 `Install`；
  - `native_provision()` 同步 settings.ini 并触发隐藏后端重启；
  - `native_deploy()` 对 NotFound 给出准确的游戏目录提示。

- 打包版真机验证（`WuWaLauncher-Standard.exe`，隔离 `%APPDATA%` + 临时假游戏目录，
  预置诊断包同款过期路径 `D:\Wuthering Waves\Wuthering Waves Game`）：
  - 窗口标题 `鸣潮 DX11 / DX12 三模式启动器  v0.6.16`；
  - 启动/打开 Mod 管理后，`%APPDATA%\com.timbre.app\games\wuwa\config.json`
    的 `game_folder` 与 `%APPDATA%\Overtone\settings.ini` 的 `[Game.wuwa] Install`
    均自动更新为当前游戏根目录，同时保留 `Library`、`loader`、`enable_on_import` 等字段；
  - `startup.log` 记录 `overtone-native: 已同步 Overtone 游戏目录 ...` 与
    `overtone-native: 已同步 Timbre 游戏目录 ...（已重启隐藏后端以加载新配置）`；
  - 关闭窗口后 `last-run.json` 为 `phase=exit, code=0`。
