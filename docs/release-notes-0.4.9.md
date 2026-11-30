# 鸣潮 DX11 / DX12 三模式启动器 v0.4.9

发布日期：2026-11-30

## 修复：删除 Mod 后 Overtone 不热更新

现象：把 Mod 文件夹删掉（或 JASM 移到库外）后，Overtone 的 Home 里仍然留着
它，`overtone.profile.toml` 的 `[drawn] selected` 也仍有它的 id，只能重开游戏。

原因：`OvertoneModLibrary.sync_from_prefix()` 对“profile 里有 id、库里找不到
对应文件夹”的条目是**原样保留**（并记入 `report.unmatched`），本意是怕库目录
临时不可用把选择清空。但删除 Mod 正好是这种情况：文件夹没了，条目还在。

0.4.9 修正：

- 同步时，profile 里 id 在库中**找不到对应 Mod** 的条目会被移除，并记入
  `removed` / `unmatched`——删除 Mod 因此和启停一样是热更新；
- 监视器本来就会在文件夹集合变化时触发（删除也会），随后 Overtone 监听
  profile 变化并重载，Home 里不再有死条目；
- 库目录整体不可用（盘符掉线、根目录不存在）仍然不会触发空同步：
  `OvertoneModWatcher.check()` 在根目录读不到时直接返回，不会清空 profile；
- 删掉库里最后一个 Mod、库目录仍存在时，`selected` 会清空——这是预期行为。

## 验证

- 全量测试 236 项通过。相关用例：
  - `tests/test_overtone_mods.py::SyncTests::test_deleted_mod_is_removed_from_the_drawn_list`：
    profile 里存在、文件夹不存在的 id 被移除并记入 `removed`/`unmatched`；
  - `WatcherTests::test_deleted_folder_is_removed_live`：监视器检测到文件夹被删
    后，一次同步就把 id 从 `[drawn] selected` 去掉；
  - 原 `test_unconverted_mod_is_reported_not_added` 更新为“没有文件夹的
    aaa/bbb 条目会被清掉”。
- 实机预期：游戏运行中删除 Mod 文件夹，1–2 秒内
  `startup.log` 出现 `Overtone Mod 监视：Mod 同步：+0 -1 …`，Home →
  Wardrobe 重新打开后该 Mod 消失，无需重启。

## 注意

- `DISABLED_` 前缀（停用但保留文件）一直就是热移除，本次不影响；
- 删除后如果想恢复，重新放回文件夹并启动/由监视器同步即可（id 相同则原选择
  会自动回来，因为 `sync_from_prefix` 会按文件夹重新加入）。
- Timbre intake 状态文件 `data\overtone-intake.json` 里可能残留已删除 Mod 的
  路径；它只影响“是否尝试过导入”，不影响绘制。
