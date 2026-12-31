# 鸣潮 DX11 / DX12 三模式启动器 v0.6.19（DLSS 面板快捷键恢复 Home）

发布日期：2026-12-31

## 恢复 DLSS 面板默认快捷键为 Home

0.6.18 曾把 Overtone / DX12 的 `ReShade.ini` 种子从 Home 改为小键盘 Insert
（`KeyOverlay=45,0,0,0`），但部分键盘/NumLock 状态下 Insert 无法触发面板。
本版恢复 ReShade 默认的 Home（`KeyOverlay=36,0,0,0`），并自动把 0.6.18 写入的
`KeyOverlay=45,0,0,0` 种子迁移回 Home；用户自定义的其他按键保持不变。

## 保留 0.6.18 功能

- DX12 Overtone 接入 DLSS5 NR v11（Lecram v15.6.67，按显卡代际选择运行时，
  RTX 20/30/40 系带 `renodx-mfgunlock.addon64` 6 倍帧生成）。
- 三模式切换隔离：DX11 / DX12 自动清理 `dxgi.reshade.dll`、`d3d12.reshade.dll`
  与全部 Overtone DLSS5 文件，切回 Overtone 重新部署。
- 注意：从 0.6.17 及更早的旧便携包只替换 exe 的补丁升级时，旧 `payload` 不含
  `dlss5-nr` 资产，Overtone 仍不会出现 DLSS5 面板；需要完整 0.6.19 包（或把
  完整包的 `payload\dlss5-nr` 复制到旧便携目录的 `payload` 下）。

## 验证

- 全量单元测试 686 个通过（`test_seed_uses_home`、`test_migration_restores_stock_home`）。
- 打包版隔离环境 `--switch overtone --no-launch` 验证新种子为 `KeyOverlay=36,0,0,0`，
  旧 `45` 种子自动迁移回 `36`。
