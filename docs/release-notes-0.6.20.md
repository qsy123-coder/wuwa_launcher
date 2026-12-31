# 鸣潮 DX11 / DX12 三模式启动器 v0.6.20（DLSS 面板快捷键可配置）

发布日期：2026-12-31

## 设置页可改 DX12 Overtone DLSS 面板快捷键

- 「设置 → 滤镜」新增 **DLSS 面板快捷键** 下拉框：Home（默认）、Insert、
  小键盘 0（Insert，NumLock 开）、Delete、End、Page Up、Page Down、F8/F9/F10、
  Ctrl+Home、Ctrl+Insert、Ctrl+End。
- 选择保存在 `config.json` 的 `overtone_dlss_hotkey`（`VK,ctrl,shift,alt`，默认
  `36,0,0,0` = Home）；保存时立即写入游戏 `Win64\\ReShade.ini` 的
  `[INPUT] KeyOverlay=`，并作为 Overtone 链式 ReShade 的种子；每次启动/切换
  Overtone 也会同步。
- 其他 ReShade 配置（预设、按键、`[RenoDX.DLSS5]` 设置）保持不变。
- 新增 `core/dlss_hotkey.py` 统一键码映射、校验与 INI 改写。

## 验证

- 全量单元测试 687 个全部通过（新增/更新 DLSS 快捷键键码、配置校验、
  种子生成与 `KeyOverlay` 改写测试）。
