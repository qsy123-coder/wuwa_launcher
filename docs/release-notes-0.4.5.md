# 鸣潮 DX11 / DX12 三模式启动器 v0.4.5

发布日期：2026-11-30

## 修复：Overtone 只识别一部分 Mod

现象（PC212-4-036，2026-11-30 21:35 诊断包）：

- `C:\XXMI\WWMI\Mods` 里有 3 个目录：`爱弥斯-星光狐…`、`穗穗-月夜v3.6.2…`、`0`；
- Overtone 只画 `穗穗-月夜`，`overtone.profile.toml` 的 `[drawn] selected`
  也只有它；
- 诊断包里**没有** `timbre.log`，`data\overtone-intake.json` 为空——
  自动 Timbre 导入从未运行；
- `overtone.log` 显示库路径正确（21:24 起为 `C:\XXMI\WWMI\Mods`），
  只是库里能“描述”的 Mod 只有月夜。

原因：启动器判断“这是不是一个 Mod 根目录”时只认 `mod.ini`：

- `core/overtone_mods._looks_like_mod()` 只检查 `mod.ini`、
  `.JASM_ModConfig.json`、`overtone.mod.toml`；
- `core/overtone_import.undescribed_mods()` 同样只把带 `mod.ini` 的目录算作
  未描述 Mod。

但 3DMigoto 的 `include_recursive` 会加载目录里的**任意 `*.ini`**，很多整合包
把入口命名为 `<角色>.ini`（例如 `爱弥斯.ini`），而不是 `mod.ini`。结果：

- 这些目录不算 Mod 根 → `iter_mod_roots()` 找不到 → Overtone 库里
  “total/described” 只统计到月夜；
- 它们也不在 `undescribed_mods()` 里 → 自动导入判定“没有待导入 Mod”→ 不启动
  Timbre → Overtone 永远不列它们。

0.4.5 修正：

- `_looks_like_mod()` 新增 `has_mod_ini()`：目录里有任意 `*.ini` 即视为 Mod
  根，忽略 `d3dx.ini`、`d3dx_user.ini`、`desktop.ini`；
- `undescribed_mods()` 简化为“`iter_mod_roots()` 里所有没有
  `overtone.mod.toml` 的根”，与 `count_mods()` 的统计口径一致；
- 这一步也让「Mod 管理」窗口能列出这些未入库 Mod（状态为未入库/待同步），
  可以手动点「Timbre 导入」。

## 诊断增强

启动 Overtone 时把下面几行写入 `data\logs\startup.log`，下次诊断包能直接看到
自动导入的判定：

```
overtone: 库=C:\XXMI\WWMI\Mods total=3 described=1
overtone: 自动导入检查 库=C:\XXMI\WWMI\Mods 未描述=2: 爱弥斯-星光狐…, 0
overtone: 自动导入结果 timbre=…\payload\timbre\timbre.exe 新描述=2 仍缺=0 用时=…ms
```

- 没有库信息、Timbre 缺失、导入异常都会记 `WARNING`，不再只显示在界面上；
- 导入后刷新库计数也会记录。

## 验证

- 全量测试 227 项通过。新增 3 项（`tests/test_overtone_import.py`）：
  - 只有 `爱弥斯.ini`、没有 `mod.ini` 的目录会被列为未描述 Mod，并进入
    `pending_undescribed()`；
  - 只有 `desktop.ini` 的普通目录不会被当成 Mod；
  - 已有 `overtone.mod.toml` 的自定义 ini Mod 不再待导入。
- 实机预期（PC212）：升级后点「开始 OVERTONE」应看到上面的自动导入日志；
  Timbre 运行 10–60 秒，完成后 `overtone.mod.toml` 生成，`[drawn] selected`
  由文件夹同步补上其余两个。

## 注意

- 自动导入只在**启动 Overtone 之前**运行；游戏已经开着时，新装的 Mod 需要重开
  游戏（或在「Mod 管理 → Timbre 导入」手动导入）。
- Timbre 无法描述的前置/UI 目录（RabbitFX 等）会被记入
  `data\overtone-intake.json`，之后不会每次启动都等 Timbre；Overtone 也不会画
  它们。
