# 鸣潮 DX11 / DX12 三模式启动器 v0.6.14（Mod 管理可更改库目录）

发布日期：2026-12-29

## 一、功能

- 「Mod 管理」页库目录右侧新增 **「更改文件夹」** 按钮：
  - 点击后弹出目录选择框，初始目录为当前 Overtone/Timbre 库目录；
  - 如果选中的是 WWMI 根目录（含 `d3dx.ini` 和 `Mods\`），自动使用其下的
    `Mods` 子目录；选中的是具体目录则直接作为库目录；
  - 应用时同步更新：
    - `%APPDATA%\Overtone\settings.ini` 的 `[Game.wuwa] Library`（即使已有值也强制替换）；
    - `%APPDATA%\com.timbre.app\games\wuwa\config.json` 的 `mods_root`；
    - 新库目录缺少 `overtone.profile.toml` 时创建最小空 profile（`version=2`、`selected=[]`）；
    - 启动器配置 `overtone_library`，后续 `OvertoneLauncher._preferred_library()` 优先采用该显式目录；
  - 原生后端下通过 `TimbreService.set_library()` 写入 Timbre 配置并 `stand_down()` 隐藏后端，
    下一次 IPC 调用（刷新列表）会用新 `mods_root` 重启 Timbre；
  - 旧后端下直接更新 Timbre 配置文件（若存在），不启动 Timbre；
  - 切换完成后横幅提示「Mod 库目录已切换：<路径>」并自动刷新 Mod 列表。
- 用于解决「Mod 管理显示的库目录」与「设置里 WWMI 路径下的 `Mods`」不一致的问题：
  用户现在可以手动把 Mod 管理库目录指向设置 WWMI 路径下的 `Mods`（或任意其他库）。

## 二、改动

- `core/timbre_client.py`：新增 `TimbreClient.set_game_library(library)`，强制写
  `games/wuwa/config.json` 的 `mods_root`（保留其它字段）。
- `core/timbre_service.py`：新增 `TimbreService.set_library(library)`，写配置后
  `stand_down()` 释放隐藏 Timbre，下一次调用按新库重启。
- `core/overtone_mode.py`：
  - 新增 `set_overtone_library(mods_dir, install_dir=None, service=None)`；
  - `_preferred_library()` 先采用 `config.overtone_library` 显式目录，再按 JASM/`wwmi_dir\Mods` 回退。
- `gui/mods_window.py`：库目录行增加「更改文件夹」按钮；`_resolve_library_choice()` 识别 WWMI 根目录；
  `on_change_library()` / `_library_changed()` 处理选择、切换、保存配置与刷新；`_set_busy` 同步禁用该按钮。
- 版本号 0.6.14，632 个单元测试通过。

## 三、验证

- 632 个单元测试通过（`py -3.12 run_tests.py`），新增：
  - `TimbreClient.set_game_library` 只替换 `mods_root`、保留 `game_folder` 等字段；
  - `TimbreService.set_library` 调用 `stand_down()`；
  - `set_overtone_library` 更新已有 settings.ini 的 `Library`、创建缺失 profile、调用原生服务/更新 Timbre 配置；
  - `_preferred_library()` 尊重显式 `overtone_library`；
  - WWMI 根目录自动解析为 `Mods`。
- 隔离环境实测：`TimbreService.set_library(newlib)` 后 Timbre 重启日志读取
  `wuwa's library is <newlib>`，timbre 配置与 Overtone settings.ini 均指向新库。
- 打包 exe 实测见交付说明。
