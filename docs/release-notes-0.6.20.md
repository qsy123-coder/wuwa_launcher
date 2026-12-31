# 鸣潮 DX11 / DX12 三模式启动器 v0.6.20（启动页显示并更改 DLSS 面板快捷键）

发布日期：2026-12-31

## 启动页显示快捷键，Overtone 卡片可修改

- 启动页模式卡：第一个启动方式（DX11 XXMI）与第二个启动方式（DX12 Overtone）
  底部显示当前 DLSS / ReShade 面板快捷键（如「面板快捷键  Home」）。
- DX12 Overtone 卡片另显示 **衣柜快捷键**（Overtone 自己的 `OverlayKey`，默认
  Home），并有两个 **更改快捷键** 按钮分别修改 DLSS 面板（ReShade）与
  Overtone 衣柜快捷键。
- DLSS 快捷键弹出列表选择并立即保存：
  Home（默认）、Insert、小键盘 0（Insert，NumLock 开）、Delete、End、
  Page Up、Page Down、F8/F9/F10、Ctrl+Home、Ctrl+Insert、Ctrl+End。
- 选择保存在 `config.json` 的 `overtone_dlss_hotkey`（`VK,ctrl,shift,alt`，默认
  `36,0,0,0` = Home），同时写入游戏 `Win64\ReShade.ini` 的 `[INPUT] KeyOverlay=`
  并作为 Overtone 链式 ReShade 种子，重启游戏后生效。
- 设置页不再显示该选项；其他 ReShade 配置保持原样。
- 衣柜快捷键写入 `%APPDATA%\Overtone\settings.ini` 的
  `[Runtime.wuwa] OverlayKey=`（Home / Insert / Delete / End / PageUp /
  PageDown / F8-F10 / Ctrl+Home / Ctrl+Insert / Ctrl+End），重进游戏生效。
- 新增 `core/dlss_hotkey.py` 统一键码列表、显示名称、校验与 INI 读写。

## 验证

- 单元测试覆盖键码映射、描述名称、配置校验、种子生成与 `KeyOverlay` 改写。
