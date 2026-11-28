# 鸣潮 DX11 / DX12 双模式启动器 v0.2.17

发布日期：2026-11-25

## 修复：XXMI 树被替换/丢失 add-on 后，普通启动不再自动补回，DLSS5 不加载

诊断包 `DESKTOP-18F8U6G-...-220123`（0.2.16，本地机器，`C:\XXMI`）：

```text
21:53:35  设置：XXMI 不完整 C:\XXMI（缺少 reshade\d3d12.dll）
21:53:35  repair: 已从内置 XXMI 补齐 1 个文件: C:\XXMI\WWMI\reshade\d3d12.dll
21:53:40  界面：开始 DX11
21:54:47  [E033] RenoDX DLSS add-on 未在日志中出现      ← 等了 60 秒
21:55:00  bootstrap: 复用已安装的 XXMI C:\XXMI
21:55:00  bootstrap: 冲突清理完成 moved=3 installed=2 ... runtime=nvngx_dlssnr_40.dll
21:55:37  界面：DX11 已启动
21:58:59  （C:\XXMI\WWMI 被重新复制，Core/d3dx.ini/d3d11.dll mtime 更新）
21:59:12  设置：XXMI 不完整 C:\XXMI（缺少 reshade\d3d12.dll）
21:59:12  repair: 已从内置 XXMI 补齐 1 个文件: ...\d3d12.dll
21:59:22  界面：开始 DX11
22:00:28  [E033] RenoDX DLSS add-on 未在日志中出现      ← 又等 60 秒
```

ReShade 日志（21:59 那次）：

```text
21:59:28  ReShade 6.8.0.3 从 C:\XXMI\WWMI\reshade\d3d12.dll 注入
21:59:45  Searching for add-ons (*.addon, *.addon64) in 'C:\XXMI\WWMI\reshade' ...
21:59:47  Searching for add-ons (*.addon, *.addon64) in 'C:\XXMI\WWMI\reshade' ...
21:59:47  Running on NVIDIA GeForce RTX 4060 Laptop GPU Driver 621.1.
21:59:48  Recreated runtime environment ...\C:\XXMI\WWMI\reshade\ReShade.ini
```

四次扫描都没有任何 `Loading add-on`：`C:\XXMI\WWMI\reshade` 里没有
`renodx-dlss5.addon64`，所以 DLSS5 面板/NR 都不出现。21:55 那次 bootstrap 的
`installed=2` 确实装过 add-on + 运行时，但随后整棵 `C:\XXMI\WWMI` 被重新复制，
add-on 丢失；而再次启动时：

1. 设置里的“XXMI 不完整”只补 `XXMI_REQUIRED_PARTS`（`d3dx.ini`、`d3d11.dll`、
   `d3dcompiler_47.dll`、`reshade\d3d12.dll`、`XXMI Launcher.exe`），**不含
   add-on**；
2. 配置已经是 `bootstrapped=true`，`ensure_ready()` 跳过 bootstrap，只走
   `_clean_conflicts_once()`；
3. `_clean_conflicts_once()` 被 `data\conflicts-cleaned-<版本>` 标记挡住，
   而该标记在 21:55 就已写入；
4. 结果 add-on 一直缺失，DX11 启动后 60 秒超时报 E033。

现场确认：点“一键修复”（`bootstrapped=false` → bootstrap → `clean_conflicts`）
后恢复正常。

## 0.2.17 的修复

1. **每次 DX11 启动前补齐受管文件**：`DualModeService.switch("dx11")` 调用新增的
   `conflict_cleaner.ensure_managed_reshade()`：
   - `renodx-dlss5.addon64` 缺失 → 从 `payload\XXMI\WWMI\reshade` 复制；
   - `nvngx_dlssnr.dll` 缺失 → 复制当前显卡对应的运行时；
   - 只补缺失文件，**不覆盖、不移动**已有文件；日志：
     `cleanup: 启动前补齐受管文件: ...`
   - 不再依赖 `conflicts-cleaned-*` 一次性标记。
2. **缺少 add-on 时快速失败**：`Dx11Launcher` 在启动游戏前检查
   `WWMI\reshade\renodx-dlss5.addon64`，缺失时直接报：

```text
[E033] 缺少 RenoDX DLSS add-on
处理：点“一键修复”重新安装 ...\renodx-dlss5.addon64；
     或把 payload\XXMI\WWMI\reshade\renodx-dlss5.addon64 复制过去
```

不再等 60 秒。

## 验证

- 116 项单元测试通过，新增：
  - `test_refills_missing_addon_and_runtime`：add-on 与运行时缺失时补齐，第二次为 no-op；
  - `test_existing_files_are_not_overwritten`：已有 add-on/运行时保持原样；
  - `test_missing_reshade_dir_is_a_noop`；
  - `test_launch_fails_fast_without_renodx_addon`：缺 add-on 时 0 秒报 E033，
    且不调用 XXMI。

## 现场行为

- 普通“开始游戏”会自动补回 add-on，不再需要先点“一键修复”。
- 如果 `C:\XXMI\WWMI\reshade` 目录本身不存在（只带 WWMI 的树），仍按设置页
  的补全/回退流程处理。
- 每次补齐都会写 `launcher.log`，便于确认是哪一次启动补的。

## 升级

- 覆盖安装，保留 `data\`。
- 已经点过“一键修复”的机器不受影响；下次启动不会再重复复制。
