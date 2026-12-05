# 鸣潮 DX11 / DX12 三模式启动器 v0.5.12

发布日期：2026-12-05

本版集中在 Overtone 描述链路、WWMI 目录检测和「一键回退」。0.5.11 的
Overtone 26.1130.2 汉化、Timbre 锁版本等内容不变。

## 修复：停用的 Mod 也进入描述

以前桥接的热导入跳过 `DISABLED_` 前缀的 Mod，只有启用的才会被 Timbre
描述；Home 里自然看不到停用的 Mod。

- 游戏运行中安装的停用 Mod 也会进影子导入、生成 `overtone.mod.toml`；
  profile 仍按前缀保持停用，Overtone 不会画；
- 影子导入成功后只把本批真正交给 Timbre 的 Mod 记为「已尝试」，没进批的
  不再被误记；
- `overtone-intake.json` 增加 `version = 2`：读到旧文件时丢弃 `DISABLED_`
  路径的旧结论，给它们一次真正的 Timbre 尝试；
- 启用停用 Mod 只需要重写 profile，热重载生效，不再跑第二次 Timbre。

## 修复：Home 里启用后又被自动停用

诊断包 PC1-20-234-20261205-165134：在 Overtone Home 选中 Mod 后，用 Home
里的按键切换角色部位，Mod 立刻从 profile 消失。

- Overtone 切换部件会写 `.overtone/state.toml` / `base/export.toml`；
  启动器的文件夹监视把这种 mtime 变化当成 Mod 变化，按 `DISABLED_` 前缀
  重写了 profile；
- 监视器和桥接现在只在 Mod 根目录集合或描述状态变化时才同步；
- `sync_from_prefix()` 保留「文件夹停用、但 `was` 正好指向该文件夹」的
  profile 条目（Home 里的选择）；条目写完后文件夹再改名才移除；
- Mod 管理里显示「Overtone 已启用（文件夹停用）」，不再标红为错误。

## 启动不再复制旧 WWMI 的 Mod

诊断包 PC1-20-234-20261205-175150：第一次准备时
`bootstrap: 从旧 XXMI 导入 Mods C:\XXMI\WWMI\Mods` 跑了 81 秒。

- 删除自动 Mods 复制；启动只做快速检测：完整 XXMI 直接复用；
- 找到 WWMI 但 XXMI 缺运行时文件时，先用内置 `data\XXMI` 兜底，并提示
  到「高级设置 → WWMI 目录」选择；选择后只补缺失的运行时文件，Mod 原地
  使用；
- 没检测到时状态栏和弹窗提示手动选择；已在用内置兜底的机器每次启动再检测
  一次，选好后提示消失；
- 设置里选自定义 WWMI 会清掉 `use_bundled_xxmi`，下次准备不会又被强制
  回内置。

## 修复：Timbre 只描述了几个 Mod 就停了

诊断包 DESKTOP-CFPH754-20261205-183104：全新库 50 个 Mod，
`新描述=4 仍缺=46`，`timbre.log` 停在 `intake taking in …`。

- 完成判断误把开头的
  `install wuwa: took the library Overtone draws` 当成 intake 结果，
  intake 刚开始 1 秒就杀掉了 Timbre；
- 改用精确的 `intake  took N drops in:`，并等 `describe N described …`
  摘要（或结果行后 2.5 秒静默）再收尾；
- Timbre 自我重启/子进程继续写日志时按日志静默判断结束；
- 影子暂存把 `.overtone` 状态和 `overtone.mod.toml` 改为复制而不是硬链接，
  避免穿着中的 Mod 被 Overtone 写 `state.toml` 时被判 `busy`。

## 新功能：一键回退

无论之前用过 DX11 / DX12 / Overtone 哪种方式启动，都能把游戏和 XXMI
还原到第一次打开启动器之前的文件状态。

- 第一次准备环境时、写任何文件之前，快照到 `data\rollback\first-run`：
  Win64 注入器 / ReShade / Overtone / WWMI-DX12 文件、`Engine.ini` /
  `UserEngine.ini`、XXMI 配置与运行时、`Mods\overtone.profile.toml`、
  `%APPDATA%\Overtone\settings.ini`；存在就复制，不存在记「缺失」；
- 回退时先结束游戏 / XXMI / Timbre，当前状态硬链接备份到
  `data\backups\before-rollback-*`，再逐项还原；第一次打开时不存在的
  新增文件会被删除；
- 升级安装没有快照时，首次建立优先取 `data\modes\baseline` 和最早的
  `data\backups\*dxgi-conflict*` 作为原始文件；
- 入口：简洁界面底部「一键回退」、高级界面「一键回退」、命令行
  `--rollback`；
- 边界：Mod 内容、游戏存档、启动器自己的 `data\` 不动；Mod 文件夹里的
  `.overtone` 描述/状态文件不动。

## 升级说明

- 0.5.11 的便携目录可以整目录覆盖升级，`data\` 保留；
- 旧的 `data\overtone-intake.json` 读取时自动迁移到 version 2；
- 第一次运行本版会在 `data\rollback\first-run` 建立快照（如果之前没有）。

## 验证

- 304 个单元测试全部通过；
- 新增回归：intake 日志判定、影子暂存复制、停用 Mod 描述、WWMI 检测、
  首次快照 / 一键回退。
