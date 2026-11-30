# 鸣潮 DX11 / DX12 三模式启动器 v0.5.2

发布日期：2026-12-01

## 结论：Timbre 在游戏运行时拒绝导入，影子库绕不过去

0.5.1 的诊断包（PC212，00:27）给出了完整证据：

- 三个 Mod 里只有月夜有 `overtone.mod.toml`（id `18eb31ee…`），爱弥斯和琳琅
  `described=false`、没有 `id`、没有 `.overtone`；
- 影子库的隔离 Timbre 日志停在
  `install wuwa: took the library …`，随后只有 `roster …`，**没有
  `intake taking in`**；
- 本机用同名假进程 `Client-Win64-Shipping.exe` 复现了同样的日志：只要这个进程
  在跑，Timbre 就不 intake；关掉后同一个 Mod 2.6 秒就描述完。

Timbre 的二进制里有
`the game is running. Close it first` / `close the game first; it holds Overtone's files`。
这是它的硬性保护，**与库路径无关**，影子库/隔离 APPDATA 都不能绕过。

所以：

| 情况 | 能否不重启 |
|---|---|
| **新装、从未被描述过**的 Mod | 不能。Timbre 拒绝运行中导入，只能关游戏→导入→启动。 |
| **之前描述过、被删除/重装后再放回**同一路径的 Mod | **能**，由描述仓库直接还原，不需要 Timbre。 |
| 启停 / `DISABLED_` / 改名 | 能，profile 热同步。 |

0.4.7 的“点『尝试 DX12 Overtone』关游戏→导入→重启”就是新 Mod 的正确路径，
日志里 00:26:11 那次（先切 DX12 再启动 Overtone）3.4 秒就 `新描述=2`，三个 Mod
全部就绪。

## 0.5.2 的改动

1. **不再在游戏运行时尝试影子导入**。0.5.1 会白等 10–61 秒然后失败；现在
   立即在状态栏/日志说明
   “Timbre 在游戏运行时拒绝导入（the game is running. Close it first）”，
   并提示点『尝试 DX12 Overtone』一键关游戏→导入→重启。
2. **描述仓库保留期改为 30 天**：删除 Mod 不再立刻清掉它的描述。这正是你这次
   “全删再放回 3 个”的场景——之前删除时仓库条目被清掉，重新放回的副本没有
   `overtone.mod.toml`，所以只剩自带描述的月夜被识别。
3. **按 Mod 内容而不是 JASM 时间戳判断“同一版本”**：仓库记录 Mod 根目录下
   `*.ini`（`mod.ini`、`mod-自动生成.ini` 等）的名称+内容哈希；JASM 重装会重写
   `.JASM_ModConfig.json`，但同一压缩包重新安装的 ini 内容不变，因此可以还原；
   换成新版本（ini 变化）则不还原，交给 Timbre。
4. **定期保存描述**（监视器每 3 秒一次）：启动前导入生成描述后 3 秒内就会进仓库，
   不会像 0.5.1 那样等到下一次目录变化才保存。只保存/还原文件，不同步 profile，
   不会覆盖你在 Home 里的临时开关。
5. 仓库条目仍用硬链接，同一磁盘上不额外占空间；30 天后且不在库里的条目才清理。

## 验证

- 全量测试 244 项通过。相关新增/更新：
  - `test_prune_keeps_recent_entries_and_drops_old_ones`：删除后 30 天内保留，
    过期才清理；
  - `test_jasm_rewrite_of_its_config_does_not_block_restore`：JASM 重写自己的
    配置后仍能按 ini 内容还原；
  - `test_vault_callback_runs_periodically_without_changes`：无目录变化也每 3 tick
    保存一次；
  - `test_running_game_skips_timbre_and_hints_restart`：游戏运行时不再尝试
    Timbre/影子导入，只提示重启。
- 本机端到端：描述 → 重写 `.JASM_ModConfig.json` → 删除 `overtone.mod.toml`
  与 `.overtone` → 仓库 pass **0.02 秒还原**（toml 与 `.overtone` 都回来）。

## 使用说明（重要）

1. 先升级到 0.5.2，让三个 Mod **完整走一次“关游戏→导入”**（点「尝试 DX12
   Overtone」，或启动器打开时点开始 OVERTONE），三个都变成 `described=true`，
   仓库会在 3 秒内保存它们；
2. 之后删除/重装/换回来同一个 Mod，游戏运行中也会在 1–3 秒内由仓库还原描述，
   Home 里出现，不需要重启；
3. **全新的 Mod** 仍然需要点一次「尝试 DX12 Overtone」（会关游戏、导入、重启）；
   这是 Timbre 的限制，不是启动器能绕过的。
