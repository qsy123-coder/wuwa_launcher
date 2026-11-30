# 鸣潮 DX11 / DX12 三模式启动器 v0.5.1

发布日期：2026-12-01

## 诊断包与日志：把“为什么没生效”变成可读的证据

0.5.0 的包（PC212，00:01）里只有一行
`00:00:55 app: 游戏运行中，使用影子库热导入 1 个 Mod…`，
到 00:01:49 导出时没有任何结果；影子导入用的是**隔离的 LOCALAPPDATA**，
它的 Timbre 日志不在诊断包收集的 `%LOCALAPPDATA%\Overtone\timbre.log` 里，
所以完全看不出它卡在哪一步。0.5.1 起：

### 诊断包新增文件

| 文件 | 内容 |
|---|---|
| `overtone-state.json` | 库里每个 Mod 的相对路径、`DISABLED_` 状态、是否有 `overtone.mod.toml`、id/object/名称、根目录 ini 列表、是否有 `.overtone`、文件数/大小/mtime；profile 的 serial 与 selected；描述仓库条目；正在进行的影子导入目录、staged 列表、生成的 toml 列表、隔离 Timbre 日志尾部 |
| `mods-inventory.txt` | 上面 Mod 清单的可读表格 + profile 选中项 |
| `overtone-vault.txt` | 描述仓库每个条目的 key、相对路径、toml 是否存在、文件数/大小 |
| `overtone-shadow.txt` | 影子导入工作目录、暂存 Mod、生成的 toml、隔离 Timbre 日志最后 20 行 |
| `config/overtone-intake.json` | 自动导入状态原文 |
| `logs/shadow/<work>-timbre.log` | 影子导入的隔离 Timbre 日志（原来会随临时目录删除） |
| `logs/shadow/<work>-settings.ini` | 影子库的隔离配置 |

### 运行期日志加细

- 监视器每次检测到变化会记录**变化明细**：
  `Overtone Mod 监视：变化 +1 -0 ~2；新增=…；移除=…；变化=…`；
- 描述仓库：`描述仓库保存 N 个 Mod 的描述` / `描述仓库恢复了 …` /
  `描述仓库清理 N 个已删除 Mod`；
- 影子导入分阶段记录：
  - `overtone-shadow: 影子库已准备 mods=N linked=… copied=… 用时=…ms work=…`
  - `overtone-shadow: 隔离配置 APPDATA=… LOCALAPPDATA=… Library=… Install=…`
  - `overtone-shadow: 开始 Timbre timeout=180s mods=…`
  - `overtone-shadow: Timbre 已启动 pid=… exe=… log=…`
  - 每 10 秒：`等待 Timbre Ns，最后一行: …`
  - `overtone-shadow: Timbre 完成 intake（N ms）` 或 `Timbre 返回 ok=False …`
  - `overtone-shadow: 已写回 <Mod>`、`写回完成 described=…`
  - `overtone-shadow: Timbre 日志已保存 <data\\logs\\shadow-timbre-…log>`
- 影子导入的 Timbre 日志在清理临时目录前复制到 `data\logs\`，诊断包会收集。

## 0.5.0 这个包能确认的

- 启动时库 `total=3 described=3`、`未描述=0`，profile 同步 `写入=False 激活=1/3`；
- 00:00:44 描述仓库清理 1 个已删除 Mod，profile 同步 `-1`；
- 00:00:55 影子导入针对的是 `DISABLED_穗穗-琳琅…`：即使导入成功，Overtone
  也不会画（停用是文件夹前缀决定的），需要先启用；
- 导出时三个主 Mod 都是 `DISABLED_`；`overtone-intake.json` 为空（影子导入
  不写这个文件，正常启动前导入才会写）。

## 验证

- 全量测试 243 项通过；新增 `test_overtone_snapshot_includes_mod_inventory_and_vault`
  检查诊断包里的 `overtone-state.json`、`mods-inventory.txt`、`overtone-vault.txt`
  与 Mod/id/仓库条目。

## 下一步

用 0.5.1 复现后导出诊断包，重点看：

1. `overtone-state.json` 里目标 Mod 的 `described`/`id`/`enabled`；
2. `overtone-shadow.txt` 与 `logs/shadow/*-timbre.log`：影子导入卡在哪一步；
3. `logs/app/startup.log` 的 `overtone-shadow:` 阶段与心跳；
4. `logs/overtone/overtone.log` 是否还有 `no description carries its id`。
