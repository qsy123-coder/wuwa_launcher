# 鸣潮 DX11 / DX12 三模式启动器 v0.6.12（旧格式 Mod 描述自动升级）

发布日期：2026-12-28

## 一、问题定位

- 12-28 安装的余烬系列 Mod 压缩包带有旧版 Overtone DX12 导出工具写出的
  `overtone.mod.toml`（如安娜 `format = 91`、芙露德莉斯 `format = 79`）。
- Timbre 26.1224.0 的 `describe_library` 把已有描述的 Mod 记为 `already`
  （日志 `describe 3 described, 7 already, 0 refused`），不会重写旧格式；
  Overtone 26.1224.0 只读 `format = 98`，`.overtone/export.toml` 记录：
  `model_refused = "the description states format 91, older than this build reads; this build reads format 98"`，
  Mod 管理/界面提示“来自较旧的 timbre”。
- 检查更新显示最新版是正确的：本机与索引缓存里 Timbre 最新就是 26.1224.0
  （2026-12-24 发布，description 契约 98）。要修的是 Mod 描述格式，不是更新 Timbre。

## 二、改动

- `core/overtone_mods.py`
  - 新增 `upgrade_legacy_descriptions(root)`：扫描库里所有 `overtone.mod.toml`
    （含 `.overtone/base` 副本），对 `0 < format < 98` 仅把 `format = N` 改为
    `format = 98`，其余字节与 CRLF/LF 换行原样保留，失败跳过；
    原文件备份为 `overtone.mod.toml.legacy-<旧格式>-<时间>.bak`；
  - 已隔离实测 Timbre 26.1224.0 自带迁移对 43/63/66/79/82/91/92/97 都只改
    format 行，本函数与该迁移一致；
  - 官方跟随模式（`overtone_official`）下不改描述，由官方 Timbre 管。
  - `sync_from_prefix()` 每次同步先升级旧格式，结果写入
    `ModSyncReport.legacy_upgraded`（`summary`/`to_dict` 可见）。
- `core/overtone_import.py`：`run_intake` 启动 Timbre 前先升级旧格式描述。
- `core/overtone_mode.py`：`_auto_intake` 计算未描述列表前先升级。
- `app.py`：拖入安装完成后先升级旧格式描述，再调用 Timbre
  `rescan` / `describe_library`。
- `gui/mods_window.py`：打开/刷新 Mod 管理（原生与旧后端）、点「Timbre 导入」
  时都会自动升级旧格式，并在横幅提示“已升级旧格式描述 N 个”。
- 版本号 0.6.12，621 个单元测试通过。

## 三、验证

- 621 个单元测试通过（`py -3.12 run_tests.py`），新增：
  - 旧格式 91/79 升级为 98、其余字节与 CRLF 不变、生成 `.legacy-*.bak` 备份、
    二次执行无变化；
  - 官方模式保持原样；
  - `sync_from_prefix()` 报告 `legacy_upgraded` 且 Mod 变为可读。
- 隔离副本实测：安娜副本 `format 91 → 98`、芙露德莉斯副本 `format 79 → 98`
  后，字节仅首行 format 变化，Timbre `rescan`/`mod_index` 正常。
- 打包 exe 实测见交付说明（`--portable-check`、`--diagnose`、GUI 标题 v0.6.12、
  正常退出无残留）。
